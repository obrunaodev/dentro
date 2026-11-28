"""Verify the historical reader's scoped conditional use of discovery's retained edition."""

from datetime import date
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless
from unittest.mock import patch

import psycopg

from rebuild.core.encoding import digest
from rebuild.listings.archive_catchup import DAY_BYTES
from rebuild.listings.archive_publisher_budget import PublisherBudget, TABLE
from rebuild.listings.archive_signed_edition import verify_page
from rebuild.listings.publisher_rules import CIGA_SIGNED_PDF_LIMIT
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_retry_pages import RetryPages
from rebuild.listings.source_ciga import entity_root
from rebuild.listings.source_url_registry import _record


ISSUE = 'https://edicao.dom.sc.gov.br/2025/09/1000_edicao_101_assinada.pdf'
STORAGE = ISSUE.replace('edicao.dom.sc.gov.br', 's3cache.dom.sc.gov.br/edicoes')
ACT = 'https://diariomunicipal.sc.gov.br/atos/3456'
ROOT = entity_root('5678')
PROFILE = {'protocol':'ciga-entity-daily', 'hosts':['edicao.dom.sc.gov.br','s3cache.dom.sc.gov.br','diariomunicipal.sc.gov.br']}


class PrintedActTests(TestCase):
    def test_same_edition_must_print_the_requested_page_and_publication(self):
        text = 'DOM/SC - Edição N° 101 Página 83\nSegunda publicação no município. Publicação Nº 3456'
        verify_page(ACT,ISSUE,83,[text])
        for changed in (text.replace(' 101',' 1011'),text.replace(' 3456',' 34567'),text.replace(' 83',' 82')):
            with self.subTest(changed=changed), self.assertRaisesRegex(SourceFailure,'page_identity_mismatch'):
                verify_page(ACT,ISSUE,83,[changed])


@skipUnless(os.getenv('DENTRO_TEST_ARCHIVE_CATCHUP_DSN'),'Isolated PostgreSQL required')
class RetainedEditionTests(TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_ARCHIVE_CATCHUP_DSN'],autocommit=True)
        self.addCleanup(self.db.close)
        txn = self.db.transaction(force_rollback=True)
        txn.__enter__()
        self.addCleanup(txn.__exit__,None,None,None)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name).resolve()
        self.cache, self.work = folder/'discovery', folder/'history'
        self.cache.mkdir()
        self.work.mkdir()
        self.raw = b'%PDF-1.7\n' + b' ' * DAY_BYTES + b'%%EOF'
        self.sha = digest(self.raw)
        self.etag = '"' + hashlib.md5(self.raw,usedforsecurity=False).hexdigest() + '"'
        self.headers = {'etag':self.etag,'content-length':str(len(self.raw)),'content-type':'application/pdf'}
        (self.cache/self.sha).write_bytes(self.raw)
        self.evidence = dict(verification='ciga_entity_and_dated_original',pdf_kind='publisher_signed_edition',
                             original_url=ISSUE,resolved_original_url=STORAGE,original_sha256=self.sha)
        self.calls = []
        env = patch.dict(os.environ,DENTRO_CIGA_DISCOVERY_BODIES=str(self.cache))
        env.start()
        self.addCleanup(env.stop)

    def fetch(self, *, previous=()):
        def network(url, method, body, headers, limit, deadline):
            self.calls.append((url,method,headers,limit))
            if url == ROOT:
                return Response(url,b'<h1>Issuer</h1>',200,{})
            if url == ISSUE:
                return Response(url,b'',302,{'location':STORAGE})
            self.assertEqual(url,STORAGE)
            if method == 'HEAD':
                self.assertEqual(headers,{'if-match':self.etag,'cache-control':'no-cache'})
                self.assertEqual(limit,1)
                return Response(url,b'',200,self.headers)
            self.assertLess(limit,DAY_BYTES)
            raise SourceFailure('response_byte_limit')
        return PublisherBudget(self.db).fetch(ROOT,PROFILE,self.work,monotonic()+30,network=network,
                                              cache=RetryPages(previous))

    def register(self, **changes):
        evidence = self.evidence | changes
        _record(self.db,['municipal:legislative:42:4215653'],'diario','test:edition',date.today(),ROOT,evidence)

    def test_trusted_exact_bytes_head_and_receipt_with_actual_meter_and_retry(self):
        self.register()
        previous = []
        for _ in range(2):
            fetched = self.fetch(previous=previous)
            fetched(ROOT)
            response = fetched(ISSUE,parent=ROOT,limit=CIGA_SIGNED_PDF_LIMIT)
            self.assertEqual((response.url,digest(response.raw)),(STORAGE,self.sha))
            previous = fetched.receipts
            last = previous[-1]
            self.assertEqual((last['cached'],last['revalidation']['method'],last['revalidation']['transferred_bytes']),
                             (True,'HEAD',0))
        self.assertEqual([c[1] for c in self.calls if c[0]==STORAGE],['HEAD','HEAD'])
        charge, = self.db.execute(f'SELECT sum(charged_bytes) FROM {TABLE}').fetchone()
        self.assertEqual(charge,sum(len(b'<h1>Issuer</h1>') for c in self.calls if c[0]==ROOT))
        self.assertEqual((self.work/self.sha).stat().st_size,len(self.raw))

    def test_unrelated_proof_never_expands_the_ordinary_get_allowance(self):
        self.register(original_url=ISSUE.replace('101','100'))
        fetched = self.fetch()
        fetched(ROOT)
        with self.assertRaisesRegex(SourceFailure,'response_byte_limit'):
            fetched(ISSUE,parent=ROOT,limit=CIGA_SIGNED_PDF_LIMIT)
        self.assertEqual([c[1] for c in self.calls if c[0]==STORAGE],['GET'])

    def test_weak_tag_and_damaged_body_stay_unverified(self):
        self.register()
        self.headers['etag'] = 'W/'+self.etag
        fetched = self.fetch()
        fetched(ROOT)
        with self.assertRaisesRegex(SourceFailure,'revalidation_failed'):
            fetched(ISSUE,parent=ROOT,limit=CIGA_SIGNED_PDF_LIMIT)
        with (self.cache/self.sha).open('r+b') as damaged:
            damaged.write(b'BROKEN')
        fetched = self.fetch()
        fetched(ROOT)
        with self.assertRaisesRegex(SourceFailure,'body_mismatch'):
            fetched(ISSUE,parent=ROOT,limit=CIGA_SIGNED_PDF_LIMIT)
        self.assertEqual([c[1] for c in self.calls if c[0]==STORAGE],['HEAD'])

"""Verify exact public-page selection in an isolated migrated PostgreSQL database."""

import os
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from official_reader import _page
from rebuild.events.act_snapshots_evidence import act_key


class OfficialReaderTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if not dsn:
            self.skipTest('isolated PostgreSQL test DSN is required')
        self.connection = self.enterContext(psycopg.connect(dsn, autocommit=True))
        self.enterContext(self.connection.transaction(force_rollback=True))
        self.contest = str(uuid4())
        self.checksum = uuid4().hex + uuid4().hex
        self.url = 'https://public.gov.br/edital.pdf'
        self.identity = {'issuer_id': 'institution:' + 'c' * 64, 'kind': 'edital',
                         'identifier': '10/2026', 'signed_on': '2026-01-01'}
        self.query = {'contest': self.contest, 'act': act_key(self.identity),
                      'digest': self.checksum, 'page': 1}
        self._snapshot(1, self.checksum)
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_queue(contest_id,act_revision,state)
            VALUES (%s,1,'event_resolved')""", (self.contest,))
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_evidence_generation
            (contest_id,generation,act_revision) VALUES (%s,1,1)""", (self.contest,))
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_event_resolution
            (contest_id,generation,attempt,proof,proof_digest) VALUES (%s,1,1,%s,%s)""",
                                (self.contest, Jsonb({'state': 'resolved', 'event': {}}), self.checksum))
        self.connection.execute("INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,100)", (self.checksum,))
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_extraction_document
            (content_digest,format,state,unit_count) VALUES (%s,'pdf','ready',4)""", (self.checksum,))
        for page, state, text, verified in [
            (1, 'indexed', 'Vagas de TI', True), (2, 'indexed', 'OCR candidato', False),
            (3, 'unresolved', 'Trecho rejeitado', True), (4, 'blank', None, False),
        ]:
            self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_extraction_unit
                (content_digest,unit,state,text_content,decision) VALUES (%s,%s,%s,%s,%s)""",
                                    (self.checksum, page, state, text, Jsonb({'literal_verified': verified})))
        self._observe(1, self.checksum)

    def _snapshot(self, revision, checksum):
        snapshot = {'contest_id': self.contest, 'revision': revision,
                    'acts': [{'identity': self.identity, 'lifecycle': 'edital_published',
                              'source': {'url': self.url, 'document_digest': checksum}}]}
        self.connection.execute("INSERT INTO public.dentro_iaia_official_act_snapshot VALUES (%s,%s,%s,%s)",
                                (self.contest, revision, checksum, Jsonb(snapshot)))

    def _observe(self, observation, checksum):
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_inventory_scan
            (contest_id,generation,observation,resolution_attempt,proof_digest,frontier)
            VALUES (%s,1,%s,1,%s,'[]')""", (self.contest, observation, self.checksum))
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_inventory_manifest
            (contest_id,generation,observation,tab,page,receipt) VALUES (%s,1,%s,'edital',1,'{}')""",
                                (self.contest, observation))
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_inventory_attachment
            (contest_id,generation,observation,tab,page,ordinal,source_url,listing,content_digest,state)
            VALUES (%s,1,%s,'edital',1,1,%s,'{}',%s,%s)""",
                                (self.contest, observation, self.url, checksum, 'acquired' if checksum else 'pending'))

    def test_only_literal_indexed_pages_return_text(self):
        for number, result in enumerate([
            ('indexed', 4, 'Vagas de TI'.encode()), ('pending', 4, b''),
            ('pending', 4, b''), ('blank', 4, b''), ('pending', 4, b''),
        ], 1):
            with self.subTest(page=number):
                self.assertEqual(_page(self.connection, self.query | {'page': number}), result)

    def test_new_observation_fences_older_acquired_bytes(self):
        self._observe(2, None)
        self.assertEqual(_page(self.connection, self.query), ('unavailable', 0, b''))

    def test_current_act_and_exact_document_are_required(self):
        self.assertEqual(_page(self.connection, self.query | {'contest': str(uuid4())}), ('unavailable', 0, b''))
        self._snapshot(2, 'e' * 64)
        self.assertEqual(_page(self.connection, self.query), ('unavailable', 0, b''))

    def test_signed_amendment_is_readable_without_a_banca_inventory(self):
        from official_archive import _resolve
        from wire import digest

        self.connection.execute("UPDATE public.dentro_iaia_dossier_queue SET state='pending' WHERE contest_id=%s",
                                (self.contest,))
        self.connection.execute("INSERT INTO public.dentro_iaia_dossier_inventory_origin VALUES (%s,1,1,%s,%s)",
                                (self.contest,self.url,self.checksum))
        identity = dict(self.identity, kind='retificacao')
        act = {'identity': identity, 'source': {'url': self.url,'document_digest': self.checksum},'lifecycle':'authorized'}
        same_edition = dict(act,identity=dict(identity,identifier='2/2026'))
        snapshot = {'contest_id':self.contest,'revision':1,'acts':[act,same_edition]}
        self.connection.execute("UPDATE public.dentro_iaia_official_act_snapshot SET snapshot=%s WHERE contest_id=%s",
                                (Jsonb(snapshot),self.contest))
        query = self.query | {'act':act_key(identity),'attachment':'','revision':1,'locator':digest(self.url)}
        doc = _resolve(self.connection,'original',query)
        self.assertEqual((doc['digest'],doc['via_event']), (self.checksum,False))
        self.assertEqual(_resolve(self.connection,'page',query)['source_scope'], 'signed_publication')
        self.assertEqual(_resolve(self.connection,'page',query)['text'], 'Vagas de TI')
        self.assertIsNone(_resolve(self.connection,'original',query | {'locator':digest('https://another.gov.br')}))
        self.assertIsNone(_resolve(self.connection,'original',query | {'revision':2}))

    def test_attachment_selection_is_bound_to_latest_inventory_url_version_and_contest(self):
        from official_archive import _resolve
        from wire import digest
        query = self.query | {'attachment':'', 'revision':1, 'locator':digest(self.url)}
        annex_url = self.url.replace('edital.pdf','anexo')
        self.connection.execute("""INSERT INTO public.dentro_iaia_dossier_inventory_attachment
            (contest_id,generation,observation,tab,page,ordinal,source_url,listing,content_digest,state)
            VALUES (%s,1,1,'edital',1,2,%s,%s,%s,'acquired')""",
            (self.contest,annex_url,Jsonb({'title':'Quadro de vagas','format':'pdf'}),self.checksum))
        listing = _resolve(self.connection,'attachments',query)
        self.assertTrue(listing['original_available'])
        [annex] = listing['attachments']
        self.assertEqual(annex['source_url'],annex_url)
        chosen = query | {'attachment':annex['id']}
        self.assertEqual(_resolve(self.connection,'original',chosen)['digest'],self.checksum)
        read = _resolve(self.connection,'page',chosen)
        self.assertEqual((read['source_url'],read['identifier'],read['state']),(annex_url,'Quadro de vagas','indexed'))
        self.assertEqual(read['version'], self.checksum)
        self.assertIsNone(_resolve(self.connection,'page',chosen | {'version':'f'*64}))
        self.assertIsNone(_resolve(self.connection,'original',chosen | {'contest':str(uuid4())}))
        self.assertIsNone(_resolve(self.connection,'original',query | {'attachment':self.checksum}))
        self._observe(2,None)
        self.assertIsNone(_resolve(self.connection,'original',chosen))
        self.assertEqual(_resolve(self.connection,'attachments',query),
                         {'original_available':False,'attachments':[],'next_page':None})

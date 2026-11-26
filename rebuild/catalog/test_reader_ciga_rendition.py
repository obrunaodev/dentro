"""Check cross-format identity against a publisher card, both readers and an existing signed PDF."""

from copy import deepcopy
from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.catalog import act_intake, reader_ciga_rendition as companion
from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store, range_store, reader_act_evidence
from rebuild.listings.range_http import retain
from rebuild.listings.source_url_registry import _record
from rebuild.listings.test_reader_ciga import DAY, fixture
from rebuild.listings.test_reader_compound_opening import TEXT, LABEL, SOURCE


class CigaRenditionTests(TestCase):
    def test_full_printed_number_takes_precedence_over_listing_summary(self):
        for historical in (False,True):
            view=reader_act_evidence._ciga_act('municipal:legislative:42:4200556',LABEL,TEXT,date(2026,9,17),SOURCE,
                    publisher_title='Edital de abertura do Concurso Público 007/2026',opening_only=historical)
            self.assertEqual(view['identity']['identifier'],'7.2/2026')
        with self.assertRaises(ValueError):
            reader_act_evidence._ciga_act('municipal:legislative:42:4200556',LABEL,
                TEXT.replace('sob o regime estatutário', 'para contratação temporária'),date(2026,9,17),SOURCE,
                publisher_title='Edital de abertura do Concurso Público 007/2026')

    @skipUnless(os.environ.get('DENTRO_TEST_CIGA_DSN'),'Isolated PostgreSQL required')
    def test_two_formats_reuse_the_signed_pdf_only_for_the_same_card_and_decision(self):
        import psycopg
        folder_ctx=TemporaryDirectory();self.addCleanup(folder_ctx.cleanup);folder=Path(folder_ctx.name)
        db=psycopg.connect(os.environ['DENTRO_TEST_CIGA_DSN'],autocommit=True);self.addCleanup(db.close)
        payload,target=fixture(folder,'municipal:executive:42:4200101')
        primary=payload['publications'][0]
        card=b'<a href="/arquivosbd/atos/file.pdf">Salvar original</a><a id="abrirPub" href="/arquivosbd/atos/r.pdf">Abrir publica\xc3\xa7\xc3\xa3o (pdf)</a>'
        csha=retain(folder,card)
        for r in payload['requests']:
            if r['url']==primary['url']: r['sha256']=csha
        for item in payload['publications']+payload['original_documents']: item['act_sha256']=csha
        root={**target['root'],'id':'ciga-'+uuid4().hex};target['root']=payload['root']=root
        _record(db,[root['scope']],'diario',root['id'],DAY,target['url'],target['publisher_evidence'])
        daily_store.enroll(db,'range',root['id'],target,DAY)
        inputs=digest(canonical([root,target['url'],target['profile'],DAY.isoformat()]))
        # Real checkpoints may have typed jobs before the first shared reader offset.
        payload['official_acts']=[{'ignored_test_predecessor':True}]
        run=uuid4().hex*2;range_store.commit(db,run,root['id'],DAY,1,inputs,payload)
        raw=reader_act_evidence.replay(payload,primary,folder,target)
        decision=deepcopy(raw);decision['source']={**SOURCE,'url':primary['url']}
        archive={'kind':'ciga_open_data','url':primary['url'],'original_url':'https://diariomunicipal.sc.gov.br/arquivosbd/atos/r.pdf'}
        args=(db,root['id'],DAY,inputs)
        with db.transaction(force_rollback=True):
            self.assertIs(companion.prefer_signed_pdf(*args,archive,decision,folder,target),decision)
            outcome=act_intake.process_one(db,folder,only=(run,root['id'],DAY,1,1))
            self.assertEqual(outcome['state'],'delivered_to_outbox',outcome)
            self.assertEqual(companion.prefer_signed_pdf(*args,archive,decision,folder,target),raw)
            other=dict(archive,url=archive['url']+'1')
            self.assertIs(companion.prefer_signed_pdf(*args,other,decision,folder,target),decision)
            for candidate,fact in ((dict(archive,original_url=archive['original_url']+'2'),decision),
                    (archive,{**decision,'lifecycle':'suspended'}),(archive,{**decision,'facts':{'salary':'10000'}})):
                with self.assertRaisesRegex(ValueError,'formats differ'):
                    companion.prefer_signed_pdf(*args,candidate,fact,folder,target)

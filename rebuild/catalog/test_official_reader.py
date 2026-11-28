"""Verify exact public-page selection in an isolated migrated PostgreSQL database."""

import os
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.catalog.official_reader import _page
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

    def test_inconclusive_recheck_retains_exact_page_until_a_replacement_is_proved(self):
        from rebuild.catalog.official_archive import _resolve
        query = self.query | {'version': self.checksum, 'attachment': ''}
        self._observe(2, None)
        self.assertEqual(_resolve(self.connection,'original',query)['verification'], 'last_verified')
        self.connection.execute("""UPDATE dentro_iaia_dossier_inventory_attachment
            SET state='gap',result='{"issue":"http_503"}' WHERE contest_id=%s AND observation=2""",(self.contest,))
        self.assertEqual(_resolve(self.connection,'page',query)['text'], 'Vagas de TI')
        replacement = uuid4().hex + uuid4().hex
        self.connection.execute('INSERT INTO dentro_iaia_dossier_body VALUES (%s,80)',(replacement,))
        self._observe(3,replacement)
        self.assertIsNone(_resolve(self.connection,'original',query))
        self.assertEqual(_page(self.connection, self.query), ('unavailable', 0, b''))

    def test_current_act_and_exact_document_are_required(self):
        self.assertEqual(_page(self.connection, self.query | {'contest': str(uuid4())}), ('unavailable', 0, b''))
        self._snapshot(2, 'e' * 64)
        self.assertEqual(_page(self.connection, self.query), ('unavailable', 0, b''))

    def test_signed_amendment_is_readable_without_a_banca_inventory(self):
        from rebuild.catalog.official_archive import _resolve
        from rebuild.delivery.contract import digest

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
        query = self.query | {'act':act_key(identity),'attachment':'','revision':1,'locator':digest({'url':self.url, 'document_digest':self.checksum})}
        doc = _resolve(self.connection,'original',query)
        self.assertEqual((doc['digest'],doc['via_event']), (self.checksum,False))
        self.assertEqual(_resolve(self.connection,'page',query)['source_scope'], 'signed_publication')
        self.assertEqual(_resolve(self.connection,'page',query)['text'], 'Vagas de TI')
        self.assertIsNone(_resolve(self.connection,'original',query | {'locator':digest('https://another.gov.br')}))
        self.assertIsNone(_resolve(self.connection,'original',query | {'revision':2}))

    def test_attachment_selection_is_bound_to_latest_inventory_url_version_and_contest(self):
        from rebuild.catalog.official_archive import _resolve
        from rebuild.delivery.contract import digest
        query = self.query | {'attachment':'', 'revision':1, 'locator':digest({'url':self.url, 'document_digest':self.checksum})}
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
        self.assertEqual(_resolve(self.connection,'original',chosen)['verification'], 'last_verified')
        self.assertEqual(_resolve(self.connection,'attachments',query)['attachments'][0]['verification'],'last_verified')
        self.connection.execute("""UPDATE dentro_iaia_dossier_inventory_scan SET state='complete',finished_at=now()
            WHERE contest_id=%s AND observation=2""",(self.contest,))
        self.assertIsNone(_resolve(self.connection,'original',chosen))
        self.assertEqual(_resolve(self.connection,'attachments',query),
                         {'original_available':False,'attachments':[],'next_page':None})

    def test_legacy_bundle_requires_signed_proof_and_exact_archived_component(self):
        from rebuild.catalog.official_archive import _resolve
        from rebuild.catalog.official_documents import select_document
        from rebuild.delivery.contract import digest

        proof, bundle, pdf, article = (uuid4().hex + uuid4().hex for _ in range(4))
        source = {'url':self.url, 'proof_id':proof, 'document_digest':bundle}
        act = {'identity':self.identity, 'source':source, 'lifecycle':'edital_published'}
        self.connection.execute("""UPDATE dentro_iaia_official_act_snapshot SET snapshot=%s WHERE contest_id=%s""",
            (Jsonb({'contest_id':self.contest, 'revision':1, 'acts':[act]}),self.contest))
        sequence = uuid4().int % 8000000000000000 + 1
        self.connection.execute("""INSERT INTO dentro_iaia_official_act_outbox(sequence,message_id,contest_id,
            revision,envelope,envelope_digest) VALUES (%s,%s,%s,1,'{}',%s)""",
            (sequence,str(uuid4()),self.contest,bundle))
        self.connection.execute("""INSERT INTO dentro_iaia_original_acquisition
            (contest_id,source_url,content_digest,sequence,state) VALUES (%s,%s,%s,%s,'composite')""",
            (self.contest,self.url,bundle,sequence))
        links = [('opening_pdf',pdf,self.url+'/organizer'),('gazette_article',article,self.url+'/publication')]
        for role, checksum, url in links:
            self.connection.execute('INSERT INTO dentro_iaia_dossier_body VALUES (%s,73)',(checksum,))
            self.connection.execute("""INSERT INTO dentro_iaia_original_acquisition
                (contest_id,source_url,content_digest,sequence,state) VALUES (%s,%s,%s,%s,'pending')""",
                (self.contest,url,checksum,sequence))
            self.connection.execute("""INSERT INTO dentro_iaia_original_component
                (contest_id,source_url,signed_digest,proof_id,component_url,content_digest,component_role)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",(self.contest,self.url,bundle,proof,url,checksum,role))
        query = self.query | {'digest':bundle,'locator':digest(source),'revision':1,'attachment':''}
        self.assertIsNone(_resolve(self.connection,'original',query))
        self.connection.execute("""UPDATE dentro_iaia_original_acquisition SET state='archived', byte_count=73
            WHERE contest_id=%s AND state='pending'""",(self.contest,))
        doc = _resolve(self.connection,'original',query)
        self.assertEqual((doc['digest'],doc['source_url'],doc['proof_role']),(pdf,links[0][2],'opening_pdf'))
        [companion] = [item for item in _resolve(self.connection,'attachments',query)['attachments']
                       if item['source_url'] == links[1][2]]
        article_doc = _resolve(self.connection,'original',query | {'attachment':companion['id'],'version':article})
        self.assertEqual((article_doc['digest'],article_doc['source_url']),(article,links[1][2]))
        self.assertIsNone(_resolve(self.connection,'original',query | {'version':bundle}))
        self.assertIsNone(select_document(self.connection,str(uuid4()),act))
        self.assertIsNone(select_document(self.connection,self.contest,
                          act | {'source':source | {'proof_id':'f'*64}}))

        from rebuild.catalog.consultation_evidence import scope_digest, search
        for checksum, media, words in [(pdf, 'pdf', 'Vaga exclusiva para arquivista.'),
                                       (article, 'html', 'Matéria adjacente de oceanografia.')]:
            self.connection.execute("""INSERT INTO dentro_iaia_dossier_extraction_document
                (content_digest,format,state,unit_count) VALUES (%s,%s,'ready',1)""", (checksum, media))
            self.connection.execute("""INSERT INTO dentro_iaia_dossier_extraction_unit
                (content_digest,unit,state,text_content,decision) VALUES (%s,1,'indexed',%s,'{"literal_verified":true}')""",
                                    (checksum, words))
        question = {'contest': self.contest, 'revision': 1, 'scope': scope_digest({'acts': [act]})}
        [citation] = search(self.connection, question | {'question': 'arquivista'})['citations']
        self.assertEqual((citation['digest'], citation['act']), (pdf, query['act']))
        self.assertEqual(search(self.connection, question | {'question': 'oceanografia'})['citations'], [])

    def test_explicit_removal_and_changed_authority_fence_prior_archive(self):
        from rebuild.catalog.official_archive import _resolve
        self._observe(2,None)
        query = self.query | {'attachment':''}
        self.connection.execute("""UPDATE dentro_iaia_dossier_inventory_attachment SET state='gap',
            result='{"issue":"http_410"}' WHERE contest_id=%s AND observation=2""",(self.contest,))
        self.assertIsNone(_resolve(self.connection,'original',query))
        self.connection.execute("""UPDATE dentro_iaia_dossier_inventory_scan SET proof_digest=%s
            WHERE contest_id=%s AND observation=2""",('c'*64,self.contest))
        self.connection.execute("""UPDATE dentro_iaia_dossier_inventory_attachment SET result='{"issue":"http_503"}'
            WHERE contest_id=%s AND observation=2""",(self.contest,))
        self.assertIsNone(_resolve(self.connection,'original',query))

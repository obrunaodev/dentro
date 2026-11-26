"""Exercise signed article text and independently hash-bound publisher attachments offline."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

import psycopg
from psycopg.types.json import Jsonb

from rebuild.catalog import consultation_evidence, official_documents
from rebuild.catalog.act_delivery import publish_act
from rebuild.institutions.source import canonical, digest
from rebuild.listings import dossier_publisher_original as publisher, reader_sp_chapter
from rebuild.listings import source_sp_chapter as chapter, source_sp_doe as doe
from rebuild.listings.dossier_extraction import Worker
from rebuild.listings.dossier_original_archive import advance, replay
from rebuild.listings.test_daily_local_openings import document
from rebuild.listings.test_dossier_original_archive import _Objects, _offline
from rebuild.listings.test_sp_state_chapter import DAY, ID, PROFILE, ROOT, observe, records


class PublisherArticleTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        data = records()
        self.article = data[doe.API+'/v2/publications/'+ID]
        self.pdf = document(['Anexo: lote de vagas permanentes e escolas municipais'])
        self.pdf_url = doe.API+'/v2/publications/attachment/downloadattachment/'+ID
        data[self.pdf_url] = self.pdf
        self.article['attachments'] = [dict(id=ID,name='Quaisquer vagas autorizadas.pdf')]
        self.payload = observe(self.directory,data)
        self.item, = self.payload['publications']
        _,_,_,chain = reader_sp_chapter.verified(self.payload,self.item,self.directory)
        proof = dict(chain,scope=chapter.SCOPE,root=doe.ROOT,verification=chapter.QUALIFICATION,chapter=chapter.CHAPTER)
        self.act = reader_sp_chapter.replay(self.payload,self.item,self.directory,
            dict(root=ROOT,url=doe.ROOT,profile=PROFILE,publisher_evidence=proof))

    def test_read_only_inert_visible_sections_and_preserve_exact_offsets(self):
        self.article['content'] = '<script>ignored</script>' + '<p>Uma região oficial.</p>'*2500
        url = self.act['source']['url']
        sections = publisher.sections(canonical(self.article),url)
        from rebuild.listings.dossier_extraction_page import extract_html
        self.assertEqual(''.join(s.text for s in sections),extract_html(self.article['content'].encode()).text)
        self.assertTrue(all(s.decision['literal_verified'] and len(s.text.encode())<=16000 for s in sections))
        with self.assertRaises(ValueError):
            publisher.sections(canonical(self.article),url+'x')
        for doc in (b'{"content":"my pub"}',canonical(self.article)[:-1]+b',"content":"changed"}'):
            with self.assertRaises(ValueError):
                publisher.sections(doc)

    def test_tampered_digest_name_or_ancestor_does_not_bind(self):
        signed = self.act['source']
        self.assertEqual(publisher.proof_files(self.payload,self.item,signed),
                         [(self.pdf_url,digest(self.pdf),self.article['attachments'][0]['name'])])
        corrupted = deepcopy(self.payload)
        next(row for row in corrupted['requests'] if row['url']==self.pdf_url)['parent'] = doe.ROOT
        with self.assertRaises(ValueError):
            publisher.proof_files(corrupted,corrupted['publications'][0],signed)
        for key,value in [('proof_id','1'*64),('document_digest','2'*64),('url',self.pdf_url)]:
            with self.assertRaises(ValueError):
                publisher.proof_files(self.payload,self.item,signed|{key:value})

    @skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'isolated PostgreSQL required')
    def test_offline_archive_and_search_are_idempotent_and_contest_bound(self):
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'],autocommit=True) as c,c.transaction(force_rollback=True):
            result = publish_act(c,self.act)
            contest,sequence = result['contest_id'],result['sequence']
            payload = dict(self.payload,reader_publications=[0])
            key = ('1'*64,ROOT['id'],DAY,1)
            c.execute("""INSERT INTO dentro_iaia_date_range_checkpoint
                (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
                VALUES(%s,%s,%s,%s,%s,%s,%s)""",(*key,'2'*64,digest(canonical(payload)),Jsonb(payload)))
            c.execute("""INSERT INTO dentro_iaia_official_act_intake
                (run_id,root_id,publication_day,attempt,ordinal,state,lifecycle_sequence)
                VALUES (%s,%s,%s,%s,0,'delivered_to_outbox',%s)""",(*key,sequence))
            bad_payload = deepcopy(payload)
            next(r for r in bad_payload['requests'] if r['url']==self.pdf_url)['parent']=doe.ROOT
            c.execute('UPDATE dentro_iaia_date_range_checkpoint SET payload=%s,receipt_digest=%s WHERE run_id=%s',
                      (Jsonb(bad_payload),digest(canonical(bad_payload)),key[0]))
            with self.assertLogs(publisher.__name__,level='WARNING'):
                self.assertTrue(replay(c)['complete'])
            self.assertEqual(c.execute('SELECT count(*) FROM dentro_iaia_publisher_attachment').fetchone(),(0,))
            c.execute('UPDATE dentro_iaia_date_range_checkpoint SET payload=%s,receipt_digest=%s WHERE run_id=%s',
                      (Jsonb(payload),digest(canonical(payload)),key[0]))
            for _ in range(2):
                replay(c)
            store = _Objects()
            for _ in range(3):
                advance(c,store,self.directory,(self.directory,),network=_offline)
            worker=Worker(store)
            self.addCleanup(worker.close)
            worker.run(c)
            replay(c)
            self.assertEqual(worker.run(c), {})
            parent=official_documents.select_document(c,contest,self.act)
            child,=official_documents.attachment_page(c,contest,self.act,1)
            self.assertEqual((parent['format'],child['digest']),('gazette_json',digest(self.pdf)))
            self.assertEqual(official_documents.page_text(c,parent['digest'],1)[0],'indexed')
            self.assertEqual(official_documents.page_text(c,child['digest'],1)[0],'indexed')
            snapshot=c.execute('SELECT snapshot FROM dentro_iaia_official_act_snapshot WHERE contest_id=%s',(contest,)).fetchone()[0]
            search=consultation_evidence.search(c,dict(contest=str(contest),revision=snapshot['revision'],
                scope=consultation_evidence.scope_digest(snapshot),question='escolas municipais'))
            self.assertIn(child['id'],[citation['attachment'] for citation in search['citations']])
            self.assertEqual(official_documents.publisher_attachments(c,contest,self.act|{'source':self.act['source']|{'proof_id':'0'*64}}),[])

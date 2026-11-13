"""Legacy PDF bridges must obey the same current decisions as workspace readers."""
import gzip
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_document_validation_status as progress
import test_ingestion_contracts as contracts
from app.document_pipeline import stored_document
from app.document_quality import POLICY_VERSION
from app.pdf_refresh import refresh_pdf_text
from app.page_validation_store import retain_decision,retain_policy
from app.page_validation_readers import MissingValidationRequirement
from app.document_facts import request_document_facts,seed_document_facts


class LegacyReadersTest(progress.DocumentProgressTest):
    def fixture(self):
        from app.ingestion_routes import set_route
        workspace,digest,policy,ids=self.prepare_document()
        with self.repo.connection() as db:
            db.execute('INSERT INTO document_processing VALUES (?,?,?,?,?,?,?)',
                (digest,POLICY_VERSION,'validated',3,100,json.dumps({'policy_version':POLICY_VERSION}),0))
            db.execute('UPDATE document_page_versions SET validation=? WHERE digest=?',
                (json.dumps({'accepted':True}),digest))
            epoch=db.execute("SELECT epoch FROM ingestion_routes WHERE id='shared-resources'").fetchone()[0]
        # These are legacy consumers of already-enrolled bytes, not v2 producers.
        set_route(self.repo,'shared-resources','legacy',epoch,{'reason':'legacy reader compatibility fixture'})
        return digest,policy,ids

    def reject(self,digest,policy,ids):
        with self.repo.connection() as db:
            decision=retain_decision(db,ids[1][0],policy,
                [{'role':'review-rejection','ordinal':0,'kind':'candidate','id':ids[1][0]}],
                'rejected','Review rejection',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=? AND page=1',
                (decision,digest))

    def document(self,digest):
        return {'archive_key':'fixture/'+digest,'sha256':digest,'media_type':'application/pdf',
                'pages':[{'page':1,'text':'STALE INPUT'}]}

    def stale_cache(self,digest):
        path=Path(os.environ['DENTRO_DATA_DIR'])/'pdf-text-cache'/ (digest+'-v3.json.gz')
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_bytes(gzip.compress(json.dumps({'status':'extracted','engine':'native_ocr',
            'pages':[{'page':1,'text':'STALE DISK TEXT'}]}).encode()))

    def test_rejected_page_is_withheld_even_with_existing_disk_cache(self):
        digest,policy,ids=self.fixture();self.reject(digest,policy,ids);self.stale_cache(digest)
        with patch('app.pdf_refresh._extract_archive',side_effect=AssertionError('Read invoked extraction')):
            for result in (stored_document(self.repo,digest),refresh_pdf_text(self.document(digest),extract=True,repo=self.repo)):
                self.assertEqual([p['page'] for p in result['pages']],[2,3])
                self.assertEqual(result['status'],'extracted_partial')

    def test_missing_requirement_blocks_existing_cache(self):
        digest,_,_=self.fixture();self.stale_cache(digest)
        with self.repo.connection() as db:db.execute('DELETE FROM page_validation_requirements WHERE document_sha256=?',(digest,))
        for read in (lambda:stored_document(self.repo,digest),lambda:refresh_pdf_text(self.document(digest),repo=self.repo)):
            with self.assertRaises(MissingValidationRequirement):read()

    def test_rotated_policy_without_selection_exposes_no_pages(self):
        digest,_,_=self.fixture();self.stale_cache(digest)
        with self.repo.connection() as db:
            policy=retain_policy(db,'changed-rules','c'*64,'fixture')
            db.execute('UPDATE page_validation_requirements SET policy_id=? WHERE document_sha256=?',(policy,digest))
        result=refresh_pdf_text(self.document(digest),repo=self.repo)
        self.assertEqual(result['pages'],[]);self.assertEqual(result['status'],'extracted_partial')

    def test_current_selected_text_survives_false_legacy_flags_and_missing_processing(self):
        digest,_,_=self.fixture();self.stale_cache(digest)
        with self.repo.connection() as db:
            db.execute('UPDATE document_page_versions SET payload=?,validation=? WHERE digest=?',
                (json.dumps({'page':1,'text':'STALE RAW TEXT'}),json.dumps({'accepted':False}),digest))
            db.execute('DELETE FROM document_processing WHERE digest=?',(digest,))
        result=refresh_pdf_text(self.document(digest),repo=self.repo)
        self.assertEqual([p['page'] for p in result['pages']],[1,2,3]);self.assertEqual(result['status'],'extracted')
        self.assertTrue(all('STALE' not in p['text'] for p in result['pages']))

    def test_facts_reject_a_selection_changed_after_read(self):
        digest,policy,ids=self.fixture();document=stored_document(self.repo,digest)
        self.reject(digest,policy,ids)
        self.queue.enqueue('fixture','fact-fence',{});job=self.queue.claim(['fixture'])
        with self.assertRaisesRegex(ValueError,'current selected validation'):
            request_document_facts(self.repo,job,'fixture/'+digest,document)
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM document_fact_requests').fetchone()[0],0)

    def test_seeding_uses_only_current_allowed_pages(self):
        digest,policy,ids=self.fixture();self.reject(digest,policy,ids)
        self.queue.enqueue('document_facts_seed','seed-current',{'archive_key':'fixture/'+digest})
        job=self.queue.claim(['document_facts_seed']);seed_document_facts(self.repo,job)
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM document_fact_requests').fetchone()[0],1)
        self.assertEqual([p['page'] for p in stored_document(self.repo,digest)['pages']],[2,3])

    def test_isolated_act_checks_current_pages_without_widening(self):
        digest,policy,ids=self.fixture()
        page=stored_document(self.repo,digest)['pages'][0]
        text=page['text'].splitlines()[0]
        document={**self.document(digest),'act_isolated':True,'pages':[{'page':1,'text':text}]}
        current=refresh_pdf_text(document,repo=self.repo)
        self.assertEqual(current['pages'][0]['text'],text)
        self.reject(digest,policy,ids)
        self.assertEqual(refresh_pdf_text(document,repo=self.repo)['pages'],[])

    def test_isolated_progress_does_not_include_unrelated_rejected_pages(self):
        digest,policy,ids=self.fixture()
        page=stored_document(self.repo,digest)['pages'][1]
        self.reject(digest,policy,ids)
        document={**self.document(digest),'act_isolated':True,'pages':[{'page':2,'text':page['text'].splitlines()[0]}]}
        result=refresh_pdf_text(document,repo=self.repo)
        self.assertEqual(result['validation']['unresolved_pages'],[])
        self.assertEqual(result['validation']['total_pages'],1)

    def test_never_enrolled_stored_legacy_remains_usable(self):
        digest='a'*64
        with self.repo.connection() as db:
            db.execute('INSERT INTO document_processing VALUES (?,?,?,?,?,?,?)',
                (digest,POLICY_VERSION,'validated',1,100,json.dumps({'policy_version':POLICY_VERSION}),0))
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (digest,1,'native',POLICY_VERSION,json.dumps({'page':1,'text':'Genuine legacy text'}),json.dumps({'accepted':True}),0))
        self.assertEqual(stored_document(self.repo,digest)['pages'][0]['text'],'Genuine legacy text')

    def test_old_processing_status_cannot_confirm_a_missing_page_inventory(self):
        digest,_,_=self.fixture()
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_pdf_metadata WHERE digest=?',(digest,))
            db.execute('UPDATE document_processing SET total_pages=1 WHERE digest=?',(digest,))
        result=stored_document(self.repo,digest)
        self.assertEqual([p['page'] for p in result['pages']],[1,2,3])
        self.assertEqual(result['status'],'extracted_partial')
        self.assertFalse(result['validation']['total_pages_confirmed'])

    def test_semantic_index_does_not_receive_rejected_pages(self):
        from app.extraction_jobs import index_archive
        digest,policy,ids=self.fixture();self.reject(digest,policy,ids)
        document={**self.document(digest),'id':'fixture','title':'Official document'}
        self.stale_cache(digest)
        with self.repo.connection() as db:
            db.execute('INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at) VALUES (?,?,?,?,0)',
                ('fixture/'+digest,'index-fixture',json.dumps(document),'extracted'))
        self.queue.enqueue('semantic_index','index-current',{'archive_key':'fixture/'+digest})
        job=self.queue.claim(['semantic_index'])
        with patch('app.semantic_search.index_passages') as write:
            index_archive(self.repo,job)
            self.assertEqual({p['page'] for p in write.call_args.args[0]},{2,3})
        with self.repo.connection() as db:db.execute('DELETE FROM page_validation_requirements WHERE document_sha256=?',(digest,))
        with patch('app.semantic_search.index_passages') as write,self.assertRaises(MissingValidationRequirement):
            index_archive(self.repo,job)
        write.assert_not_called()

    def test_fact_revision_tracks_current_generation_without_duplicate_jobs(self):
        digest,_,_=self.fixture()
        self.queue.enqueue('fixture','revision-reader',{});job=self.queue.claim(['fixture'])
        key='fixture/'+digest
        request_document_facts(self.repo,job,key,stored_document(self.repo,digest))
        with self.repo.connection() as db:
            before=db.execute('SELECT requested_revision FROM document_fact_requests').fetchone()[0]
            db.execute('UPDATE page_validation_selections SET generation=generation+1 WHERE document_sha256=?',(digest,))
        request_document_facts(self.repo,job,key,stored_document(self.repo,digest))
        with self.repo.connection() as db:
            self.assertNotEqual(before,db.execute('SELECT requested_revision FROM document_fact_requests').fetchone()[0])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='document_classification'").fetchone()[0],1)

    def test_document_digest_cannot_disagree_with_its_archive_key(self):
        from app.pdf_text import ExtractionError
        digest,_,_=self.fixture()
        with self.assertRaisesRegex(ExtractionError,'identity conflicts'):
            refresh_pdf_text({**self.document(digest),'sha256':'f'*64},repo=self.repo)

    def test_enrollment_during_legacy_disk_read_cannot_promote_cached_text(self):
        import app.pdf_refresh as refresh
        digest='a'*64;self.stale_cache(digest)
        original=refresh._read_cache
        def enrolling_read(path):
            result=original(path)
            with self.repo.connection() as db:
                policy=retain_policy(db,'new-enrollment','c'*64,'fixture')
                db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',(digest,policy))
            return result
        with patch('app.pdf_refresh._read_cache',side_effect=enrolling_read):
            result=refresh_pdf_text(self.document(digest),repo=self.repo)
        self.assertEqual(result['pages'],[])
        self.assertEqual(result['status'],'extracted_partial')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class LegacyReadersPostgresTest(LegacyReadersTest):
    repository=contracts.IngestionPostgresTest.repository

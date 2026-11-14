from postgres_fixtures import PostgreSQLFixture as LocalRepository
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import textwrap
import unittest
import uuid
from http.client import RemoteDisconnected
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from collectors.sources import archive_response
from app.coverage_cache import CollectionCoverageCache
from app.catalog_metrics import refresh_metrics, stored_metrics
from app.document_pipeline import advance_vision, stored_document
from app.document_quality import page_quality, corroborates_vision
from app.extraction_jobs import register_documents, dispatch_extraction, extract_archive
from app.job_queue import JobQueue, LeaseLost
from app.pdf_refresh import refresh_pdf_text
from app.pdf_text import ExtractionError, _bounded_output
from app.storage_pressure import collection_pressure
from app.worker import process_job
from app.document_links import collect_document_link
from app.document_quality import ready_for_publication

FIXTURES = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors'


class PageQualityTest(unittest.TestCase):
    def test_archived_full_pdf_cannot_publish_with_only_a_legacy_extracted_flag(self):
        doc = {'archive_key': 'fixture/' + 'a' * 64, 'media_type': 'application/pdf', 'status': 'extracted'}
        with patch.dict(os.environ, {'DENTRO_REQUIRE_VALIDATED_PDF': '1'}):
            self.assertFalse(ready_for_publication(doc))
            self.assertTrue(ready_for_publication({**doc, 'validation_policy': 1,
                'validation': {'unresolved_pages': [], 'accepted_pages': 1, 'total_pages': 1}}))
    def test_native_text_does_not_hide_a_large_image_or_missing_numbers(self):
        page = {'page': 1, 'text': 'Official information with sufficiently long readable native text on this page.'}
        for check in ({'large_image_region': True}, {'missing_numeric_tokens': ['5000']}):
            self.assertFalse(page_quality({**page, 'native_verification': check}, 'native')['accepted'])

    def test_secondary_parser_errors_escalate_instead_of_killing_extraction(self):
        from app.document_stages import native_evidence
        from pypdf.errors import LimitReachedError, PdfStreamError
        class UnreadableSecondary:
            def __init__(self, error):
                self.error = error
            def extract_text(self, **kwargs):
                raise self.error
        text = 'Official native text with salary 5000 and enough letters for verification.'
        for error in (LimitReachedError('token budget'), PdfStreamError('LZW stream')):
            proof = native_evidence(UnreadableSecondary(error), text)
            page = {'page': 1, 'text': text, 'native_verification': proof}
            self.assertEqual(page_quality(page, 'native')['reason'], 'secondary_parser_unavailable')
            self.assertTrue(page_quality({**page, 'ocr_confidence': 95}, 'ocr', page)['accepted'])

    def test_damaged_text_and_columns_require_escalation(self):
        for text in ('texto (cid:123) ilegível com letras suficientes',
                     'Cargo   Vagas   Salário\nAnalista   2   5000'):
            self.assertFalse(page_quality({'page': 1, 'text': text}, 'native')['accepted'])

    def test_numeric_evidence_cannot_disappear_during_layout_recovery(self):
        original = {'page': 1, 'text': 'Cargo de analista com remuneração mensal prevista de 5000 reais.'}
        candidate = {**original, 'text': original['text'].replace('5000', '500')}
        self.assertEqual(page_quality(candidate, 'layout', original)['reason'], 'numeric_evidence_missing')

    def test_model_confidence_is_not_independent_verification(self):
        page = {'page': 1, 'text': 'Texto perfeitamente legível com informações do documento público.'}
        self.assertFalse(page_quality(page, 'vision')['accepted'])
        self.assertFalse(corroborates_vision('Salário de 9000 reais para o cargo de analista',
            {'text': 'Salário de 5000 reais para o cargo de analista', 'confidence': 99}))


class ProgressiveDocumentTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name,
            'DENTRO_PROGRESSIVE_EXTRACTION': '1', 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'})
        env.start(); self.addCleanup(env.stop)
        self.repo = LocalRepository(str(self.root / 'test.sqlite'))
        self.queue = JobQueue(self.repo)

    def register(self, fixture=None, source='fixture', url='https://publisher.example.org/notice.pdf', text=None, page_count=2):
        if fixture is None:
            writer = PdfWriter()
            for _ in range(page_count):
                page = writer.add_blank_page(width=595, height=842)
                font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                    NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
                page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
                content = DecodedStreamObject()
                literal = 'Official notice with sufficient readable native text to verify the complete page.' if text is None else text
                lines = ' T* '.join('(' + line + ') Tj' for line in textwrap.wrap(literal, width=75,
                    break_long_words=False, break_on_hyphens=False))
                content.set_data(('BT /F1 12 Tf 10 700 Td 16 TL ' + lines + ' ET').encode())
                page[NameObject('/Contents')] = writer._add_object(content)
            output = io.BytesIO(); writer.write(output); body = output.getvalue()
        else:
            body = (FIXTURES / fixture).read_bytes()
        key = archive_response(source, body, hashlib.sha256(body).hexdigest())
        document = {'url': url, 'title': 'Edital', 'archive_key': key, 'media_type': 'application/pdf',
                    'kind': 'edital', 'sha256': key.split('/')[1], 'status': 'pending', 'pages': []}
        register_documents(self.repo, [{'url': 'https://publisher.example.org/', 'title': 'Diário', 'documents': [document]}])
        return document

    def step(self):
        dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
        job = self.queue.claim(['extraction'])
        self.assertIsNotNone(job)
        result = extract_archive(self.repo, job)
        self.queue.finish(job)
        return result

    def test_real_native_pdf_is_validated_without_loading_layout_or_vision(self):
        document = self.register()
        result = self.step()
        self.assertEqual(result['status'], 'extracted')
        with self.repo.connection() as db:
            stages = [row['stage'] for row in db.execute('SELECT DISTINCT stage FROM document_page_versions')]
        self.assertEqual(stages, ['native'])
        stored = stored_document(self.repo, document['sha256'])
        self.assertEqual(stored['validation']['accepted_pages'], 2)
        self.assertTrue((self.root / 'source-archive' / document['archive_key']).exists())

    def test_progressive_publication_does_not_disable_semantic_indexing(self):
        with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_PUBLICATION': '1',
                                    'DENTRO_SEMANTIC_URL': 'http://semantic.example'}):
            document = self.register()
            self.assertEqual(self.step()['status'], 'extracted')
            job = self.queue.claim(['semantic_index'])
            self.assertIsNotNone(job)
            self.assertEqual(job['payload']['archive_key'], document['archive_key'])

    def test_validated_files_handoff_classification_without_blocking_extraction(self):
        document = self.register()
        self.assertEqual(self.step()['status'], 'extracted')
        job = self.queue.claim(['document_classification'])
        self.assertIsNotNone(job)
        self.assertEqual(job['payload']['archive_key'], document['archive_key'])
        self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'succeeded')

    def test_queue_handoff_rolls_back_with_its_parent_transaction(self):
        with self.assertRaises(RuntimeError):
            with self.repo.connection() as db:
                self.queue.enqueue('document_classification', 'rollback-handoff', {'archive_key': 'fixture'}, transaction=db)
                raise RuntimeError('Interrupted transaction')
        self.assertIsNone(self.queue.get('rollback-handoff'))

    def test_interrupted_publication_replays_effects_without_duplicate_source_runs(self):
        document = self.register()
        self.repo.record_source_run('fixture', {'status': 'partial', 'checked_at': '2026-11-01T10:00:00Z',
            'observations': [{'url': 'https://publisher.example.org/', 'title': 'Publication', 'documents': [document]}]})
        self.step()
        job = self.queue.claim(['document_classification'])
        with patch('app.extraction_jobs.register_documents', side_effect=OSError('Storage temporarily unavailable')):
            self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'retry')
        before = [run for run in self.repo.source_runs() if run.get('collection_mode') == 'reclassification']
        self.assertEqual(len(before), 1)
        self.assertNotIn('materialized_at', before[0])
        self.queue.promote(job['job_key'], job['payload'])
        retry = self.queue.claim(['document_classification'])
        self.assertEqual(process_job(self.repo, self.queue, retry, str(self.root / 'catalog.json')), 'succeeded')
        after = [run for run in self.repo.source_runs() if run.get('collection_mode') == 'reclassification']
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0]['id'], before[0]['id'])
        self.assertIn('materialized_at', after[0])

    def test_new_quality_policy_is_not_suppressed_by_an_older_classification_marker(self):
        document = self.register()
        original = self.repo.record_source_run('fixture', {'status': 'partial', 'checked_at': '2026-11-01T10:00:00Z',
            'observations': [{'url': 'https://publisher.example.org/', 'title': 'Publication', 'documents': [document]}]})
        observation = self.repo.source_observations(original)[0]
        result = {'status': 'partial', 'checked_at': '2026-11-01T10:00:00Z', 'collection_mode': 'reclassification',
                  'reclassified_observation_id': observation['id'], 'target_version': 12,
                  'extraction_archive_key': document['archive_key'], 'observations': [observation]}
        first = self.repo.record_source_run('fixture', {**result, 'extraction_policy_version': 1})
        second = self.repo.record_source_run('fixture', {**result, 'extraction_policy_version': 2})
        self.assertNotEqual(first, second)
        self.assertEqual(self.repo.record_source_run('fixture', {**result, 'extraction_policy_version': 2}), second)

    def test_missing_disposable_cache_is_rebuilt_from_database(self):
        document = self.register(); self.step()
        cache = self.root / 'pdf-text-cache' / (document['sha256'] + '-v3.json.gz')
        cache.unlink()
        result = refresh_pdf_text(document, repo=self.repo)
        self.assertEqual(result['status'], 'extracted')
        self.assertEqual(len(result['pages']), 2)
        self.assertTrue(cache.exists())

    def test_deferred_collection_restores_validated_evidence_without_repeating_extraction(self):
        document = self.register(); self.step()
        cache = self.root / 'pdf-text-cache' / (document['sha256'] + '-v3.json.gz')
        cache.unlink()
        with patch.dict(os.environ, {'DENTRO_REQUIRE_VALIDATED_PDF': '1'}):
            run = self.repo.record_source_run('fixture', {'status': 'partial', 'checked_at': '2026-11-01T10:00:00Z',
                'observations': [{'url': 'https://publisher.example.org/', 'title': 'Publication', 'documents': [document]}]})
        stored = self.repo.source_observations(run)[0]['documents'][0]
        self.assertEqual(stored['status'], 'extracted')
        self.assertEqual(stored['validation_policy'], 1)
        self.assertEqual(stored['validation']['accepted_pages'], 2)
        self.assertEqual(len(stored['pages']), 2)

    def test_duplicate_urls_share_physical_bytes_and_page_extraction(self):
        first = self.register()
        second = self.register(source='another', url='https://publisher.example.org/another.pdf')
        with patch('app.pdf_text._bounded_output', wraps=_bounded_output) as process:
            self.step(); self.step()
        native_calls = [call for call in process.call_args_list if Path(call.args[0][0]).name == 'pdftotext']
        self.assertEqual(len(native_calls), 1)
        paths = [self.root / 'source-archive' / document['archive_key'] for document in (first, second)]
        self.assertEqual(paths[0].stat().st_ino, paths[1].stat().st_ino)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM document_origins').fetchone()['n'], 2)

    def test_scanned_page_resumes_from_native_to_layout_then_real_ocr(self):
        document = self.register('scanned_official_act.pdf')
        self.assertEqual(self.step()['status'], 'extracted_partial')
        with patch('app.layout_engine.convert_pages', side_effect=ExtractionError('Unavailable layout runtime')):
            self.assertEqual(self.step()['status'], 'extracted_partial')
        result = self.step()
        self.assertEqual(result['status'], 'extracted')
        pages = refresh_pdf_text(document)['pages']
        self.assertTrue(all(page['extraction_method'] == 'ocr' for page in pages))

    def test_cpu_ocr_queue_finishes_without_occupying_the_layout_worker(self):
        from app.document_pipeline import advance_ocr
        with patch.dict(os.environ, {'DENTRO_SEPARATE_OCR': '1'}):
            self.register('scanned_official_act.pdf')
            self.step()
            with patch('app.layout_engine.convert_pages', side_effect=ExtractionError('Unsupported layout')):
                self.assertEqual(self.step()['status'], 'waiting_ocr')
            dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
            self.assertIsNone(self.queue.claim(['extraction']))
            ocr = self.queue.claim(['document_ocr'])
            self.assertIsNotNone(ocr)
            self.assertEqual(advance_ocr(self.repo, ocr)['status'], 'extracted')
            self.queue.finish(ocr)
            self.assertEqual(self.step()['status'], 'extracted')
            self.assertIsNotNone(self.queue.claim(['document_classification']))

    def test_malformed_ocr_words_handoff_to_vision_without_stranding_document(self):
        from app.document_pipeline import advance_ocr
        with patch.dict(os.environ, {'DENTRO_SEPARATE_OCR': '1'}):
            document = self.register('scanned_official_act.pdf')
            self.step()
            with patch('app.layout_engine.convert_pages', side_effect=ExtractionError('Unsupported layout')):
                self.assertEqual(self.step()['status'], 'waiting_ocr')
            job = self.queue.claim(['document_ocr'])
            with patch('app.document_stages.recognize_page', side_effect=ValueError('Malformed OCR word data')):
                result = advance_ocr(self.repo, job)
            self.assertNotEqual(result['status'], 'waiting_ocr')
            self.assertIsNotNone(self.queue.claim(['document_vision']))
            with self.repo.connection() as db:
                row = db.execute("SELECT validation FROM document_page_versions WHERE digest=? AND stage='ocr'",
                                 (document['sha256'],)).fetchone()
            check = json.loads(row['validation'])
            self.assertFalse(check['accepted'])
            self.assertEqual(check['detail'], 'Malformed OCR word data')

    def test_opening_notices_enter_the_catalog_lane(self):
        with patch.dict(os.environ, {'DENTRO_PRIORITIZE_CATALOG': '1'}):
            self.register()
            dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
            self.assertIsNotNone(self.queue.claim(['catalog_extraction']))

    def test_adjacent_layout_pages_share_one_conversion(self):
        from app.document_pipeline import escalation_state
        document=self.register(page_count=4)
        path=str(self.root/'source-archive'/document['archive_key'])
        self.queue.enqueue('extraction', 'layout-batch-test', {})
        job = self.queue.claim(['extraction'])
        native = {'page': 1, 'text': 'Official publication with sufficiently readable native text for testing.'}
        versions = {number: {'native': ({**native, 'page': number}, {'accepted': False})} for number in (1, 2, 4)}
        pages = [{**native, 'page': number, 'extraction_method': 'docling', 'layout': {'export_revision': 2}} for number in (1, 2)]
        with patch('app.layout_engine.convert_pages', return_value=pages) as convert:
            escalation_state(self.repo, job, path, document['sha256'], versions)
        convert.assert_called_once_with(path, 1, 2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM document_page_versions').fetchone()['n'], 2)

    def test_legacy_numeric_rejection_is_upgraded_once_with_old_evidence_preserved(self):
        from app.document_pipeline import next_page_stage
        document = self.register(text='Short')
        self.step()
        legacy = {'page': 1, 'text': 'Original layout omitted the footer.', 'layout': {'blocks': 2}}
        check = {'accepted': False, 'reason': 'numeric_evidence_missing'}
        with self.repo.connection() as db:
            db.execute('''INSERT INTO document_page_versions
                (digest,page,stage,policy_version,payload,validation,created_at) VALUES (?,?,?,?,?,?,?)''',
                (document['sha256'], 1, 'layout', 1, json.dumps(legacy), json.dumps(check), int(time.time())))
        pages = [{'page': number, 'text': 'Restored official publication with complete readable text.',
                  'extraction_method': 'docling', 'layout': {'export_revision': 2}} for number in (1, 2)]
        with patch('app.layout_engine.convert_pages', return_value=pages):
            self.assertEqual(self.step()['status'], 'extracted')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM document_page_versions WHERE stage='layout' AND page=1").fetchone()
        self.assertEqual(json.loads(row['payload'])['previous_layout']['payload'], legacy)
        states = {'native': ({'page': 1, 'text': 'Native'}, {'accepted': False}),
                  'layout': (pages[0], check)}
        self.assertEqual(next_page_stage(states), 'ocr')

    def test_batched_vision_preserves_other_page_results_when_one_json_response_is_bad(self):
        with patch.dict(os.environ, {'DENTRO_VISION_BATCH_PAGES': '2'}):
            document = self.register(text='Short')
            self.step()
            with patch('app.layout_engine.convert_pages', side_effect=ExtractionError('Unsupported layout')):
                self.step()
            with patch('app.pdf_ocr.shutil.which', return_value=None):
                self.step()
            job = self.queue.claim(['document_vision'])
            self.assertEqual(job['payload']['pages'], [1, 2])
            content = json.dumps({'text': 'This response is readable but correctly marked uncertain.', 'uncertain': True})
            results = {'results': [{'response': {'message': {'content': '{broken'}}},
                                   {'response': {'message': {'content': content}}}]}
            with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                    patch('app.document_stages.urlopen', return_value=io.BytesIO(json.dumps(results).encode())):
                self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'retry')
            with self.repo.connection() as db:
                rows = db.execute("SELECT page,validation FROM document_page_versions WHERE stage='vision'").fetchall()
            self.assertEqual([row['page'] for row in rows], [2])
            self.assertEqual(json.loads(rows[0]['validation'])['reason'], 'vision_not_independently_verified')
            self.assertEqual(self.queue.get(job['job_key'])['state'], 'queued')

    def test_vision_pair_waits_for_the_second_cpu_result(self):
        from app.document_pipeline import queue_page_stages
        page = {'page': 1, 'text': ''}
        rejected = (page, {'accepted': False})
        versions = {1: {'native': rejected, 'layout': rejected, 'ocr': rejected},
                    2: {'native': rejected, 'layout': rejected}}
        key = 'fixture/' + 'a' * 64
        job = {'payload': {'archive_key': key}}
        with patch.dict(os.environ, {'DENTRO_SEPARATE_OCR': '1', 'DENTRO_VISION_BATCH_PAGES': '2'}):
            queue_page_stages(self.repo, job, 'a' * 64, versions)
            self.assertIsNone(self.queue.claim(['document_vision']))
            versions[2]['ocr'] = rejected
            queue_page_stages(self.repo, job, 'a' * 64, versions)
            queued = self.queue.claim(['document_vision'])
            self.assertEqual(queued['payload']['pages'], [1, 2])

    def prepare_vision(self):
        document = self.register('scanned_official_act.pdf')
        self.step()
        with patch('app.layout_engine.convert_pages', side_effect=ExtractionError('Unsupported layout')):
            self.step()
        with patch('app.pdf_ocr.shutil.which', return_value=None):
            self.assertEqual(self.step()['status'], 'waiting_vision')
        job = self.queue.claim(['document_vision'])
        self.assertIsNotNone(job)
        return document, job

    def test_unverified_vision_output_is_quarantined_without_retrying_completed_stages(self):
        document, job = self.prepare_vision()
        content = json.dumps({'text': 'Uncertain recovered content from the image.', 'uncertain': True})
        response = io.BytesIO(json.dumps({'message': {'content': content}}).encode())
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', return_value=response) as service:
            result = advance_vision(self.repo, job)
        self.assertEqual(json.loads(service.call_args.args[0].data)['format']['required'], ['text', 'uncertain'])
        self.assertEqual(result['status'], 'quarantined')
        self.queue.finish(job)
        dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
        self.assertIsNone(self.queue.claim(['extraction']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM document_page_versions').fetchone()['n'], 4)
        self.assertTrue((self.root / 'source-archive' / document['archive_key']).exists())

    def test_gpu_admission_wait_does_not_spend_vision_retries(self):
        _, job = self.prepare_vision()
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', side_effect=HTTPError('http://gateway.example', 503, 'Busy', {}, None)):
            self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'deferred')
        current = self.queue.get(job['job_key'])
        self.assertEqual(current['state'], 'queued')
        self.assertEqual(current['attempts'], 0)

    def test_exhausted_vision_response_failure_is_retained_in_quarantine(self):
        document, job = self.prepare_vision()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET max_attempts=1 WHERE id=?', (job['id'],))
        job['max_attempts'] = 1
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', return_value=io.BytesIO(b'{broken')):
            self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'retry')
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'dead')
        self.assertEqual(stored_document(self.repo, document['sha256'])['status'], 'quarantined')
        self.assertTrue((self.root / 'source-archive' / document['archive_key']).exists())
        self.assertTrue(self.queue.retry(job['id']))
        retried = self.queue.claim(['document_vision'])
        content = json.dumps({'text': 'Uncertain recovered content from the image.', 'uncertain': True})
        response = io.BytesIO(json.dumps({'message': {'content': content}}).encode())
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', return_value=response):
            self.assertEqual(advance_vision(self.repo, retried)['status'], 'quarantined')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE stage='vision'").fetchone()
        self.assertEqual(json.loads(row['validation'])['reason'], 'vision_not_independently_verified')
        self.assertEqual(json.loads(row['payload'])['response_failures'][0]['validation']['reason'],
                         'vision_response_retries_exhausted')

    def test_service_outages_preserve_attempts_and_do_not_reject_pages(self):
        document, job = self.prepare_vision()
        errors = [HTTPError('http://gateway.example', 502, 'Bad Gateway', {}, None),
                  URLError(ConnectionRefusedError(111, 'Connection refused')),
                  RemoteDisconnected('Remote end closed connection'), TimeoutError('Timed out')]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                        patch('app.document_stages.urlopen', side_effect=error):
                    self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'deferred')
                current = self.queue.get(job['job_key'])
                self.assertEqual(current['attempts'], 0)
                self.assertEqual(current['state'], 'queued')
                if isinstance(error, URLError) and not isinstance(error, HTTPError):
                    self.assertIn('ConnectionRefusedError errno=111', current['last_error'])
                self.assertEqual(stored_document(self.repo, document['sha256'])['status'], 'waiting_vision')
                with self.repo.connection() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM document_page_versions WHERE stage='vision'").fetchone()['n'], 0)
                    db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
                job = self.queue.claim(['document_vision'])

    def test_malformed_response_retries_until_limit_without_repeating_cpu_stages(self):
        document, job = self.prepare_vision()
        for attempt in range(1, 6):
            with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                    patch('app.document_stages.urlopen', return_value=io.BytesIO(b'{broken')):
                self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'retry')
            current = self.queue.get(job['job_key'])
            self.assertEqual(current['attempts'], attempt)
            self.assertEqual(current['state'], 'dead' if attempt == 5 else 'queued')
            with self.repo.connection() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM document_page_versions WHERE stage!='vision'").fetchone()['n'], 3)
                if attempt < 5:
                    self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM document_page_versions WHERE stage='vision'").fetchone()['n'], 0)
                    db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
            if attempt < 5:
                job = self.queue.claim(['document_vision'])
        self.assertEqual(stored_document(self.repo, document['sha256'])['status'], 'quarantined')

    def test_legacy_transport_failure_can_be_recovered_by_explicit_retry(self):
        from app.document_pipeline import quarantine_vision_failure
        document, job = self.prepare_vision()
        quarantine_vision_failure(self.repo, job, 'URLError')
        self.queue.finish(job)
        self.queue.enqueue('document_vision', job['job_key'], job['payload'])
        job = self.queue.claim(['document_vision'])
        content = json.dumps({'text': 'Uncertain recovered content from the image.', 'uncertain': True})
        response = io.BytesIO(json.dumps({'message': {'content': content}}).encode())
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', return_value=response):
            self.assertEqual(advance_vision(self.repo, job)['status'], 'quarantined')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM document_page_versions WHERE stage='vision'").fetchone()
        self.assertEqual(json.loads(row['payload'])['transport_failures'][0]['validation']['reason'], 'vision_retries_exhausted')

    def test_legacy_json_failure_is_replaced_when_the_completed_job_is_requeued(self):
        _, job = self.prepare_vision()
        with self.repo.connection() as db:
            db.execute('''INSERT INTO document_page_versions
                (digest,page,stage,policy_version,payload,validation,created_at) VALUES (?,?,?,?,?,?,?)''',
                (job['payload']['archive_key'].split('/')[1], job['payload']['page'], 'vision', 1,
                 json.dumps({'page': job['payload']['page'], 'text': '', 'extraction_method': 'vision'}),
                 json.dumps({'accepted': False, 'reason': 'JSONDecodeError'}), int(time.time())))
        content = json.dumps({'text': 'Recovered content with uncertainty correctly marked.', 'uncertain': True})
        response = io.BytesIO(json.dumps({'message': {'content': content}}).encode())
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', return_value=response):
            advance_vision(self.repo, job)
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE stage='vision'").fetchone()
        self.assertEqual(json.loads(row['validation'])['reason'], 'vision_not_independently_verified')
        self.assertEqual(json.loads(row['payload'])['response_failures'][0]['validation']['reason'], 'JSONDecodeError')

    def test_response_retry_exhaustion_updates_legacy_transport_evidence(self):
        from app.document_pipeline import quarantine_vision_failure
        _, job = self.prepare_vision()
        quarantine_vision_failure(self.repo, job, 'URLError')
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET max_attempts=1 WHERE id=?', (job['id'],))
        job['max_attempts'] = 1
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', return_value=io.BytesIO(b'{broken')):
            process_job(self.repo, self.queue, job, str(self.root / 'catalog.json'))
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'dead')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE stage='vision'").fetchone()
        self.assertEqual(json.loads(row['validation'])['reason'], 'vision_response_retries_exhausted')
        self.assertEqual(json.loads(row['payload'])['transport_failures'][0]['validation']['reason'], 'vision_retries_exhausted')

    def test_recovered_quarantined_document_reaches_classification(self):
        from app.document_pipeline import quarantine_vision_failure
        from app.pdf_ocr import recognize_page
        document, job = self.prepare_vision()
        quarantine_vision_failure(self.repo, job, 'URLError')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT status FROM extraction_documents').fetchone()['status'], 'quarantined')
        path = self.root / 'source-archive' / document['archive_key']
        independent = recognize_page(str(path), job['payload']['page'], _bounded_output)
        self.assertIsNotNone(independent)
        content = json.dumps({'text': independent['text'], 'uncertain': False})
        response = io.BytesIO(json.dumps({'message': {'content': content}}).encode())
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'test-model'}), \
                patch('app.document_stages.urlopen', return_value=response):
            self.assertEqual(advance_vision(self.repo, job)['status'], 'extracted')
        self.queue.finish(job)
        self.assertEqual(self.step()['status'], 'extracted')
        classification = self.queue.claim(['document_classification'])
        self.assertIsNotNone(classification)
        self.assertEqual(classification['payload']['archive_key'], document['archive_key'])

    def test_storage_backpressure_preserves_attempts_and_collection_checkpoint(self):
        self.register()
        checkpoint = self.repo.source_checkpoint('fixture')
        with patch.dict(os.environ, {'DENTRO_MAX_PENDING_DOCUMENTS': '1'}):
            self.assertTrue(collection_pressure(self.repo)['paused'])
            self.queue.enqueue('document_links', 'pressure-test', {'source_id': 'fixture'})
            job = self.queue.claim(['document_links'])
            self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'deferred')
        queued = self.queue.get('pressure-test')
        self.assertEqual(queued['attempts'], 0)
        self.assertEqual(queued['state'], 'queued')
        self.assertEqual(self.repo.source_checkpoint('fixture'), checkpoint)
        with self.assertRaises(LeaseLost):
            self.queue.defer(job, 'stale lease')

    def test_links_found_after_extraction_enter_a_durable_allowlisted_download_job(self):
        from app.collection import configured_targets
        from collectors.registry import validate_source
        owner = self.repo.create_user('pipeline-owner', 'test-password')
        self.repo.set_region_preferences(owner, {'scopes': ['state'], 'branches': ['executive'],
            'states': [{'code': 'MG', 'name': 'Minas Gerais', 'cities': []}],
            'search_terms': ['concurso público'], 'role_terms': ['tecnologia da informação']})
        definition = validate_source({'label': 'Official institution', 'url': 'https://publisher.example.org/',
            'adapter': 'html', 'jurisdiction': 'state', 'branch': 'executive', 'role': 'institution',
            'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
            'config': {'include_root': True}, 'enabled': True})
        self.repo.set_collection_sources(owner, [definition])
        source = configured_targets(self.repo)[0]
        document = self.register(url='https://publisher.example.org/edital.pdf', text=
            'Official publication with information and a retificacao available at https://publisher.example.org/retificacao-2026.pdf')
        self.repo.record_source_run(source['id'], {'status': 'partial', 'checked_at': '2026-11-01T10:00:00Z',
            'observations': [{'url': definition['url'], 'title': 'Official institution',
                              'source_definition': source, 'documents': [document]}]})
        self.assertEqual(self.step()['status'], 'extracted')
        classification = self.queue.claim(['document_classification'])
        self.assertIsNotNone(classification)
        self.assertEqual(process_job(self.repo, self.queue, classification, str(self.root / 'catalog.json')), 'succeeded')
        discovery = self.queue.claim(['document_links_scan'])
        self.assertIsNotNone(discovery)
        self.assertEqual(process_job(self.repo, self.queue, discovery, str(self.root / 'catalog.json')), 'succeeded')
        job = self.queue.claim(['document_links'])
        self.assertIsNotNone(job)
        self.assertEqual(job['payload']['url'], 'https://publisher.example.org/retificacao-2026.pdf')
        rejected = {**job, 'payload': {**job['payload'], 'url': 'https://youtube.com/unrelated'}}
        with self.assertRaises(ValueError):
            collect_document_link(self.repo, rejected)
        body = (FIXTURES / 'mg_two_pages.pdf').read_bytes()
        with patch.dict(os.environ, {'DENTRO_DEFER_PDF_EXTRACTION': '1'}), \
                patch('collectors.documents.fetch', return_value=body):
            self.assertEqual(collect_document_link(self.repo, job)['downloaded'], 1)
        attachment = self.queue.claim(['document_link_attach'])
        self.assertIsNotNone(attachment)
        from app.document_links import attach_document_link
        attach_document_link(self.repo, attachment)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM extraction_documents').fetchone()['n'], 2)

    def test_lost_lease_cannot_store_native_page_results(self):
        self.register()
        dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
        job = self.queue.claim(['extraction'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with self.assertRaises(LeaseLost):
            extract_archive(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM document_page_versions').fetchone()['n'], 0)

    def test_stored_metrics_read_never_recomputes_corpus_and_retains_last_snapshot(self):
        self.assertFalse(stored_metrics(self.repo)[0]['snapshot_ready'])
        self.queue.enqueue('catalog_metrics', 'catalog_metrics', {})
        job = self.queue.claim(['catalog_metrics'])
        refresh_metrics(self.repo, job); self.queue.finish(job)
        with patch.dict(os.environ, {'DENTRO_STORED_COVERAGE': '1'}):
            coverage, statuses = CollectionCoverageCache().read(self.repo)
        self.assertTrue(coverage['snapshot_ready'])
        self.assertEqual(coverage['unique_publications'], 0)
        self.assertEqual(statuses, [])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresProgressiveDocumentTest(ProgressiveDocumentTest):
    def setUp(self):
        super().setUp()
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'progressive_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.queue = JobQueue(self.repo)

import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.document_stages import _vision_payload, decode_vision_response, vision_batch, VisionOutputLimit
from app.worker import process_job
from app.document_pipeline import stored_document, _vision_stage_pending
import test_document_pipeline as pipeline_tests


class VisionRegionRenderingTest(unittest.TestCase):
    def test_real_poppler_regions_are_distinct_and_cover_the_full_page_height(self):
        fixture = str(Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/emater_2026_base.pdf')
        with patch.dict(os.environ, {'DENTRO_VISION_MODEL': 'fixture-model'}):
            images = [base64.b64decode(_vision_payload(fixture, 3, part, 4)['messages'][1]['images'][0]) for part in range(4)]
        self.assertEqual(len(set(images)), 4)
        self.assertTrue(all(body.startswith(b'\xff\xd8') and len(body) < 2 * 1024 * 1024 for body in images))
        # JPEG SOF dimensions prove Poppler applied cropping after scaling instead
        # of returning the same full page for every requested region.
        for body in images:
            offset = 2
            while offset < len(body):
                self.assertEqual(body[offset], 255)
                marker = body[offset + 1]
                length = int.from_bytes(body[offset + 2:offset + 4], 'big')
                if marker in (192, 194):
                    height = int.from_bytes(body[offset + 5:offset + 7], 'big')
                    width = int.from_bytes(body[offset + 7:offset + 9], 'big')
                    self.assertEqual(width, 2000)
                    self.assertTrue(200 < height < 1500)
                    break
                offset += 2 + length
            else:
                self.fail('JPEG dimensions not found')

    def test_truncation_has_a_distinct_typed_failure(self):
        with self.assertRaises(VisionOutputLimit):
            decode_vision_response(json.dumps({'done_reason': 'length', 'message': {'content': '{}'}}))

    def test_existing_two_page_jobs_can_issue_one_request_at_a_time(self):
        fixture = str(Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/emater_2026_base.pdf')
        requests = []
        def respond(request, timeout):
            payload = json.loads(request.data)
            requests.append(payload)
            content = {'text': 'Unverified fixture transcription.', 'uncertain': True}
            result = {'message': {'content': json.dumps(content)}}
            return io.BytesIO(json.dumps({'results': [{'response': result}]}).encode())
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'DENTRO_VISION_MODEL': 'fixture-model', 'DENTRO_VISION_URL': 'http://gateway.example',
                'DENTRO_VISION_REQUESTS_PER_BATCH': '1', 'DENTRO_DATA_DIR': directory}):
            with patch('app.document_stages.urlopen', side_effect=respond):
                results = vision_batch(fixture, [2, 3])
        self.assertEqual([number for number, _ in results], [2, 3])
        self.assertEqual([len(request['requests']) for request in requests], [1, 1])
        self.assertTrue(all(page['independent_verification'] is False for _, page in results))

    def test_invalid_request_batch_size_is_rejected_before_rendering(self):
        with patch.dict(os.environ, {'DENTRO_VISION_REQUESTS_PER_BATCH': '3'}):
            with self.assertRaisesRegex(ValueError, 'one or two requests'):
                vision_batch('/unused.pdf', [1])

    def test_model_upgrade_only_revisits_rejected_evidence(self):
        rejected = ({'text': 'Unaccepted source'}, {'accepted': False, 'reason': 'sparse_or_damaged_text'})
        stages = dict.fromkeys(('native', 'layout', 'ocr'), rejected)
        stages['vision'] = ({'model': 'previous-model'},
                            {'accepted': False, 'reason': 'vision_not_independently_verified'})
        with patch.dict(os.environ, {'DENTRO_VISION_MODEL': 'previous-model'}):
            self.assertFalse(_vision_stage_pending(stages))
        with patch.dict(os.environ, {'DENTRO_VISION_MODEL': 'new-model'}):
            self.assertTrue(_vision_stage_pending(stages))
            stages['vision'] = ({'model': 'previous-model'}, {'accepted': True})
            self.assertFalse(_vision_stage_pending(stages))


class VisionRegionRetryTest(unittest.TestCase):
    setUp = pipeline_tests.ProgressiveDocumentTest.setUp
    register = pipeline_tests.ProgressiveDocumentTest.register
    step = pipeline_tests.ProgressiveDocumentTest.step
    prepare_vision = pipeline_tests.ProgressiveDocumentTest.prepare_vision

    def test_failed_verification_retries_regions_and_retains_a_final_rejection(self):
        document, job = self.prepare_vision()
        def uncertain(request, timeout):
            payload = json.loads(request.data)
            message = {'message': {'content': json.dumps({'text': 'Uncertain text cannot become accepted evidence.', 'uncertain': True})}}
            result = {'results': [{'response': message} for _ in payload['requests']]} if 'requests' in payload else message
            return io.BytesIO(json.dumps(result).encode())
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example',
                'DENTRO_VISION_MODEL': 'fixture-model', 'DENTRO_VISION_VERIFY_REGIONS': '1'}):
            with patch('app.document_stages.urlopen', side_effect=uncertain):
                for parts in (2, 4):
                    self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'retry')
                    current = self.queue.get(job['job_key'])
                    self.assertEqual(current['payload']['vision_parts'][str(job['payload']['page'])], parts)
                    with self.repo.connection() as db:
                        db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
                    job = self.queue.claim(['document_vision'])
                self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'succeeded')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE stage='vision'").fetchone()
        self.assertEqual(json.loads(row['payload'])['vision_regions'], 4)
        self.assertFalse(json.loads(row['validation'])['accepted'])
        self.assertTrue((self.root / 'source-archive' / document['archive_key']).exists())

    def test_dense_page_escalates_to_two_then_four_regions_with_bounded_admission(self):
        document, job = self.prepare_vision()
        requests = []
        def truncated(request, timeout):
            payload = json.loads(request.data); requests.append(payload)
            result = {'done_reason': 'length', 'message': {'content': '{}'}}
            if 'requests' in payload:
                result = {'results': [{'response': result} for _ in payload['requests']]}
            return io.BytesIO(json.dumps(result).encode())
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://gateway.example', 'DENTRO_VISION_MODEL': 'fixture-model'}):
            for parts in (2, 4):
                with patch('app.document_stages.urlopen', side_effect=truncated):
                    self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'retry')
                current = self.queue.get(job['job_key'])
                self.assertEqual(current['payload']['vision_parts'][str(job['payload']['page'])], parts)
                with self.repo.connection() as db:
                    db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
                job = self.queue.claim(['document_vision'])
            def uncertain(request, timeout):
                payload = json.loads(request.data); requests.append(payload)
                self.assertLessEqual(len(payload['requests']), 2)
                result = {'message': {'content': json.dumps({'text': 'Unreadable regional text remains uncertain.', 'uncertain': True})}}
                return io.BytesIO(json.dumps({'results': [{'response': result} for _ in payload['requests']]}).encode())
            with patch('app.document_stages.urlopen', side_effect=uncertain):
                self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'succeeded')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE stage='vision'").fetchone()
        self.assertEqual(json.loads(row['payload'])['vision_regions'], 4)
        self.assertFalse(json.loads(row['validation'])['accepted'])
        self.assertTrue((self.root / 'source-archive' / document['archive_key']).exists())

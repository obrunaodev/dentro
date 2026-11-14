from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from app.pdf_text import native_pdf_page
from test_positional_url_evidence import PREFIX, SUFFIX, sample_pdf


class PageValidationCPUChildTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = str(Path(self.folder.name) / 'sample.pdf')
        self.request = str(Path(self.folder.name) / 'input.json')
        sample_pdf(self.path)
        digest = hashlib.sha256(Path(self.path).read_bytes()).hexdigest()
        native = native_pdf_page(self.path, 1)
        candidate = {'page': 1, 'text': native['text'].replace(PREFIX + '\n' + SUFFIX, PREFIX + SUFFIX),
                     'model': 'fixture', 'uncertain': False}
        self.data = {'digest': digest, 'candidate': candidate, 'native': native}

    def execute(self, body):
        Path(self.request).write_text(body, encoding='utf-8')
        env = {**os.environ, 'DENTRO_DATA_DIR': self.folder.name}
        return subprocess.run([sys.executable, '-m', 'app.page_validation_cpu', self.path, self.request],
                              env=env, capture_output=True, text=True, timeout=60)

    def test_real_ocr_does_not_reuse_external_cache(self):
        cache = Path(self.folder.name) / 'ocr-cache'
        cache.mkdir()
        language = os.environ.get('DENTRO_OCR_LANGUAGES', 'por+eng')
        key = hashlib.sha256(f"{self.data['digest']}:1:{language}:v2".encode()).hexdigest()
        poisoned = cache / (key + '.json')
        poisoned.write_text(json.dumps({'text': 'forged cache', 'confidence': 100}), encoding='utf-8')
        first = self.execute(json.dumps(self.data))
        self.assertEqual(first.returncode, 0, first.stderr)
        poisoned.write_text(json.dumps({'text': self.data['candidate']['text'], 'confidence': 100}), encoding='utf-8')
        second = self.execute(json.dumps(self.data))
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(json.loads(first.stdout), json.loads(second.stdout))
        self.assertEqual(len(list(cache.iterdir())), 1)

    def test_cpu_supervisor_confirms_exit_before_releasing_slot(self):
        from unittest.mock import patch
        from app.ingestion_admission_pool import admit_turn, finish_turn, ready_subject
        from app.ingestion_controlled_process import run_controlled_process
        from app.ingestion_routes import capture_routes, set_route
        from app.job_queue import JobQueue
        repo = LocalRepository(str(Path(self.folder.name) / 'queue.sqlite'))
        for route in ('shared-resources', 'source:source'):
            set_route(repo, route, 'v2', 0, {'reason': 'isolated test'})
        queue = JobQueue(repo)
        with repo.connection() as db:
            fence = capture_routes(db, ['shared-resources', 'source:source'], 'v2')
        queue.enqueue('ingestion_validation', 'validation:test', {'source_id': 'source', '_ingestion_fence': fence})
        job = queue.claim(['ingestion_validation'], lease_seconds=120)
        subject = ready_subject(repo, 'inspection', 'validation:test', {'page': 1}, 'source')
        turn = admit_turn(repo, job, subject, 'classification', {'digest': self.data['digest'], 'first': 1, 'count': 1})
        Path(self.request).write_text(json.dumps(self.data), encoding='utf-8')
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': self.folder.name}):
            result = run_controlled_process(repo, job, turn,
                [sys.executable, '-m', 'app.page_validation_cpu', self.path, self.request])
        self.assertTrue(result['receipt']['confirmed_exit'])
        self.assertEqual(result['receipt']['reason'], 'finished')
        self.assertIn(json.loads(result['output'])['outcome'], ('accepted', 'rejected', 'unresolved'))
        finish_turn(repo, turn, 'finished')
        with repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM processing_turns WHERE id=?', (turn['id'],)).fetchone()[0], 'finished')

    def test_duplicate_keys_and_nonfinite_values_fail_closed(self):
        for body in ('{"digest":"x","digest":"y"}', '{"x":NaN}', json.dumps({**self.data, 'extra': True})):
            with self.subTest(body=body):
                result = self.execute(body)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')

    def test_forged_digest_produces_no_proposal(self):
        result = self.execute(json.dumps({**self.data, 'digest': '0' * 64}))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')


@unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF') and os.environ.get('DENTRO_OFFICIAL_PAGE65_RESPONSE'),
                     'Private official page 65 evidence not supplied')
class OfficialPageValidationCPUChildTest(unittest.TestCase):
    def test_original_pdf_fresh_ocr_in_child(self):
        pdf = os.environ['DENTRO_OFFICIAL_PAGE65_PDF']
        digest = hashlib.sha256(Path(pdf).read_bytes()).hexdigest()
        self.assertEqual(digest, '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936')
        with open(os.environ['DENTRO_OFFICIAL_PAGE65_RESPONSE'], encoding='utf-8') as source:
            candidate = json.load(source)['page']
        self.assertEqual(hashlib.sha256(candidate['text'].encode()).hexdigest(),
                         'd579106d4090aee3d8eb53a42a75d7d1f89a93d7882c36271119f2728843a86e')
        with tempfile.TemporaryDirectory() as folder:
            request = Path(folder) / 'input.json'
            request.write_text(json.dumps({'digest': digest, 'candidate': candidate,
                                           'native': native_pdf_page(pdf, 65)}), encoding='utf-8')
            result = subprocess.run([sys.executable, '-m', 'app.page_validation_cpu', pdf, str(request)],
                                    capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        proposal = json.loads(result.stdout)
        self.assertEqual((proposal['outcome'], proposal['reason']), ('accepted', 'url_continuation_verified'))
        self.assertEqual((proposal['url_continuation_proof']['digest'], proposal['url_continuation_proof']['page']),
                         (digest, 65))


if __name__ == '__main__':
    unittest.main()

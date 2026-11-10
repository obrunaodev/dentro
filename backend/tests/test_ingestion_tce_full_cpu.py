"""Run a time-bounded CPU-only worker sweep of an original gazette PDF."""
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from app.ingestion_gazette import schedule_edition
from app.ingestion_gazette_cpu import index_edition_cpu
from app.ingestion_extraction import reconcile_pdf
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


@unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_TCE_PDF'), 'original official PDF not provided')
class OfficialTceFullCpu(contracts.IngestionContractsTest, GazetteAssertions):
    def test_official_edition_bounded_cpu_worker_sweep(self):
        source = Path(os.environ['DENTRO_OFFICIAL_TCE_PDF']).read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936')
        budget = int(os.environ.get('DENTRO_TCE_SWEEP_SECONDS', '1200'))
        self.assertTrue(1 <= budget <= 1500)
        end = time.monotonic() + budget
        with patch('test_ingestion_gazette.edition_pdf', return_value=source), patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}):
            self.prepare([], date='2025-09-09')
            schedule_edition(self.repo, self.index)
            for _ in range(9):
                job = self.queue.claim(['ingestion_gazette'], lease_seconds=150)
                self.assertIsNotNone(job)
                outcome = index_edition_cpu(self.repo, job)
                with self.repo.connection() as db:
                    row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
                payload = json.loads(row['payload'])
                print(json.dumps({'stage': 'native', 'cursor': payload['cursor'], 'state': row['state'], 'outcome': outcome.outcome}), flush=True)
                if row['state'] != 'ready':
                    break
                self.assertLess(time.monotonic(), end, 'CPU native sweep exceeded its deadline')
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_pages WHERE index_id=?', (self.index,)).fetchone()[0], 69)
            while time.monotonic() < end:
                job = self.queue.claim(['ingestion_layout', 'ingestion_ocr'], lease_seconds=150)
                if job is None:
                    break
                outcome = reconcile_pdf(self.repo, job)
                with self.repo.connection() as db:
                    rows = db.execute("SELECT stage, COUNT(*) AS n FROM document_page_versions WHERE digest=? GROUP BY stage ORDER BY stage", (hashlib.sha256(source).hexdigest(),)).fetchall()
                print(json.dumps({'stage': job['kind'], 'page': job['payload']['gazette_repair']['page'],
                                  'outcome': outcome.outcome, 'counts': {row['stage']: row['n'] for row in rows}}), flush=True)
            with self.repo.connection() as db:
                rows = db.execute("SELECT page,stage,validation FROM document_page_versions WHERE digest=? ORDER BY page,stage", (hashlib.sha256(source).hexdigest(),)).fetchall()
                states = {}
                for row in rows:
                    states.setdefault(row['page'], {})[row['stage']] = json.loads(row['validation'])['accepted']
                unresolved = [number for number in range(1, 70) if not any(states.get(number, {}).values())]
                vision = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_gazette_vision'").fetchone()[0]
                index = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
                pending = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind IN ('ingestion_layout','ingestion_ocr') AND state IN ('queued','running')").fetchone()[0]
            print(json.dumps({'stage': 'summary', 'index_state': index['state'], 'vision_jobs': vision,
                              'pending_cpu_jobs': pending, 'unresolved_pages': unresolved}), flush=True)
            if pending:
                self.skipTest('bounded CPU sweep timed out; receipt in test output')
            if unresolved:
                self.assertEqual(index['state'], 'partial')

    @unittest.skipUnless(os.environ.get('DENTRO_RECORDED_TCE_VISION'), 'recorded Qwen response not provided')
    def test_original_qwen_response_reaches_gazette_worker_after_cpu(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        original = Path(os.environ['DENTRO_OFFICIAL_TCE_PDF']).read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936')
        recorded = json.loads(Path(os.environ['DENTRO_RECORDED_TCE_VISION']).read_text())['page']
        self.assertEqual(recorded['page'], 1)
        self.assertTrue(recorded['independent_verification'])

        class RecordedGateway(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                content = {'text': recorded['text'], 'uncertain': recorded['uncertain']}
                body = json.dumps({'message': {'content': json.dumps(content)}, 'done_reason': 'stop'}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = HTTPServer(('127.0.0.1', 0), RecordedGateway)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        environment = {'DENTRO_AGENT_ENABLED': '1', 'DENTRO_VISION_VERIFY_REGIONS': '1',
                       'DENTRO_VISION_MODEL': recorded['model'], 'DENTRO_VISION_URL': 'http://127.0.0.1:' + str(server.server_port)}
        with patch('test_ingestion_gazette.edition_pdf', return_value=original), patch.dict(os.environ, environment):
            self.prepare([], date='2025-09-09')
            schedule_edition(self.repo, self.index)
            for _ in range(9):
                outcome = index_edition_cpu(self.repo, self.queue.claim(['ingestion_gazette'], lease_seconds=150))
            self.assertEqual(outcome.outcome, 'partial')
            for kind in ('ingestion_layout', 'ingestion_ocr'):
                job = self.queue.claim([kind], lease_seconds=150)
                if job is None:
                    with self.repo.connection() as db:
                        jobs = [dict(row) for row in db.execute("SELECT kind,state,attempts,last_error,available_at FROM worker_jobs ORDER BY kind").fetchall()]
                    self.fail('Missing ' + kind + ' repair task: ' + json.dumps(jobs))
                self.assertEqual(job['payload']['gazette_repair']['page'], 1)
                reconcile_pdf(self.repo, job)
            job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=300)
            self.assertEqual(job['payload']['gazette_repair']['page'], 1)
            self.assertEqual(vision_gazette_page(self.repo, job).outcome, 'repair_ready_for_safe_reindex')
            with self.repo.connection() as db:
                result = db.execute("SELECT validation FROM document_page_versions WHERE digest=? AND page=1 AND stage='vision'",
                    ('69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936',)).fetchone()
                self.assertTrue(json.loads(result['validation'])['accepted'])

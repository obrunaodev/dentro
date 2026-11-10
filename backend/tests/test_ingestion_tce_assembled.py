"""Opt-in replay of original PDF and previously worker-verified private page caches."""
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import shutil
import sqlite3
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_extraction import reconcile_pdf
from app.ingestion_gazette import schedule_edition
from app.ingestion_gazette_cpu import index_edition_cpu
from app.ingestion_gazette_repair import vision_gazette_page
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts

DIGEST = '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936'


@unittest.skipUnless(os.environ.get('DENTRO_TCE_CACHE_DB') and os.environ.get('DENTRO_OFFICIAL_TCE_PDF'),
                     'original PDF and private cache not provided')
class OfficialTceAssembled(contracts.IngestionContractsTest, GazetteAssertions):
    def test_fresh_fixture_reuses_prior_page_cache_and_runs_remaining_cpu(self):
        source = Path(os.environ['DENTRO_OFFICIAL_TCE_PDF']).read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), DIGEST)
        with patch('test_ingestion_gazette.edition_pdf', return_value=source), patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}):
            self.prepare([], date='2025-09-09')
            with sqlite3.connect('file:' + os.environ['DENTRO_TCE_CACHE_DB'] + '?mode=ro', uri=True) as previous:
                metadata = previous.execute('SELECT * FROM ingestion_pdf_metadata WHERE digest=?', (DIGEST,)).fetchall()
                pages = previous.execute('SELECT * FROM document_page_versions WHERE digest=?', (DIGEST,)).fetchall()
            self.assertEqual(len(metadata), 1)
            with self.repo.connection() as db:
                db.executemany('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)', metadata)
                db.executemany('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)', pages)
            schedule_edition(self.repo, self.index)
            for _ in range(9):
                job = self.queue.claim(['ingestion_gazette'], lease_seconds=150)
                self.assertIsNotNone(job)
                outcome = index_edition_cpu(self.repo, job)
                print(json.dumps({'stage': 'index', 'outcome': outcome.outcome}), flush=True)
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline:
                job = self.queue.claim(['ingestion_layout', 'ingestion_ocr'], lease_seconds=300)
                if job is None:
                    break
                outcome = reconcile_pdf(self.repo, job)
                print(json.dumps({'stage': job['kind'], 'page': job['payload']['gazette_repair']['page'],
                                  'outcome': outcome.outcome}), flush=True)
            records = os.environ.get('DENTRO_TCE_VISION_RECORDS')
            if records:
                self.replay_remaining_vision(records)
            with self.repo.connection() as db:
                rows = db.execute('SELECT page,stage,validation FROM document_page_versions WHERE digest=?', (DIGEST,)).fetchall()
                states = {}
                for row in rows:
                    states.setdefault(row['page'], {})[row['stage']] = json.loads(row['validation'])['accepted']
                unresolved = [page for page in range(1, 70) if not any(states.get(page, {}).values())]
                index = db.execute('SELECT state FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
                pending = db.execute("SELECT count(*) FROM worker_jobs WHERE kind IN ('ingestion_layout','ingestion_ocr') AND state IN ('queued','running')").fetchone()[0]
                vision = [json.loads(row['payload'])['gazette_repair']['page'] for row in db.execute("SELECT payload FROM worker_jobs WHERE kind='ingestion_gazette_vision' AND state='queued'")]
            print(json.dumps({'summary': 'fresh_fixture', 'index_state': index['state'], 'unresolved': unresolved,
                              'pending_cpu': pending, 'queued_vision': vision}), flush=True)
            snapshot = os.environ.get('DENTRO_TCE_FIXTURE_OUTPUT')
            if snapshot:
                destination = Path(snapshot)
                destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                with self.repo.connection() as db, sqlite3.connect(destination / 'progress.sqlite') as copy:
                    db.backup(copy)
                shutil.copytree(os.environ['DENTRO_SOURCE_ARCHIVE'], destination / 'archive')
            self.assertEqual(pending, 0)
            self.assertEqual(index['state'], 'partial')
            self.assertIn(65, unresolved)
            if records:
                self.assertEqual(unresolved, [65])
                page65 = {row['stage']: json.loads(row['validation']) for row in rows if row['page'] == 65}
                self.assertEqual(page65['vision']['reason'], 'numeric_evidence_missing')

    def replay_remaining_vision(self, records):
        class Gateway(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                page = json.loads((Path(records) / self.server.filename).read_text())['page']
                content = json.dumps({'text': page['text'], 'uncertain': page['uncertain']})
                body = json.dumps({'message': {'content': content}, 'done_reason': 'stop'}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = HTTPServer(('127.0.0.1', 0), Gateway)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        environment = {'DENTRO_AGENT_ENABLED': '1', 'DENTRO_VISION_VERIFY_REGIONS': '1',
                       'DENTRO_VISION_MODEL': 'qwen3.8:27b-q4_K_M',
                       'DENTRO_VISION_URL': 'http://127.0.0.1:' + str(server.server_port)}
        with patch.dict(os.environ, environment):
            for _ in range(10):
                job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=300)
                if job is None:
                    break
                page = job['payload']['gazette_repair']['page']
                server.filename = {62: 'page-062-final.json', 65: 'page-065-1110-regions4.json'}[page]
                outcome = vision_gazette_page(self.repo, job)
                print(json.dumps({'stage': 'vision', 'page': page, 'outcome': outcome.outcome}), flush=True)

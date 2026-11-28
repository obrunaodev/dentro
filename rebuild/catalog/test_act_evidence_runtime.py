"""Prove the official evidence read with real PostgreSQL and retained CPU page checkpoints."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
from queue import Queue
import subprocess
import sys
import time
import unittest
from uuid import uuid4

from rebuild.evidence.cli import eligible
from rebuild.evidence.source import resolve_metadata
from rebuild.evidence.store import promote
from rebuild.events.authorization import assess as assess_authorization
from rebuild.events.runner import retained
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import _policy, enroll, StaleWork
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import digest
from rebuild.listings.routes import current, recover, revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply, load_migrations
from rebuild.native.adapter import extract_page
from rebuild.publishers.publisher import extract_page as publisher_text, qualify
from rebuild.repair.test_native_copy import direct_native_run
from rebuild.repair.test_scan_runtime import native_run
from rebuild.catalog.act_assembly import MAX_WORDS
from rebuild.catalog.act_evidence import read_native_window


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'tests/fixtures/collectors'
C44 = ROOT / 'docs/verification/dentro-rebuild/evidence/c44-authorization/capture'


def boxed_words(words, box):
    x0, y0, x1, y1 = box
    return [word for word in words if x0 <= word['bbox'][0] < word['bbox'][2] <= x1
            and y0 <= word['bbox'][1] < word['bbox'][3] <= y1]


class ActEvidenceRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection, cls.client = connect(), storage()
        apply(cls.connection, 'iaia', load_migrations(ROOT / 'rebuild/migrations/iaia'))
        cls.raw = (FIXTURES / 'dou_20260601_s3_p162.pdf').read_bytes()
        cls.source, cls.run_id, cls.candidate = direct_native_run(cls.connection, cls.client, cls.raw, publisher_text(cls.raw))
        cls.origin = cls.find_origin(cls.source)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    @classmethod
    def find_origin(cls, source):
        return cls.connection.execute('''SELECT origin_id FROM public.dentro_iaia_public_document_origin
            WHERE source_key=%s''', (source,)).fetchone()[0]

    def synthetic(self, name, extractor=None):
        raw = (FIXTURES / name).read_bytes() + b'\n% e1-synthetic-' + uuid4().hex.encode() + b'\n'
        source, run_id, _ = native_run(self.connection, self.client, raw, extractor)
        return source, run_id, self.find_origin(source), raw

    def test_a_actual_official_direct_origin_and_original_pdf_word_coordinates_in_cli(self):
        proc = subprocess.run([sys.executable, '-m', 'rebuild.catalog.act_evidence', 'read', '--run', self.run_id,
                               '--origin', self.origin, '--limit', '1'], capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report['source']['document_digest'], digest(self.raw))
        self.assertEqual(report['source']['origin_id'], self.origin)
        provenance = report['provenance']
        current_receipt = provenance['current_receipt']
        version = resolve_metadata(self.connection, self.source, provenance['listing_key'],
                                   provenance['publication_id'], provenance['material_digest'])
        self.assertEqual(current_receipt['scan_id'], version.scan_id)
        self.assertEqual(current_receipt['source_url'], version.attachments[0].source_url)
        self.assertEqual(provenance['first_receipt'], current_receipt)
        page, = report['pages']
        self.assertEqual((page['state'], page['candidate_id'], page['reading_order']),
                         ('native_evidence', self.candidate, 'tool_order_only'))
        self.assertEqual(page['words'], extract_page(self.raw, 1)['words'])
        self.assertEqual((report['act_membership'], report['fact_approval']), ('pending_review', False))

    def test_b_retained_two_authorizations_and_annexes_are_spatially_distinct_but_pending(self):
        policy = json.loads((ROOT / 'rebuild/events/receita_authorization_policy.json').read_bytes())
        captures, failures, attempt = retained(C44, policy)
        official = assess_authorization(policy, captures, failures, attempt)
        self.assertEqual(official['state'], 'qualified')
        raw = captures['diary']['raw']
        # The C4.4 capture has its own real route proof. This separate C-to-D1
        # handoff is a synthetic listing wrapper for the unmodified official PDF.
        source, run_id, _ = native_run(self.connection, self.client, raw)
        snapshot = read_native_window(self.connection, run_id, self.find_origin(source))
        page, = snapshot['pages']
        words = page['words']
        scopes = ((60, 279, 411, 724), (60, 724, 411, 879), (60, 879, 411, 1125),
                  (425, 68, 780, 264), (425, 264, 780, 419))
        # These test-only boxes were checked against the rendered Diário page.
        reviewed = [boxed_words(words, box) for box in scopes]
        text = [{word['text'] for word in part} for part in reviewed]
        self.assertIn('5.505,', text[0])
        self.assertIn('5.508,', text[2])
        self.assertEqual(tuple(word['text'] for word in reviewed[3][:3]), ('II', '-', 'observar'))
        self.assertTrue({'ANEXO', '116', '30', '146'} <= text[1])
        self.assertTrue({'ANEXO', '100', '50', '20', '170'} <= text[4])
        orders = [word['order'] for part in reviewed for word in part]
        self.assertEqual(len(orders), len(set(orders)))
        self.assertLess(reviewed[3][0]['order'], reviewed[2][0]['order'])
        self.assertEqual(snapshot['act_membership'], 'pending_review')
        self.assertNotIn('acts', snapshot)

    def test_c_pending_and_unresolved_pages_do_not_emit_word_evidence(self):
        _, run_id, origin, _ = self.synthetic('mg_two_pages.pdf')
        report = read_native_window(self.connection, run_id, origin)
        first, second = report['pages']
        self.assertEqual(first['state'], 'native_evidence')
        self.assertEqual(second, {'page': 2, 'state': 'pending', 'reason': 'native_page_awaiting_work'})
        report = read_native_window(self.connection, run_id, origin, limit=1)
        self.assertEqual(report['next_page'], 2)
        _, run_id, origin, _ = self.synthetic('scanned_official_act.pdf')
        report = read_native_window(self.connection, run_id, origin)
        self.assertEqual(report['pages'], [{'page': 1, 'state': 'pending', 'reason': 'native_page_unresolved'}])

    def test_d_foreign_same_body_origin_and_revoked_route_do_not_emit_evidence(self):
        source, run_id, origin, raw = self.synthetic('mg_two_pages.pdf')
        foreign, _, _ = native_run(self.connection, self.client, raw)
        with self.assertRaisesRegex(ValueError, 'origin does not belong'):
            read_native_window(self.connection, run_id, self.find_origin(foreign))
        revoke(self.connection, source, 'files', 1, 'Synthetic E1 source withdrawal')
        with self.assertRaises(StaleWork):
            read_native_window(self.connection, run_id, origin)

    def test_e_accepted_candidate_above_window_word_budget_is_held(self):
        def oversized_extraction(raw, page):
            # Inject a large result only at the synthetic extractor I/O boundary.
            candidate = extract_page(raw, page)
            word = candidate['words'][0]
            candidate['words'] = [{**word, 'order': index} for index in range(MAX_WORDS + 1)]
            return candidate
        _, run_id, origin, _ = self.synthetic('mg_two_pages.pdf', oversized_extraction)
        report = read_native_window(self.connection, run_id, origin, limit=1)
        self.assertEqual(report['pages'], [{'page': 1, 'state': 'pending', 'reason': 'native_window_budget'}])

    def test_f_authorized_rotation_keeps_first_origin_and_fences_old_scan(self):
        source, _, _ = direct_native_run(self.connection, self.client, self.raw, publisher_text(self.raw))
        origin = self.find_origin(source)
        generation, _, inputs = current(self.connection, source, 'exact-page')
        old_run = self.connection.execute('SELECT run_id FROM public.dentro_iaia_native_run WHERE source_key=%s', (source,)).fetchone()[0]
        first = read_native_window(self.connection, old_run, origin)['provenance']['first_receipt']
        revised = copy.deepcopy(inputs)
        policy = revised['direct']['policy']
        policy['relationship']['act_scope'] += ' Independent replay of the same exact publisher page.'
        revised['direct']['qualification_id'] = qualify(self.connection, policy, self.raw, publisher_text(self.raw))['qualification_id']
        revised['revision'] += 1
        day = policy['reader']['publication_date']
        self.assertEqual(recover(self.connection, source, 'exact-page', generation, revised, day), 2)
        def transport(url, allowed, deadline, *, max_bytes):
            return {'requested_url': url, 'url': url, 'hops': [{'url': url, 'status': 200}],
                    'content_type': 'application/pdf', 'sha256': digest(self.raw), 'raw': self.raw,
                    'retrieved_at': '2026-11-17T22:00:00+00:00'}
        run(self.connection, source, 'exact-page', revised, route_generation=2, fetcher=transport)
        version = eligible(self.connection, source, 'exact-page', 1)[0]
        self.assertEqual(promote(self.connection, self.client, source, 'exact-page', *version)['new_origins'], 0)
        fresh = enroll(self.connection, self.client, source, 'exact-page', *version, digest(self.raw))['run_id']
        self.assertTrue(work_one(self.connection, self.client, fresh)['cache_hit'])
        with self.assertRaises(StaleWork):
            read_native_window(self.connection, old_run, origin)
        after = read_native_window(self.connection, fresh, origin)['provenance']
        self.assertEqual(after['first_receipt'], first)
        self.assertEqual(after['current_receipt']['generation'], 2)
        self.assertNotEqual(after['current_receipt']['scan_id'], first['scan_id'])

    def test_z_native_policy_change_withholds_previous_checkpoint(self):
        pid = Queue(maxsize=1)

        def read_after_wait():
            with connect() as reader:
                pid.put(reader.info.backend_pid)
                return read_native_window(reader, self.run_id, self.origin)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.connection.transaction():
                revision = _policy(self.connection)
                self.connection.execute('INSERT INTO public.dentro_iaia_native_policy(revision,rule_version,reason) VALUES (%s,1,%s)',
                                        (revision+1, 'Synthetic E1 concurrent policy withdrawal'))
                pending = pool.submit(read_after_wait)
                reader_pid = pid.get(timeout=5)
                deadline = time.monotonic()+5
                while not self.connection.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid=%s AND locktype='advisory' AND NOT granted)",
                                                  (reader_pid,)).fetchone()[0]:
                    self.assertLess(time.monotonic(), deadline, 'Reader did not reach the held policy lock')
                    time.sleep(.02)
            with self.assertRaises(StaleWork):
                pending.result(timeout=5)


if __name__ == '__main__':
    unittest.main()

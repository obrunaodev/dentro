"""Read the preserved official EMATER C/D case in an explicitly isolated PostgreSQL candidate."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest import TestCase, skipUnless
from uuid import uuid4


_CAPTURE = os.environ.get('DENTRO_ALLOCATION_OFFICIAL_CAPTURE')


@skipUnless(_CAPTURE, 'isolated official C/D case and retained HTTPS capture required')
class ReviewedAllocationRuntimeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        from rebuild.institutions.sync import connect

        fixture = Path(__file__).resolve().parents[2] / 'docs/verification/dentro-rebuild/evidence/c-emater-official-opening-20260729.json'
        cls.receipt = json.loads(fixture.read_bytes())
        cls.connection = connect()
        agency = cls.receipt['agency_attachment']
        cls.page = agency['d3_qualification']['page']
        cls.qualification = agency['d3_qualification']['decision_id']
        cls.run_id = agency['d3_qualification']['run_id']
        cls.origin, = cls.connection.execute('''SELECT origin_id FROM public.dentro_iaia_public_document_origin
            WHERE source_key=%s AND listing_key=%s AND publication_id=%s AND item_digest=%s''',
            (agency['d1_promotion']['source'], agency['d1_promotion']['listing'],
             agency['d1_promotion']['publication_id'], agency['d1_promotion']['item_digest'])).fetchone()
        refs = cls.receipt['workplace_evidence']['layout']['cell_refs']
        cls.locators = {('title' if role == 'role' else role): {key: cell[key] for key in ('table', 'cell')}
                        for role, cell in refs.items()}
        cls.layout, cls.proof = cls.connection.execute('''SELECT l.candidate,q.proof FROM public.dentro_iaia_layout_qualification q
            JOIN public.dentro_iaia_layout_candidate l ON l.candidate_id=q.layout_candidate_id
            WHERE q.decision_id=%s''', (cls.qualification,)).fetchone()

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def _record(self, *, run_id=None, origin=None, qualification=None, changes=None):
        from rebuild.catalog.reviewed_allocation_store import record

        return record(self.connection, run_id or self.run_id, origin or self.origin, self.page,
                      qualification or self.qualification, {**self.locators, **(changes or {})})

    def _case_cell(self, text, predicate):
        cells = self.layout['structures']['tables'][0]['data']['table_cells']
        found, = [row for row in self.proof['cells'] if row['table'] == 0 and cells[row['cell']]['text'] == text and predicate(row)]
        return {'table': found['table'], 'cell': found['cell']}

    def test_a_official_candidate_is_derived_stored_read_and_replayed(self):
        from rebuild.catalog.reviewed_allocation_store import read

        result = self._record()
        repeated = self._record()
        expected = read(self.connection, result['candidate_id'])
        self.assertEqual(repeated, {**expected, 'new_candidate': 0})
        self.assertEqual(result['evidence'], expected['evidence'])
        self.assertEqual((expected['evidence']['title'], expected['evidence']['workplace']),
                         ('Analista de Sistemas I', 'Belo Horizonte'))
        self.assertEqual(expected['evidence']['document_sha256'], self.receipt['workplace_evidence']['native']['document_sha256'])
        self.assertEqual(expected['evidence']['same_row'], self.receipt['workplace_evidence']['layout']['stored_association'])
        self.assertFalse(expected['evidence']['fact_approval'])
        self.assertFalse(expected['fact_approval'])
        print(json.dumps({'official_candidate_id': result['candidate_id'], 'first_invocation_new': result['new_candidate'],
                          'replay_new': repeated['new_candidate'], 'origin': self.origin}, ensure_ascii=False))

    def test_foreign_fundep_copy_has_no_issuer_allocation_authority(self):
        from rebuild.extraction.queue import StaleWork

        fundep = self.receipt['organizer_copy']['transport_chain'][-1]['sha256']
        other, = self.connection.execute('''SELECT q.decision_id FROM public.dentro_iaia_layout_qualification q
            JOIN public.dentro_iaia_layout_candidate l ON l.candidate_id=q.layout_candidate_id
            WHERE l.content_digest=%s AND l.page=%s ORDER BY q.native_policy_revision DESC LIMIT 1''',
            (fundep, self.page)).fetchone()
        with self.assertRaisesRegex(StaleWork, 'current qualified native and layout page'):
            self._record(qualification=other)

    def test_issuer_neighbors_wrong_named_header_and_merged_cell_fail(self):
        row = self.receipt['workplace_evidence']['layout']['stored_association']['row']
        controls = (
            ('workplace', self._case_cell('Almenara', lambda cell: cell['row'] != row), 'physical body row'),
            ('workplace', self._case_cell('Belo Horizonte', lambda cell: cell['row'] == row + 1), 'physical body row'),
            ('workplace_header', self._case_cell('Remuneração', lambda cell: cell['row'] == row - 1), 'Local da Vaga'),
        )
        merged = next(cell for cell in self.proof['cells'] if cell['merged'] and cell['state'] == 'native_supported')
        for field, locator, reason in (*controls, ('title', {key: merged[key] for key in ('table', 'cell')}, 'unmerged cells')):
            with self.subTest(field=field, locator=locator), self.assertRaisesRegex(ValueError, reason):
                self._record(changes={field: locator})

    def _alias(self):
        from rebuild.blind.handoff_capture import retained_fetcher
        from rebuild.evidence.store import promote
        from rebuild.extraction.cli import storage
        from rebuild.extraction.queue import enroll
        from rebuild.extraction.worker import work_one
        from rebuild.listings.routes import register
        from rebuild.listings.runner import run

        capture = Path(_CAPTURE)
        source, listing = 'allocation-stale-' + uuid4().hex, 'official-case-replay'
        inputs = json.loads((capture / 'inputs.json').read_bytes())
        authority = json.loads((capture / 'authority.json').read_bytes())
        register(self.connection, source, listing, authority, inputs)
        run(self.connection, source, listing, inputs, route_generation=1, max_pages=24,
            fetcher=retained_fetcher(capture / 'capture'))
        agency = self.receipt['agency_attachment']['d1_promotion']
        publication, item = agency['publication_id'], agency['item_digest']
        store = storage()
        promote(self.connection, store, source, listing, publication, item)
        origin, = self.connection.execute('''SELECT origin_id FROM public.dentro_iaia_public_document_origin
            WHERE source_key=%s AND listing_key=%s''', (source, listing)).fetchone()
        document = self.receipt['workplace_evidence']['native']['document_sha256']
        job = enroll(self.connection, store, source, listing, publication, item, document)
        native = work_one(self.connection, store, job['run_id'], page=self.page)
        self.assertTrue(native['cache_hit'])
        return source, listing, job['run_id'], origin

    def test_withdrawn_alias_rejects_new_candidates_and_saved_reads(self):
        from rebuild.extraction.queue import StaleWork
        from rebuild.listings.routes import revoke
        from rebuild.catalog.reviewed_allocation_store import read

        source, listing, run_id, origin = self._alias()
        candidate = self._record(run_id=run_id, origin=origin)
        self.assertEqual(read(self.connection, candidate['candidate_id'])['evidence']['workplace'], 'Belo Horizonte')
        revoke(self.connection, source, listing, 1, 'Isolated allocation staleness control')
        with self.assertRaises(StaleWork):
            read(self.connection, candidate['candidate_id'])
        with self.assertRaises(StaleWork):
            self._record(run_id=run_id, origin=origin)

    def test_withdrawal_between_payload_read_and_write_fence_prevents_commit(self):
        import psycopg

        from rebuild.extraction.queue import StaleWork
        from rebuild.listings.routes import revoke
        from rebuild.catalog.reviewed_allocation_store import record

        source, listing, run_id, origin = self._alias()
        entered, resume = Event(), Event()

        class PausedConnection(psycopg.Connection):
            def execute(self, query, *args, **options):
                cursor = super().execute(query, *args, **options)
                if 'SELECT n.candidate,l.candidate,q.proof' in str(query):
                    entered.set()
                    if not resume.wait(10):
                        raise TimeoutError('Timed out waiting for the isolated route withdrawal')
                return cursor

        def write():
            with PausedConnection.connect(os.environ['DATABASE_DSN'],
                                          password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip(),
                                          autocommit=True, connect_timeout=2,
                                          options='-c lock_timeout=3000 -c statement_timeout=15000') as connection:
                return record(connection, run_id, origin, self.page, self.qualification, self.locators)

        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(write)
            try:
                self.assertTrue(entered.wait(10), 'writer did not reach retained layout/native evidence')
                revoke(self.connection, source, listing, 1, 'Isolated withdrawal during allocation derivation')
            finally:
                resume.set()
            with self.assertRaises(StaleWork):
                result.result(timeout=10)
        count, = self.connection.execute('SELECT count(*) FROM public.dentro_iaia_reviewed_allocation WHERE run_id=%s',
                                         (run_id,)).fetchone()
        self.assertEqual(count, 0)

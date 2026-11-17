"""Connected regression replay and sealed-input boundary checks."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from rebuild.blind.handoff_capture import retained_fetcher
from rebuild.blind.handoff_week import retained_notices, run
from rebuild.blind.test_handoff import NOTICE, POLICY, ROOT, WINDOW, receipt
from rebuild.institutions.source import canonical, digest

REPO = Path(__file__).resolve().parents[2]
ACQUISITION = REPO / 'docs/verification/dentro-rebuild/evidence/c-blind-week/acquisition'
CAPTURE = Path(__file__).parent / 'fixtures/emater-handoff'


def acquisition_fixture(directory, count=1, body=False):
    raw = b'retained official source fixture'
    source_digest = digest(raw)
    (directory / 'source.gz').write_bytes(gzip.compress(raw))
    pages, candidates = [], []
    for index in range(count):
        text = f'Edital nº {index + 1}/2026 do Concurso Público: {ROOT}'
        pages.append({'page': index + 1, 'text': text})
        row = {'official_url': NOTICE['url'], 'evidence_sha256': source_digest,
               'inspection_level': 'body', 'excerpt': text, 'lane': 'state', 'source_id': 'diario'}
        if not body:
            row.update(extracted_page_file='pages.json', page=index + 1)
        candidates.append(row)
    (directory / 'pages.json').write_bytes(canonical(pages))
    (directory / 'candidates.jsonl').write_bytes(b''.join(canonical(row) + b'\n' for row in candidates))
    (directory / 'requests.jsonl').write_bytes(canonical({'status': 200, 'sha256': source_digest, 'stored_path': 'source.gz'}) + b'\n')
    files = [{'path': path.name, 'sha256': digest(path.read_bytes()), 'bytes': path.stat().st_size}
             for path in directory.iterdir()]
    (directory / 'freeze.json').write_bytes(canonical({'files': files}))


class WeekHandoffTests(unittest.TestCase):
    def test_official_emater_replay_preserves_input_and_candidate_schema(self):
        policy = json.loads((Path(__file__).parent / 'handoff_sources.json').read_bytes())
        original = (ACQUISITION / 'candidates.jsonl').read_bytes()
        freeze_digest = digest((ACQUISITION / 'freeze.json').read_bytes())
        with tempfile.TemporaryDirectory() as scratch:
            first, second = Path(scratch) / 'first', Path(scratch) / 'second'
            result = run(ACQUISITION, policy, first, WINDOW, fetcher=retained_fetcher(CAPTURE))
            self.assertEqual(result['additional_candidates'], 3)
            self.assertEqual(result['status'], 'bounded')
            self.assertTrue((first / 'candidates.jsonl').read_bytes().startswith(original))
            additional = [json.loads(line) for line in (first / 'candidates.jsonl').read_bytes()[len(original):].splitlines()]
            required = {'lane', 'source_id', 'inspection_level', 'evidence_sha256', 'official_url', 'publication_date'}
            self.assertTrue(all(required <= row.keys() for row in additional))
            self.assertEqual([row['inspection_level'] for row in additional].count('body'), 1)
            self.assertEqual([row['attachment_sha256'] for row in additional].count(None), 2)
            self.assertTrue(all(row['publication_date'] == '2026-11-10' for row in additional))
            self.assertTrue(all(row['notice_locator']['page'] == 39 for row in additional))
            self.assertEqual(len(list((first / 'blobs').iterdir())), 3)
            run(ACQUISITION, policy, second, WINDOW, fetcher=retained_fetcher(CAPTURE))
            self.assertEqual((first / 'candidates.jsonl').read_bytes(), (second / 'candidates.jsonl').read_bytes())
            with self.assertRaises(ValueError):
                run(ACQUISITION, policy, first, WINDOW, fetcher=retained_fetcher(CAPTURE))
        self.assertEqual(digest((ACQUISITION / 'freeze.json').read_bytes()), freeze_digest)
        self.assertEqual((ACQUISITION / 'candidates.jsonl').read_bytes(), original)

    def test_tampered_original_file_is_rejected_before_output_creation(self):
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / 'source'
            source.mkdir()
            acquisition_fixture(source)
            with (source / 'candidates.jsonl').open('ab') as stream:
                stream.write(b'{}\n')
            output = Path(scratch) / 'output'
            with self.assertRaisesRegex(ValueError, 'Sealed evidence file changed'):
                run(source, POLICY, output, WINDOW)
            self.assertFalse(output.exists())

    def test_retained_body_excerpt_is_supported(self):
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch)
            acquisition_fixture(source, body=True)
            notices = retained_notices(source, POLICY)
            self.assertEqual(len(notices), 1)
            self.assertEqual(notices[0]['locator']['field'], 'excerpt')

    def test_intermediary_with_multiple_files_has_independent_hashes(self):
        pages = {ROOT: '<a href="event">Concurso Público 1/2026</a>',
                 ROOT + 'event': '<li>10/11/2026 <a href="view">Clique aqui</a></li>',
                 ROOT + 'view': '<a href="a.pdf">A</a><a href="b.pdf">B</a>',
                 ROOT + 'a.pdf': b'%PDF-1.4 first', ROOT + 'b.pdf': b'%PDF-1.4 second'}
        def fetcher(url, allowed, deadline, *, max_bytes):
            raw = pages[url]
            return receipt(url, raw, 'application/pdf' if isinstance(raw, bytes) else 'text/html')
        with tempfile.TemporaryDirectory() as scratch:
            source, output = Path(scratch) / 'source', Path(scratch) / 'output'
            source.mkdir()
            acquisition_fixture(source)
            result = run(source, POLICY, output, WINDOW, fetcher=fetcher)
            self.assertEqual(result['additional_candidates'], 1)
            candidate = json.loads((output / 'candidates.jsonl').read_bytes().splitlines()[-1])
            self.assertEqual(len(candidate['attachments']), 2)
            self.assertEqual(candidate['inspection_level'], 'metadata')
            self.assertIsNone(candidate['attachment_sha256'])
            self.assertEqual(candidate['evidence_sha256'], candidate['listing_sha256'])
            self.assertEqual(len(list((output / 'blobs').iterdir())), 5)

    def test_run_budget_defers_notices_and_never_exceeds_request_limit(self):
        calls = []
        def fetcher(url, allowed, deadline, *, max_bytes):
            calls.append(url)
            if url == ROOT:
                return receipt(url, ''.join(f'<a href="event-{index}">Concurso Público {index}/2026</a>' for index in range(1, 14)))
            if 'event-' in url:
                number = url.rsplit('-', 1)[1]
                return receipt(url, f'<li>10/11/2026 <a href="{number}.pdf">Abrir</a></li>')
            return receipt(url, b'%PDF-1.4 small', 'application/pdf')
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / 'source'
            source.mkdir()
            acquisition_fixture(source, count=13)
            result = run(source, POLICY, Path(scratch) / 'output', WINDOW, fetcher=fetcher)
            self.assertGreater(result['deferred_notices'], 0)
            self.assertLessEqual(len(calls), 24)
            self.assertEqual(result['status'], 'bounded')

    def test_later_success_upgrades_discovery_and_preserves_both_notice_origins(self):
        attempted = 0
        def fetcher(url, allowed, deadline, *, max_bytes):
            nonlocal attempted
            if url == ROOT:
                return receipt(url, '<a href="event1">Concurso Público 1/2026</a><a href="event2">Concurso Público 2/2026</a>')
            if 'event' in url:
                return receipt(url, '<li>10/11/2026 <a href="shared.pdf">Abrir</a></li>')
            attempted += 1
            if attempted == 1:
                raise OSError('Temporary official-source outage')
            return receipt(url, b'%PDF-1.4 recovered', 'application/pdf')
        with tempfile.TemporaryDirectory() as scratch:
            source, output = Path(scratch) / 'source', Path(scratch) / 'output'
            source.mkdir()
            acquisition_fixture(source, count=2)
            result = run(source, POLICY, output, WINDOW, fetcher=fetcher)
            self.assertEqual(result['additional_candidates'], 1)
            candidate = json.loads((output / 'candidates.jsonl').read_bytes().splitlines()[-1])
            self.assertEqual(candidate['download_status'], 'acquired')
            self.assertEqual(len(candidate['origins']), 2)


if __name__ == '__main__':
    unittest.main()

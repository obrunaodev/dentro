"""Verify date-range provenance before following scoped publication links."""
from datetime import date
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rebuild.blind.handoff_pdf_limits import HTML_BYTES, RANGE_PDF_BYTES
from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.test_handoff import EVENT, POLICY, ROOT, receipt
from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.institutions.source import canonical, digest
from rebuild.listings.daily_notice_handoff import advance, advance_federal_directories
from rebuild.listings.range_handoff import run


DAY = '2026-11-10'
WINDOW = ['2026-11-09', '2026-11-15']
SOURCE = 'https://diario.gov.br/edicao/100'
PDF = b'%PDF-1.4 gazette %%EOF'
ATTACHMENT = b'%PDF-1.4 attachment %%EOF'


class SourceReply(BytesIO):
    status, length = 200, None

    def __init__(self, raw, medium, *, declared=None):
        super().__init__(raw)
        self.headers = {'Content-Type': medium, 'Content-Length': str(len(raw) if declared is None else declared)}

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


class RangeHandoffTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name) / 'range'
        self.bodies = self.work / 'bodies'
        self.bodies.mkdir(parents=True)
        self.output = self.work.parent / 'handoff'
        self.calls = []

    def seed(self, text, *, page=2):
        archive, extracted = digest(PDF), digest(text.encode())
        (self.bodies / archive).write_bytes(PDF)
        (self.bodies / extracted).write_text(text, encoding='utf-8')
        lead = {'date': DAY, 'url': SOURCE, 'kind': 'page_lead', 'page': page,
                'edition_id': '42', 'pdf_sha256': archive, 'page_text_sha256': extracted}
        part = {'id': '42', 'date': DAY, 'pdf_url': SOURCE, 'pdf_encoding': 'pdf',
                'pdf_sha256': archive, 'pdf_size': len(PDF), 'pdf_page_offset': 0}
        payload = {
            'root': {'id': 'test-gazette', 'scope': 'test-lane'}, 'day': DAY, 'window': WINDOW,
            'publications': [lead], 'editions': [part],
            'attachments': [{**lead, 'source_sha256': archive, 'pages': text.count('\f') + 1}],
            'requests': [{'url': SOURCE, 'status': 200, 'method': 'GET', 'sha256': archive}],
        }
        entry = {'result': payload, 'run_id': 'a' * 64, 'input_digest': 'b' * 64,
                 'receipt_digest': digest(canonical(payload))}
        (self.work / 'checkpoints.jsonl').write_bytes(canonical(entry) + b'\n')
        return extracted

    def test_daily_portal_receipts_fit_inside_weekly_export(self):
        self.seed('Unrelated text.')
        path = self.work / 'checkpoints.jsonl'
        weekly = path.read_bytes()
        portal = json.loads(weekly)
        payload = portal['result']
        payload.update(root={'id': 'legislature', 'scope': 'test-lane'}, adapter='portal',
                       window=[DAY, DAY], publications=[], editions=[], attachments=[], requests=[])
        portal['receipt_digest'] = digest(canonical(payload))
        path.write_bytes(canonical(portal) + b'\n' + weekly)
        self.assertEqual(run(self.work, POLICY, self.output, fetcher=self.read)['window'], WINDOW)

        for day, run_id, reason in (
            ('2026-11-16', portal['run_id'], 'outside the publication window'),
            (DAY, 'c' * 64, 'mix runs'),
        ):
            payload.update(day=day, window=[day, day])
            portal.update(run_id=run_id, receipt_digest=digest(canonical(payload)))
            path.write_bytes(weekly + canonical(portal) + b'\n')
            with self.assertRaisesRegex(ValueError, reason):
                run(self.work, POLICY, self.work.parent / 'rejected', fetcher=self.read)

    def read(self, url, allowed, deadline, *, max_bytes):
        self.calls.append(url)
        assert allowed == [url]
        pages = {
            ROOT: '<a href="edicao">Concurso Público 007/2026</a>',
            EVENT: '<li>08/11/2026 <a href="old.pdf">Anterior</a></li>'
                   '<li>12/11/2026 <a href="scheduled.pdf">Cronograma</a></li>',
            ROOT + 'scheduled.pdf': ATTACHMENT,
        }
        body = pages[url]
        return receipt(url, body, 'application/pdf' if isinstance(body, bytes) else 'text/html')

    def test_follows_verified_pdf_notice_and_exact_window(self):
        retained = 'Outra seção.\fEdital nº 7/2026 do Concurso Público em ' + ROOT + ' texto seguinte.'
        extracted = self.seed(retained)
        summary = run(self.work, POLICY, self.output, fetcher=self.read)
        self.assertEqual(summary['window'], WINDOW)
        self.assertEqual(summary['status'], 'complete_supported_graph')
        self.assertEqual(summary['additional_candidates'], 1)
        self.assertEqual(self.calls, [ROOT, EVENT, ROOT + 'scheduled.pdf'])
        report = json.loads((self.output / 'handoff.json').read_bytes())['reports'][0]
        notice = report['notice']
        self.assertEqual(notice['sha256'], digest(PDF))
        self.assertEqual(notice['locator']['page_text_sha256'], extracted)
        page = retained.split('\f')[1]
        self.assertEqual(page[notice['locator']['text_start']:notice['locator']['text_end']], notice['text'])
        self.assertEqual((self.output / 'blobs' / digest(ATTACHMENT)).read_bytes(), ATTACHMENT)

    def test_changed_page_bytes_never_reach_handoff(self):
        extracted = self.seed('Outra seção.\fEdital nº 7/2026 do Concurso Público em ' + ROOT)
        (self.bodies / extracted).write_text('forged page text')
        summary = run(self.work, POLICY, self.output, fetcher=self.read)
        self.assertEqual(summary['status'], 'incomplete')
        self.assertEqual(self.calls, [])
        report = json.loads((self.output / 'handoff.json').read_bytes())
        self.assertEqual(report['input_gaps'][0]['reason'], 'Retained evidence bytes differ from their digest')

    def test_dated_direct_pdfs_stream_under_individual_and_graph_limits(self):
        self.seed('Outra seção.\fEdital nº 7/2026 do Concurso Público em ' + ROOT)
        first, second = (ATTACHMENT[:-5] + b'x' * size + b'%%EOF' for size in (4 * 1024**2, 18 * 1024**2))
        root = ('<a href="edicao">Concurso Público 007/2026</a>').encode()
        event = ''.join(f'<li>12/11/2026 <a href="{name}">{name}</a></li>' for name in
                        ('first.pdf', 'second.pdf', 'exceeds.pdf')).encode()
        sources = {ROOT: (root, 'text/html'), EVENT: (event, 'text/html'),
                   ROOT + 'first.pdf': (first, 'application/pdf'), ROOT + 'second.pdf': (second, 'application/pdf'),
                   ROOT + 'exceeds.pdf': (ATTACHMENT, 'application/pdf', MAX_REVIEWED_PDF_BYTES + 1)}
        calls = []

        class Connection:
            def __init__(self, host, **_options):
                self.host = host

            def request(self, method, path, **_options):
                self.url = 'https://' + self.host + path

            def getresponse(self):
                raw, medium, *extra = sources[self.url]
                return SourceReply(raw, medium, declared=extra[0] if extra else None)

            def close(self):
                pass

        transport = scoped_fetcher(POLICY, connection_factory=Connection)

        def observe(url, allowed, deadline, **options):
            calls.append((url, options['stream_pdf'], options['max_bytes'], options['redirects']))
            return transport(url, allowed, deadline, **options)

        result = run(self.work, POLICY, self.output, fetcher=observe, stream_pdfs=True)
        graph = json.loads((self.output / 'handoff.json').read_bytes())['reports'][0]
        self.assertEqual(result['status'], 'bounded')
        self.assertEqual(graph['acquired_documents'], 2)
        self.assertLessEqual(graph['reserved_bytes'], RANGE_PDF_BYTES)
        self.assertEqual(calls[:2], [(ROOT, False, HTML_BYTES, 'direct'), (EVENT, False, HTML_BYTES, 'direct')])
        self.assertEqual(calls[2:4], [(ROOT + name, True, MAX_REVIEWED_PDF_BYTES, 'direct')
                                     for name in ('first.pdf', 'second.pdf')])
        self.assertLess(calls[4][2], MAX_REVIEWED_PDF_BYTES)
        self.assertEqual((self.output / 'blobs' / digest(first)).read_bytes(), first)
        self.assertEqual((self.output / 'blobs' / digest(second)).read_bytes(), second)
        self.assertFalse((self.output / 'blobs' / digest(ATTACHMENT)).exists())

    def test_daily_claim_export_reuses_exact_acquisition_across_worker_retries(self):
        self.seed('Outra seção.\fEdital nº 7/2026 do Concurso Público em ' + ROOT)
        checkpoint = 'checkpoints-' + 'a' * 32 + '.jsonl'
        (self.work / 'checkpoints.jsonl').rename(self.work / checkpoint)
        selection = {'checkpoint_file': checkpoint, 'run_id': 'a' * 64}
        result = advance(self.work, selection, POLICY, fetcher=self.read)
        self.assertEqual(result['additional_candidates'], 1)
        self.assertEqual(result['status'], 'complete_supported_graph')
        self.assertEqual((self.work / result['artifact_dir'] / 'blobs' / digest(ATTACHMENT)).read_bytes(), ATTACHMENT)

        retry = {'checkpoint_file': 'checkpoints-' + 'b' * 32 + '.jsonl', 'run_id': 'a' * 64}
        (self.work / checkpoint).rename(self.work / retry['checkpoint_file'])
        self.assertEqual(advance(self.work, retry, POLICY, fetcher=self.read), result)
        self.assertEqual(self.calls, [ROOT, EVENT, ROOT + 'scheduled.pdf'])

        updated_policy = {**POLICY, 'edges': []}
        narrowed = advance(self.work, retry, updated_policy, fetcher=self.read)
        self.assertEqual(narrowed['status'], 'incomplete')
        self.assertEqual(narrowed['additional_candidates'], 0)
        self.assertNotEqual(narrowed['artifact_dir'], result['artifact_dir'])
        report = json.loads((self.work / narrowed['artifact_dir'] / 'handoff.json').read_bytes())
        self.assertEqual(report['input_gaps'][0]['kind'], 'unapproved_notice_destination')
        self.assertEqual(self.calls, [ROOT, EVENT, ROOT + 'scheduled.pdf'])

    def test_daily_claim_rejects_mismatched_run_before_opening_links(self):
        self.seed('Outra seção.\fEdital nº 7/2026 do Concurso Público em ' + ROOT)
        selection = {'checkpoint_file': 'checkpoints.jsonl', 'run_id': 'b' * 64}
        with self.assertRaisesRegex(ValueError, 'Date-range checkpoint belongs to a different run'):
            advance(self.work, selection, POLICY, fetcher=self.read)
        self.assertEqual(self.calls, [])
        self.assertEqual(list((self.work / 'notice-handoffs').iterdir()), [])

    def test_unreviewed_domain_near_notice_does_not_create_an_acquisition_claim(self):
        self.seed('Outra seção.\fEdital nº 7/2026 do Concurso Público em https://outro.gov.br/licitacoes')
        selection = {'checkpoint_file': 'checkpoints.jsonl', 'run_id': 'a' * 64}
        result = advance(self.work, selection, POLICY, fetcher=self.read)
        self.assertEqual(result['status'], 'no_scoped_notice')
        self.assertEqual(self.calls, [])

    def test_federal_claim_requires_exact_and_complete_gazette_export_before_fetch(self):
        self.seed('No dated PDF lead for institutional directory acquisition')
        path = self.work / 'checkpoints.jsonl'
        source = json.loads(path.read_bytes())
        source['result']['adapter'] = 'dou'
        selection = {'checkpoint_file': path.name, 'run_id': source['run_id'], 'root_id': 'test-gazette'}
        window = tuple(date.fromisoformat(day) for day in WINDOW)

        def write(record):
            path.write_bytes(canonical({**record, 'receipt_digest': digest(canonical(record['result']))}) + b'\n')

        write(source)
        with self.assertRaisesRegex(ValueError, 'missing gazette checkpoint days'):
            advance_federal_directories(self.work, selection, {}, window, fetcher=self.read)
        for overrides in ({'run_id': 'c' * 64}, {'root_id': 'another-gazette'}):
            with self.assertRaisesRegex(ValueError, 'does not match the settled gazette schedule'):
                advance_federal_directories(self.work, {**selection, **overrides}, {}, window, fetcher=self.read)
        self.assertEqual(self.calls, [])

    def test_changed_checkpoint_never_reaches_handoff(self):
        self.seed('Outra seção.\fEdital nº 7/2026 do Concurso Público em ' + ROOT)
        checkpoint = self.work / 'checkpoints.jsonl'
        record = json.loads(checkpoint.read_bytes())
        record['result']['publications'][0]['page'] = 1
        checkpoint.write_bytes(canonical(record) + b'\n')
        with self.assertRaisesRegex(ValueError, 'Date-range checkpoint receipt digest differs'):
            run(self.work, POLICY, self.output, fetcher=self.read)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.calls, [])

    def test_candidate_cap_preserves_deferred_notice(self):
        self.seed('Outra seção.\fEdital nº 7/2026 do Concurso Público em ' + ROOT
                  + '\nEdital nº 9/2026 do Concurso Público em ' + ROOT)
        summary = run(self.work, POLICY, self.output, max_notices=1, fetcher=self.read)
        self.assertEqual(summary['status'], 'bounded')
        self.assertEqual(summary['deferred_notices'], 1)
        self.assertEqual(summary['notices'], 1)


if __name__ == '__main__':
    unittest.main()

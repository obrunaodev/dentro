"""Verify date-range provenance before following scoped publication links."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rebuild.blind.test_handoff import EVENT, POLICY, ROOT, receipt
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_handoff import run


DAY = '2026-11-10'
WINDOW = ['2026-11-09', '2026-11-15']
SOURCE = 'https://diario.gov.br/edicao/100'
PDF = b'%PDF-1.4 gazette %%EOF'
ATTACHMENT = b'%PDF-1.4 attachment %%EOF'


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

"""Check independent provider retries and dated coverage on an isolated filesystem."""
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.daily_listing_control import capture_openings, run


class DailyControlTests(unittest.TestCase):
    def test_failed_visibility_retries_and_first_success_is_preserved_by_local_date(self):
        now = datetime(2026, 11, 27, 1, tzinfo=timezone.utc)
        payload = {'public': [{'evidence': 'signed revision'}], 'historical': [], 'pages': []}
        def failed():
            raise ValueError('mismatched revision')
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(capture_openings(folder, now, failed), {'failed': 'mismatched revision'})
            self.assertEqual(capture_openings(folder, now, lambda: payload)['public'], 1)
            self.assertEqual(capture_openings(folder, now, failed), {'state': 'already_recorded'})
            with gzip.open(folder/'2026-11-26'/'public-openings.json.gz') as receipt:
                self.assertEqual(json.load(receipt), payload)

    def test_partial_retry_and_complete_replay_make_no_repeated_requests(self):
        now = datetime(2026, 1, 2, 1, tzinfo=timezone.utc)
        scope = 'municipal:executive:35:3550308'
        coverage = lambda: {'as_of': now.isoformat(), 'rows': [[scope, 'SP', 'São Paulo', 'checked']]}
        geo = lambda: {'municipalities': [{'uf': 'SP', 'name': 'São Paulo', 'ibge_id': '3550308'}],
                       'states': [{'uf': 'SP', 'name': 'São Paulo'}]}
        url = 'https://www.pciconcursos.com.br/noticias/exemplo'
        html = f'<div class="ua" id="SP"></div><div data-url="{url}"><a href="{url}">Prefeitura de São Paulo</a></div>'
        ache = ('<h2 id="sao-paulo">Estado</h2><table class="tbl-conc"><a '
                'href="https://www.acheconcursos.com.br/concursos-sp/edital-123"><span class="titulo">'
                'Prefeitura de São Paulo-SP abre concurso</span></a></table>')
        attempts = []
        def fetch(key):
            attempts.append(key)
            if key == 'ache' and attempts.count(key) == 1:
                raise OSError('unavailable')
            return (html if key == 'pci' else ache).encode()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            controls = [run(folder, now, coverage, geo, lambda: [], fetch) for _ in range(3)]
            self.assertEqual(attempts, ['pci', 'ache', 'ache'])
            self.assertEqual(controls[0]['ache'], {'failed': 'unavailable'})
            self.assertEqual(controls[1]['ache']['municipal'], {'checked': 1})
            self.assertEqual(controls[2], {})
            receipt = json.loads(gzip.decompress((folder/'2026-01-01'/'pci.json.gz').read_bytes()))
            self.assertEqual(receipt['index']['unique_articles'], 1)

    def test_changed_section_retains_partial_receipt_and_retries_that_provider(self):
        now = datetime(2026, 1, 2, 14, tzinfo=timezone.utc)
        states = [{'uf': uf, 'name': name} for uf, name in [('SP','São Paulo'), ('MG','Minas Gerais')]]
        coverage = lambda: {'as_of': now.isoformat(), 'rows': []}
        geo = lambda: {'municipalities': [], 'states': states}
        url = 'https://www.acheconcursos.com.br/concursos-sp/edital-123'
        good = f'<h2 id="sao-paulo">SP</h2><table class="tbl-conc"><a href="{url}"><span class="titulo">Teste</span></a></table>'
        wrong = '<h2 id="minas-gerais">MG</h2><table class="tbl-conc"><tr><td>Conteúdo em outro formato</td></tr></table>'
        def fetch(key):
            if key == 'pci':
                raise OSError('unavailable')
            return (good+wrong).encode()
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            result = run(base, now, coverage, geo, lambda: [], fetch)
            self.assertEqual(result['ache']['partial'], ['MG'])
            folder = base/'2026-01-02'
            self.assertTrue((folder/'ache.partial.json.gz').exists())
            self.assertFalse((folder/'ache.json.gz').exists())
            result = run(base, now, coverage, geo, lambda: [], lambda key: good.encode() if key=='ache' else b'x')
            self.assertNotIn('partial', result['ache'])
            self.assertTrue((folder/'ache.json.gz').exists())

    def test_stale_coverage_stops_before_fetch(self):
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, 'stale'):
            run(Path(tmp), datetime(2026, 1, 3, tzinfo=timezone.utc),
                lambda: {'as_of': '2026-01-01T00:00:00+00:00'}, None, None, None)

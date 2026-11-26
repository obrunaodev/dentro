"""Check independent provider retries and dated coverage on an isolated filesystem."""
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.daily_listing_control import run


class DailyControlTests(unittest.TestCase):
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

    def test_stale_coverage_stops_before_fetch(self):
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, 'stale'):
            run(Path(tmp), datetime(2026, 1, 3, tzinfo=timezone.utc),
                lambda: {'as_of': '2026-01-01T00:00:00+00:00'}, None, None, None)

"""Verify a scheduled SINJ candidate against exactly its retained publisher chain."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode

from rebuild.catalog.act_intake import _item
from rebuild.institutions.source import canonical, digest
from rebuild.listings.date_range import roots_and_profiles
from rebuild.listings.pilot_schedule import ROOTS, PROFILES
from rebuild.listings.range_sinj_intake import collect
from rebuild.listings.source_sinj_archive import _index


class ScheduledSinjTests(TestCase):
    def test_followup_candidate_replays_only_with_its_original_capture(self):
        root, url, profile = roots_and_profiles(ROOTS, PROFILES, ['df-sinj-dodf'])[0]
        base = url.rsplit('/', 1)[0]
        day = date(2026, 11, 18)
        index = _index(base + '/ashx/DiarioConsulta.ashx', '1', day)
        file_id = '748a5fa4-2778-41b9-ac16-ea2218e95406'
        original = base + '/BaixarArquivoDiario.aspx?' + urlencode({'id_file': file_id})
        html = (b'var tiposDeFonte = {"results":[{"nm_tipo_fonte":"DODF","ch_tipo_fonte":"1"}]};\n'
                b'sUrl: "./ashx/DiarioConsulta.ashx?legacy=1"\n'
                b'<a href="./BaixarArquivoDiario.aspx?id_file=dynamic">')
        hit = {'nm_tipo_fonte': 'DODF', 'nm_tipo_edicao': 'Normal', 'dt_assinatura': '18/11/2026',
               'nr_diario': 9, 'arquivos': [{'arquivo_diario': {'id_file': file_id, 'filename': 'Íntegra.pdf'}}]}
        rows = json.dumps({'hits': {'total': 1, 'hits': [{'fields': {'partial': [hit]}}]}}).encode()
        pdf = b'%PDF-1.7 test bytes %%EOF'
        proof = dict(directory=url, directory_sha256=digest(html), month_index=index, index_sha256=digest(rows),
                     edition_type='Normal', edition_url=original, edition_sha256=digest(pdf),
                     number=9, date=day.isoformat())
        lines = ['EDITAL Nº 87/2026, DE 17 DE NOVEMBRO DE 2026',
                 'RESULTADO PROVISÓRIO NO CONCURSO PÚBLICO',
                 'EDITAL DE ABERTURA Nº 3/2025, DE 31 DE JANEIRO DE 2025']
        pages = ['Diário\n' + '\n'.join(line.ljust(90) + 'Other document'.ljust(90, 'X') for line in lines)]
        candidates = collect(proof, pages, profile)
        self.assertEqual(len(candidates['official_sinj_followups']), 1)
        captures = [(url, html), (index, rows), (original, pdf)]
        payload = dict(root=root, root_url=url, adapter='sinj', day=day.isoformat(),
                       editions=[proof], requests=[dict(url=source, method='GET', status=200, sha256=digest(body))
                                                   for source, body in captures], **candidates)
        with TemporaryDirectory() as folder, patch('rebuild.listings.range_sinj_intake._pdf_text', return_value=pages):
            directory = Path(folder)
            for _, body in captures:
                (directory / digest(body)).write_bytes(body)
            kind, item = _item(payload, digest(canonical(payload)), 0, directory)
            self.assertEqual((kind, item[0]['opening_number']), ('sinj_followup', '3/2025'))
            (directory / digest(pdf)).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'differs from its digest'):
                _item(payload, digest(canonical(payload)), 0, directory)

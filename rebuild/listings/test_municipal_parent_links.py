from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.institutions.source import canonical, digest
from .municipal_parent_links import resolve_municipal_parents, resolve_retained_run


class MunicipalParentLinksTest(TestCase):
    def test_exact_issuer_wins_over_a_misfiled_link_and_ambiguous_opening_is_held(self):
        with TemporaryDirectory() as folder:
            bodies = Path(folder) / 'bodies'
            bodies.mkdir()
            act = 'https://dom-web.pbh.gov.br/visualizacao/ato/123'
            pages = []
            for alias in ('ABCD', 'WXYZ'):
                body = f'''<h2>{alias} - Edital Nº 01/2029</h2>
                <span class="lbl-licitacao">MODALIDADE: Concurso Público</span>
                <span class="lbl-licitacao">DATA DA PUBLICAÇÃO: 01/05/2029</span>
                <span class="lbl-licitacao">SITUAÇÃO: Homologado</span>
                <div class="views-field-field-historico-da-licitacao"><table data-striping="1">
                <tr><th>Título</th><th>Link</th><th>Arquivo</th><th>Data</th></tr>
                <tr><td>Nomeação</td><td><a href="{act}" target="_blank">DOM</a></td>
                <td></td><td>01/06/2029</td></tr></table></div>'''.encode()
                sha = digest(body)
                (bodies / sha).write_bytes(body)
                pages.append({'url': f'https://prefeitura.pbh.gov.br/{alias.lower()}', 'sha256': sha,
                              'publication_date': '2029-05-01', 'issuer_route': alias.lower()})
            archive = {'kind': 'pbh-recruitment', 'modality': 'Concurso Público', 'pages': pages}
            notice = {'issuer_alias': 'abcd', 'number': 1, 'year': 2029,
                      'published_on': '2029-06-01', 'source_url': act}
            window = ('2029-06-01', '2029-06-03')
            matched, = resolve_municipal_parents([notice], [archive], bodies, window)
            self.assertEqual(matched['parent']['url'], pages[0]['url'])
            self.assertEqual(matched['parent']['status'], 'Homologado')
            self.assertTrue(matched['attachment_verified'])
            checkpoints = bodies.parent / 'checkpoints.jsonl'
            cited = {key: notice[key] for key in ('issuer_alias', 'number', 'year')}
            publications = [{'url': act, 'date': notice['published_on'], 'opening_citation': cited}]
            lines = []
            for run, evidence in [('a', {'archive_coverage': [{'id': 'other'}]}), ('b', {'publications': publications}),
                                  ('b', {'archive_coverage': [archive]})]:
                payload = dict(evidence, window=list(window), day=window[0])
                lines.append(canonical({'run_id': run * 64, 'input_digest': '0' * 64,
                                        'receipt_digest': digest(canonical(payload)), 'result': payload}))
            checkpoints.write_bytes(b'\n'.join(lines))
            self.assertEqual(resolve_retained_run(checkpoints), [matched])
            pages.append({**pages[0], 'url': 'https://prefeitura.pbh.gov.br/another'})
            held, = resolve_municipal_parents([notice], [archive], bodies, window)
            self.assertIsNone(held['parent'])

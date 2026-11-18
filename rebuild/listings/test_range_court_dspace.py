"""Verify that court copies are qualified by an exact act and its first operative clause."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rebuild.institutions.source import digest
from rebuild.listings.range_court_dspace import DIRECTORY_ROOT, _RetainedCourtFetch, _directory_member, _item_identity, _operative_kind
from rebuild.listings.range_http import Response, SourceFailure


class CourtCopyTests(unittest.TestCase):
    def test_directory_selects_another_uf_and_reports_municipality_scope(self):
        def row(number, territory):
            return ('<div class="col-sm-4">'
                    f'<a href="tribunal-regional-do-trabalho-da-{number}a-regiao-trt{number}/">'
                    f'Tribunal Regional do Trabalho da {number}ª Região (TRT{number})</a>'
                    f'<span>({territory})</span></div>')

        raw = ('<div class="directory"><h4>Tribunais Regionais do Trabalho:</h4>'
               + row(3, 'MG') + row(4, 'RS') + row(2, 'SP / Grande São Paulo')
               + row(15, 'SP / Interior') + row(8, 'AP e PA') + '</div>').encode()
        directory = Response(DIRECTORY_ROOT, raw, 200, {'content-type': 'text/html'})
        profile = {'directory_block': 'directory', 'territory': 'RS', 'jurisdiction_uf': '43'}
        name, alias, url, jurisdiction = _directory_member(directory, profile)
        self.assertIn('4ª Região', name)
        self.assertEqual((alias, jurisdiction), ('trt4', '43'))
        self.assertTrue(url.endswith('/tribunal-regional-do-trabalho-da-4a-regiao-trt4/'))
        with self.assertRaisesRegex(SourceFailure, 'court_directory_municipality_scope_unqualified'):
            _directory_member(directory, dict(profile, territory='SP', jurisdiction_uf='35'))
        shared = _directory_member(directory, dict(profile, territory='PA', jurisdiction_uf='15'))
        self.assertEqual((shared[1], shared[-1]), ('trt8', None))

    def test_follows_numbered_disposition_after_exact_header(self):
        title = 'Resolução Administrativa n. 7, de 3 de março de 2025'
        issuer = 'Tribunal Regional do Trabalho da 1ª Região'
        excerpt = (
            f'{issuer.upper()}\n{title.upper()}\nRESOLVEU, à unanimidade:\n'
            'I) AUTORIZAR a adoção das providências preparatórias destinadas à\n'
            'realização de concurso público para provimento de cargos de Analista Judiciário '
            f'do Quadro Permanente de Pessoal do {issuer}.\n'
            'II) APROVAR a constituição de um grupo de trabalho.'
        )
        self.assertEqual(_item_identity(title), ('resolucao administrativa', '7', date(2025, 3, 3)))
        self.assertEqual(_operative_kind(excerpt, title, issuer), 'preparation')
        with self.assertRaisesRegex(SourceFailure, 'court_archive_first_operative_clause_unverified'):
            _operative_kind(excerpt, title.replace('n. 7', 'n. 8'), issuer)
        with self.assertRaisesRegex(SourceFailure, 'court_archive_first_operative_clause_unverified'):
            _operative_kind(excerpt.replace('I) AUTORIZAR ', 'I) PROPOR AUTORIZAR '), title, issuer)
        other = excerpt.replace(f'Pessoal do {issuer}', 'Pessoal do Tribunal Regional do Trabalho da 2ª Região')
        with self.assertRaisesRegex(SourceFailure, 'court_archive_act_beneficiary_unverified'):
            _operative_kind(other, title, issuer)

    def test_replay_checks_exact_bytes_before_parsing(self):
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve()
            key = digest(b'official')
            (path / key).write_bytes(b'official')
            url = 'https://www.cnj.jus.br/'
            fetch = _RetainedCourtFetch(
                [{'method': 'GET', 'status': 200, 'url': url, 'parent': None, 'sha256': key}],
                path, path, ['www.cnj.jus.br'],
            )
            self.assertEqual(fetch(url).raw, b'official')
            with self.assertRaisesRegex(SourceFailure, 'court_replay_edge_unavailable'):
                fetch(url, parent=url)
            (path / key).write_bytes(b'forged')
            with self.assertRaisesRegex(ValueError, 'Retained evidence bytes differ from their digest'):
                fetch(url)


if __name__ == '__main__':
    unittest.main()

"""Test publisher identifiers against the exact dated municipal result card."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.listings.range_http import Response
from rebuild.listings.source_sigpub import browse


class SigpubIdentifierTests(TestCase):
    def test_new_id_formats_require_matching_local_printed_evidence(self):
        route = {'search_url': 'https://www.diariomunicipal.com.br/example/pesquisar',
                 'entity_id': '79', 'label': 'Prefeitura Exemplo'}
        day = date(2025, 5, 9)
        for code, printed, valid in [
            ('B2203A4F', [], True), ('A2203A4F', ['B2203A4F'], False),
            ('ZK837L19M298', ['ZK837L19M298'], True), ('ZK837L19M298', [], False),
            ('ZK837L19M298', ['ZK837L19M298', 'ZK837L19M299'], False),
            ('ZK837L19/M298', ['ZK837L19/M298'], False),
        ]:
            with self.subTest(code=code, printed=printed), TemporaryDirectory() as folder:
                url = 'https://www.diariomunicipal.com.br/example/materia/' + code
                fields = ''.join(f'<div><dt>Código identificador</dt><dd><code>{value}</code></dd></div>'
                                 for value in printed)
                mark = (f'<option value="79" selected>{route["label"]}</option>'
                        f'<input name="busca_avancada[dataInicio]" value="{day}">'
                        f'<input name="busca_avancada[dataFim]" value="{day}">'
                        '<input name="busca_avancada[pagina]" value="1">'
                        f'<li class="materia-card"><a href="{url}">Ato</a>'
                        f'<span class="materia-card__entidade">{route["label"]}</span>'
                        f'<dl><div><dt>Circulação</dt><dd>09/05/2025</dd></div>{fields}</dl></li>')

                def fetch(query, _deadline):
                    return Response(query, mark.encode(), 200, {})

                if valid:
                    result = browse(route, day, day, Path(folder), 0, fetch, strict=True)
                    self.assertEqual(result['original_urls'], [url])
                else:
                    with self.assertRaisesRegex(ValueError, 'unverified result cards'):
                        browse(route, day, day, Path(folder), 0, fetch, strict=True)

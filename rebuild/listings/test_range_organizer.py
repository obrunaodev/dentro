"""Verify independent discovery and replay of an issuer's organizer announcement."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rebuild.institutions.source import digest
from rebuild.listings.range_http import Response
from rebuild.listings.range_organizer import replay, scan


class OrganizerRangeTests(unittest.TestCase):
    def test_official_search_discovers_original_and_replays_the_exact_edge(self):
        scope = 'https://www.gov.br/example'
        index = scope + '/search?SearchableText=concurso'
        article = scope + '/noticias/seleciona-banca-concurso'
        foreign = scope + '-other/noticias/seleciona-banca-concurso'
        cited = 'https://www.in.gov.br/en/web/dou/-/portaria-mgi-n-5.092-123456'
        state = json.dumps({'items': [{'@id': url} for url in [article, foreign]]}).replace('/', r'\u002F')
        bodies = {index: f'<main><script>window.__data={state}</script></main>'.encode(),
                  article: ('<main><h1>Secretaria seleciona Instituto Azul para organizar concurso</h1>'
                            '<span>Publicado em 15/11/2026</span><p>Instituto Azul é a banca '
                            'organizadora do concurso público.</p>'
                            f'<p>O concurso foi <a href="{cited}">autorizado</a>.</p></main>').encode()}
        calls = []
        with TemporaryDirectory() as directory:
            path = Path(directory)

            def fetch(url, *, limit, parent=None):
                raw = bodies[url]
                checksum = digest(raw)
                (path / checksum).write_bytes(raw)
                calls.append({'url': url, 'parent': parent, 'sha256': checksum, 'status': 200, 'method': 'GET'})
                return Response(url, raw, 200, {})

            result = scan(index, (date(2026, 11, 15), date(2026, 11, 16)), fetch, {'news_scope': scope})
            self.assertEqual([row['url'] for row in calls], [index, article])
            item, = result['official_organizer_updates']
            self.assertEqual(item['authorization_urls'], [cited.replace('/en/web/', '/web/')])
            payload = {'requests': calls, 'root_url': index}
            self.assertEqual(replay(payload, item, path, scope), item)
            with self.assertRaisesRegex(ValueError, 'capture_changed'):
                replay(payload, item | {'organizer': 'Instituto Verde'}, path, scope)
            (path / item['sha256']).write_text('wrong bytes')
            with self.assertRaisesRegex(ValueError, 'digest_mismatch'):
                replay(payload, item, path, scope)

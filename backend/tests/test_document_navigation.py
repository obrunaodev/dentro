import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.document_navigation import navigation_only_link


class DocumentNavigationTest(unittest.TestCase):
    def test_archived_navigation_is_rejected_but_body_link_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
            Path(folder, 'page').write_text('<nav><a href="/concursos">Concursos</a>'
                '<a href="/edital.pdf">Edital</a></nav><main><a href="/edital.pdf">Edital</a></main>')
            doc = {'media_type': 'text/html', 'archive_key': 'page', 'url': 'https://official.example/concurso'}
            self.assertTrue(navigation_only_link(doc, 'https://official.example/concursos'))
            self.assertFalse(navigation_only_link(doc, 'https://official.example/edital.pdf'))
            self.assertFalse(navigation_only_link(doc, 'https://official.example/unseen'))
            self.assertFalse(navigation_only_link({**doc, 'archive_key': 'missing'}, 'https://official.example/concursos'))
            with self.assertRaises(ValueError):
                navigation_only_link({**doc, 'archive_key': '../escape'}, 'https://official.example/concursos')

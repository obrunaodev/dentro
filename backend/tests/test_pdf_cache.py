import gzip
import json
import tempfile
import unittest
from pathlib import Path

from app.pdf_refresh import _read_cache
from app.pdf_text import ExtractionError
from app.pdf_cache import VALUE_LIMIT


class PDFCacheTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name) / 'cache.json.gz'

    def write(self, value):
        self.cache.write_bytes(gzip.compress(json.dumps(value, ensure_ascii=False).encode()))

    def test_complete_cache_above_old_limit_is_read_page_by_page(self):
        pages = [{'page': number, 'text': 'Publicação oficial ' * 60000} for number in range(1, 19)]
        value = {'status': 'extracted', 'pages': pages, 'validation': {'accepted': True}, 'engine': 'progressive'}
        self.assertGreater(len(json.dumps(value, ensure_ascii=False).encode()), 16 * 1024 * 1024)
        self.write(value)
        self.assertEqual(_read_cache(self.cache), value)

    def test_individual_page_still_has_a_size_limit(self):
        self.write({'status': 'extracted', 'pages': [{'page': 1, 'text': 'x' * (VALUE_LIMIT + 1)}]})
        with self.assertRaises(ExtractionError):
            _read_cache(self.cache)

    def test_malformed_and_truncated_caches_are_rejected(self):
        for raw in ('{"status":"extracted","pages":[', '{"pages":[],"pages":[]}',
                    '{"status":"extracted","pages":[]} extra', '{"status":"extracted","pages":[1]}'):
            with self.subTest(raw=raw):
                self.cache.write_bytes(gzip.compress(raw.encode()))
                with self.assertRaises((ExtractionError, ValueError)):
                    _read_cache(self.cache)

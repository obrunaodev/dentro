import json
import unittest

from app.source_text import normalize_source_result


class SourceUnicodeTest(unittest.TestCase):
    def test_invalid_unicode_is_visible_and_literal_escape_is_preserved(self):
        text = 'left\x00right\ud800end\\u0000 \ud83d\ude00'
        original = {'observations': [{'url': 'https://example.org/notice', 'documents': [
            {'url': 'https://example.org/edital.pdf', 'sha256': 'original-hash', 'archive_key': 'source/original',
             'pages': [{'page': 1, 'text': text}]}]}]}
        normalized = normalize_source_result(original)
        document = normalized['observations'][0]['documents'][0]
        self.assertEqual(document['pages'][0]['text'], 'left\ufffdright\ufffdend\\u0000 😀')
        self.assertEqual(document['sha256'], 'original-hash')
        self.assertEqual(document['archive_key'], 'source/original')
        self.assertEqual(original['observations'][0]['documents'][0]['pages'][0]['text'], text)
        self.assertEqual(document['text_normalization'], {'code': 'unicode_normalized', 'nul_replacements': 1,
                                                          'unpaired_surrogate_replacements': 1, 'surrogate_pairs_decoded': 1})
        self.assertEqual(normalized['observations'][0]['text_normalization'], normalized['text_normalization'])
        json.dumps(normalized, ensure_ascii=False).encode('utf-8')

    def test_valid_text_is_unchanged_and_has_no_warning(self):
        original = {'url': 'https://example.org', 'text': r'Literal \u0000 e português 😀'}
        self.assertEqual(normalize_source_result(original), original)

    def test_key_collision_is_rejected_instead_of_overwriting_source_data(self):
        with self.assertRaisesRegex(ValueError, 'collide'):
            normalize_source_result({'\x00': 'first', '\ufffd': 'second'})


if __name__ == '__main__':
    unittest.main()

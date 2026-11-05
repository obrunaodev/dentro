"""Validate generic byte-bound HTML decoding without network access or institution rules."""
import hashlib
import unittest

from collectors.browser_client import RenderedBody
from collectors.html_encoding import ArchivedHtmlBody, decode_html, encoding_evidence
from collectors.http_cache import _ResponseBody


class HtmlEncodingTest(unittest.TestCase):
    def body(self, text, charset, header):
        data = text.encode(charset)
        return _ResponseBody(data, {'content_type': header, 'sha256': hashlib.sha256(data).hexdigest()})

    def test_http_charset_wins_over_incorrect_meta_and_replays_identically(self):
        text = '<meta charset="utf-8"><h1>Concurso Público: Inscrição</h1>'
        body = self.body(text, 'iso-8859-1', 'text/html; charset=iso-8859-1')
        receipt = encoding_evidence(body)
        self.assertEqual(receipt['source'], 'http_header')
        self.assertEqual(receipt['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(decode_html(body), (text, False))
        self.assertEqual(decode_html(ArchivedHtmlBody(bytes(body), receipt)), (text, False))

    def test_supported_http_aliases_and_portuguese_utf8(self):
        for encoding, header in [('utf-8', 'UTF-8'), ('iso-8859-1', 'latin1'), ('windows-1252', 'cp1252')]:
            with self.subTest(encoding=encoding):
                body = self.body('Inscrição – inscrição' if encoding != 'iso-8859-1' else 'Inscrição', encoding, 'text/html; charset="' + header + '"')
                self.assertEqual(decode_html(body), (body.decode(encoding), False))

    def test_old_utf8_and_supported_meta_only_archives_remain_readable(self):
        for text, charset in [('<meta charset="iso-8859-1">Inscrição', 'utf-8'),
                              ('<meta charset="windows-1252">Inscrição – cargos', 'windows-1252'), ('Inscrição', 'utf-8')]:
            self.assertEqual(decode_html(text.encode(charset)), (text, False))

    def test_unsupported_or_ambiguous_explicit_charsets_fail_instead_of_guessing(self):
        for header in ('text/html; charset=gbk', 'text/html; charset=utf-8; charset=iso-8859-1'):
            with self.assertRaises(ValueError):
                decode_html(_ResponseBody(b'<p>Publicacao</p>', {'content_type': header}))
        with self.assertRaises(ValueError):
            decode_html(b'<meta charset="unknown-encoding">Publicacao')

    def test_malformed_default_utf8_reports_damage_without_latin1_fallback(self):
        self.assertEqual(decode_html(b'Inscri\xe7\xe3o')[1], True)

    def test_rendered_browser_representation_overrides_origin_charset(self):
        text = '<meta charset="iso-8859-1">Inscrição'
        data = text.encode()
        body = RenderedBody(data, {'url': 'https://public.example.org', 'representation': 'rendered_utf8', 'sha256': hashlib.sha256(data).hexdigest()})
        body.http_evidence = {'content_type': 'text/html; charset=iso-8859-1'}
        receipt = encoding_evidence(body)
        self.assertEqual(receipt['source'], 'browser_dom')
        self.assertEqual(decode_html(ArchivedHtmlBody(bytes(body), receipt)), (text, False))

    def test_wrong_digest_and_incompatible_encoding_receipts_are_rejected(self):
        receipt = encoding_evidence(b'Original')
        with self.assertRaises(ValueError):
            ArchivedHtmlBody(b'Changed', receipt)
        for change in ({'policy': 1}, {'charset': 'gbk'}, {'source': 'unknown'}, {'source': 'browser_dom', 'charset': 'iso-8859-1'}):
            with self.assertRaises(ValueError):
                ArchivedHtmlBody(b'Original', {**receipt, **change})

    def test_utf8_bom_is_preserved_and_takes_precedence_over_transport(self):
        text = '\ufeffInscrição'
        body = self.body(text, 'utf-8', 'text/html; charset=iso-8859-1')
        self.assertEqual(encoding_evidence(body)['source'], 'utf8_bom')
        self.assertEqual(decode_html(body), (text, False))

    def test_transport_header_from_other_bytes_cannot_select_a_charset(self):
        body = _ResponseBody(b'Original', {'content_type': 'text/html; charset=iso-8859-1', 'sha256': '0' * 64})
        with self.assertRaises(ValueError):
            decode_html(body)

    def test_only_real_meta_elements_declare_an_encoding(self):
        for text in ('<script>const query = "charset=gbk";</script>Inscrição',
                     '<script>const html = \'<meta charset="gbk">\';</script>Inscrição',
                     '<!-- <meta charset="gbk"> -->Inscrição',
                     '<a href="/?charset=gbk">Inscrição</a>', '<meta http-equiv>Inscrição'):
            with self.subTest(text=text):
                self.assertEqual(decode_html(text.encode()), (text, False))

    def test_meta_http_equiv_is_supported_and_duplicate_declarations_rejected(self):
        text = '<meta http-equiv="Content-Type" content="text/html; charset=windows-1252">Inscrição – cargos'
        self.assertEqual(decode_html(text.encode('windows-1252')), (text, False))
        for body in (b'<meta charset="utf-8"><meta charset="iso-8859-1">',
                     b'<meta charset="utf-8"><meta charset="utf-8">',
                     b'<meta charset="utf-8" charset="windows-1252">'):
            with self.assertRaises(ValueError):
                decode_html(body)

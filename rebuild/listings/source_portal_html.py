"""Decode discovery portal bytes without guessing the publisher's HTML charset."""

from codecs import BOM_UTF8
from email.message import Message
from html.parser import HTMLParser
import re


_ENCODINGS = {'utf-8': 'utf-8', 'utf8': 'utf-8', 'iso-8859-1': 'iso-8859-1',
              'latin1': 'iso-8859-1', 'latin-1': 'iso-8859-1', 'windows-1252': 'windows-1252',
              'cp1252': 'windows-1252'}


def _charsets(content_type):
    if content_type is None:
        return []
    header = Message()
    header['content-type'] = content_type
    return [value for name, value in header.get_params() if name == 'charset']


class _HtmlCharsets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.declarations = []
        self.in_preamble = True

    def handle_starttag(self, tag, attrs):
        if tag == 'body':
            self.in_preamble = False
        if tag != 'meta' or not self.in_preamble:
            return
        self.declarations.extend(value for name, value in attrs if name == 'charset')
        if any(name == 'http-equiv' and (value or '').strip().casefold() == 'content-type' for name, value in attrs):
            for name, value in attrs:
                if name == 'content':
                    self.declarations.extend(_charsets(value))

    def handle_endtag(self, tag):
        if tag == 'head':
            self.in_preamble = False


def _agreed_html(raw, content_type, header, encodings):
    if (content_type or '').partition(';')[0].strip().lower() not in ('text/html','application/xhtml+xml'):
        raise ValueError('Conflicting source portal HTML charset declarations')
    if raw.startswith(BOM_UTF8):
        return raw.decode('utf-8-sig'), 'utf-8'
    # The HTML Encoding Standard defines Latin-1 and Windows-1252 as labels for the same decoder.
    if encodings == {'iso-8859-1','windows-1252'}:
        return raw.decode('windows-1252'), 'windows-1252'
    if raw.isascii():
        return raw.decode('ascii'), 'utf-8'
    # Reject an alternative that would require replacing bytes or introducing forbidden HTML controls.
    # Other valid, different readings remain ambiguous even if the HTTP header prefers one.
    declared = {_ENCODINGS.get(label.strip().casefold()) for label in header if isinstance(label,str)}
    if declared == {'utf-8'} and 'utf-8' in encodings:
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            pass
        else:
            if not re.search(r'[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]', text):
                try:
                    raw.decode('windows-1252')
                except UnicodeDecodeError:
                    return text, 'utf-8'
    raise ValueError('Conflicting source portal HTML charset declarations')


def decode(raw, content_type):
    """Return strict portal text and the agreed charset, with UTF-8 as the only default."""
    if not isinstance(raw, bytes) or content_type is not None and not isinstance(content_type, str):
        raise ValueError('Expected source portal bytes and optional Content-Type')
    prefix = _HtmlCharsets()
    # Latin-1 preserves every byte during ASCII declaration inspection. It does not select an encoding.
    prefix.feed(raw[:8192].decode('iso-8859-1'))
    prefix.close()
    header = _charsets(content_type)
    declarations = header + prefix.declarations
    if raw.startswith(BOM_UTF8):
        declarations.append('utf-8')
    encodings = {_ENCODINGS.get(value.strip().casefold()) if isinstance(value, str) else None for value in declarations}
    if None in encodings:
        raise ValueError('Unsupported source portal HTML charset')
    if len(encodings) > 1:
        return _agreed_html(raw, content_type, header, encodings)
    charset = encodings.pop() if encodings else 'utf-8'
    return raw.decode('utf-8-sig' if charset == 'utf-8' else charset), charset

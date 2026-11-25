"""Decode discovery portal bytes without guessing the publisher's HTML charset."""

from codecs import BOM_UTF8
from email.message import Message
from html.parser import HTMLParser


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


def decode(raw, content_type):
    """Return strict portal text and the agreed charset, with UTF-8 as the only default."""
    if not isinstance(raw, bytes) or content_type is not None and not isinstance(content_type, str):
        raise ValueError('Expected source portal bytes and optional Content-Type')
    prefix = _HtmlCharsets()
    # Latin-1 preserves every byte during ASCII declaration inspection. It does not select an encoding.
    prefix.feed(raw[:8192].decode('iso-8859-1'))
    prefix.close()
    declarations = _charsets(content_type) + prefix.declarations
    if raw.startswith(BOM_UTF8):
        declarations.append('utf-8')
    encodings = {_ENCODINGS.get(value.strip().casefold()) if isinstance(value, str) else None for value in declarations}
    if None in encodings:
        raise ValueError('Unsupported source portal HTML charset')
    if len(encodings) > 1:
        raise ValueError('Conflicting source portal HTML charset declarations')
    charset = encodings.pop() if encodings else 'utf-8'
    return raw.decode('utf-8-sig' if charset == 'utf-8' else charset), charset

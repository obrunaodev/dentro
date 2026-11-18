"""Bound declared HTML encodings for already selected organizer events."""
import re


_HTML_HEADER = re.compile(r'[ \t]*text/html[ \t]*(?:;[ \t]*charset[ \t]*=[ \t]*(?:"([a-z0-9-]+)"|([a-z0-9-]+))[ \t]*)?', re.I | re.ASCII)
_ENCODINGS = {'utf-8', 'iso-8859-1'}


def _encoding(value):
    if not isinstance(value, str) or value.casefold() not in _ENCODINGS:
        raise ValueError('Unsupported HTML charset declaration')
    return value.casefold()


def declared_charset(content_type):
    """Accept one bounded literal HTML charset parameter when the HTTP header supplies it."""
    if not isinstance(content_type, str) or not 0 < len(content_type) <= 256:
        raise ValueError('Bounded HTML Content-Type required')
    match = _HTML_HEADER.fullmatch(content_type)
    if match is None:
        raise ValueError('Unsupported or ambiguous HTML Content-Type')
    value = match.group(1) or match.group(2)
    return _encoding(value) if value is not None else None


def verify_meta(nodes, declared):
    """Require every supported in-band declaration to agree with the HTTP charset."""
    for node in nodes:
        if node['tag'] != 'meta':
            continue
        attrs = node['attrs']
        if 'charset' in attrs and _encoding(attrs['charset']) != declared:
            raise ValueError('HTML charset declarations conflict')
        if (attrs.get('http-equiv') or '').strip().casefold() == 'content-type':
            charset = declared_charset(attrs.get('content'))
            if charset is not None and charset != declared:
                raise ValueError('HTML charset declarations conflict')

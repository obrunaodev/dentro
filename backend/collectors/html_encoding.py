"""Choose supported HTML decoding from byte-bound transport and rendering evidence."""
import hashlib
from email.message import Message
from html.parser import HTMLParser

POLICY = 2
_SUPPORTED = {'utf-8': 'utf-8', 'utf8': 'utf-8', 'iso-8859-1': 'iso-8859-1', 'latin1': 'iso-8859-1',
              'windows-1252': 'windows-1252', 'cp1252': 'windows-1252'}


class ArchivedHtmlBody(bytes):
    """Restore an immutable decoding receipt when archive reads return plain bytes."""
    def __new__(cls, body, evidence):
        instance = super().__new__(cls, body)
        instance.html_encoding_evidence = validate_encoding_evidence(body, evidence)
        return instance


def _charset(value):
    if not isinstance(value, str) or value.casefold() not in _SUPPORTED:
        raise ValueError('Unsupported declared HTML charset')
    return _SUPPORTED[value.casefold()]


def _http_charset(evidence):
    if not isinstance(evidence, dict):
        raise ValueError('Invalid HTML transport evidence')
    content_type = evidence.get('content_type')
    if content_type is None:
        return None
    if not isinstance(content_type, str) or len(content_type) > 2048:
        raise ValueError('Invalid HTML Content-Type evidence')
    header = Message()
    header['content-type'] = content_type
    parameters = header.get_params()
    if parameters is None:
        raise ValueError('Invalid HTML Content-Type evidence')
    declarations = [value for key, value in parameters[1:] if key.casefold() == 'charset']
    if len(declarations) > 1:
        raise ValueError('Ambiguous declared HTML charset')
    return _charset(declarations[0]) if declarations else None


def encoding_evidence(body):
    """Retain the exact byte digest, selected charset and its authoritative origin."""
    if not isinstance(body, bytes) or not 1 <= len(body) <= 10 * 1024 * 1024:
        raise ValueError('Invalid HTML encoding input')
    retained = getattr(body, 'html_encoding_evidence', None)
    if retained is not None:
        return validate_encoding_evidence(body, retained)
    digest = hashlib.sha256(body).hexdigest()
    browser = getattr(body, 'browser_evidence', {})
    if not isinstance(browser, dict):
        raise ValueError('Invalid HTML rendering evidence')
    if browser.get('representation') == 'rendered_utf8':
        if browser.get('sha256') != digest:
            raise ValueError('Rendered HTML digest does not match its evidence')
        charset, source = 'utf-8', 'browser_dom'
    elif browser.get('representation') is not None:
        raise ValueError('Unsupported HTML rendering representation')
    elif body.startswith(b'\xef\xbb\xbf'):
        charset, source = 'utf-8', 'utf8_bom'
    else:
        transport = getattr(body, 'http_evidence', {})
        charset = _http_charset(transport)
        if charset is not None and transport.get('sha256') != digest:
            raise ValueError('HTML transport charset is not bound to these bytes')
        source = 'http_header'
        if charset is None:
            charset, source = _unattributed_charset(body)
    return {'policy': POLICY, 'sha256': digest, 'charset': charset, 'source': source}


class _MetaDeclarations(HTMLParser):
    def __init__(self):
        super().__init__()
        self.charsets = []

    def handle_starttag(self, tag, attributes):
        if tag != 'meta':
            return
        for name, value in attributes:
            if name == 'charset':
                self.charsets.append(_charset(value))
        values = dict(attributes)
        equivalent = values.get('http-equiv')
        if isinstance(equivalent, str) and equivalent.casefold() == 'content-type' and 'content' in values:
            charset = _http_charset({'content_type': values['content']})
            if charset is not None:
                self.charsets.append(charset)


def _unattributed_charset(body):
    declarations = _MetaDeclarations()
    # Latin-1 is a byte-preserving lexical view for ASCII HTML attributes, never decoded output.
    declarations.feed(body[:8192].decode('iso-8859-1'))
    if len(declarations.charsets) > 1:
        raise ValueError('Ambiguous declared HTML meta charset')
    meta = declarations.charsets[0] if declarations.charsets else None
    # Old archives have no HTTP receipt; retain their successful UTF-8 interpretation.
    try:
        body.decode('utf-8')
        return 'utf-8', 'utf8_bytes'
    except UnicodeDecodeError:
        return (meta, 'html_meta') if meta is not None else ('utf-8', 'utf8_default')


def current_decoding_identity(evidence):
    """Validate the semantic policy, canonical charset and representation without a raw-byte identity."""
    return (isinstance(evidence, dict) and set(evidence) == {'policy', 'charset', 'source'}
            and type(evidence['policy']) is int and evidence['policy'] == POLICY
            and isinstance(evidence['charset'], str) and evidence['charset'] in set(_SUPPORTED.values())
            and evidence['source'] in ('browser_dom', 'http_header', 'utf8_bytes', 'html_meta', 'utf8_default', 'utf8_bom')
            and (evidence['source'] in ('http_header', 'html_meta') or evidence['charset'] == 'utf-8'))


def current_encoding_receipt(evidence, digest):
    """Check a receipt's complete supported shape against an independently retained byte digest."""
    return (isinstance(evidence, dict) and set(evidence) == {'policy', 'sha256', 'charset', 'source'}
            and evidence['sha256'] == digest
            and current_decoding_identity({key: value for key, value in evidence.items() if key != 'sha256'}))


def validate_encoding_evidence(body, evidence):
    """Reject a decoding receipt copied from other bytes or an unsupported policy."""
    if not isinstance(body, bytes) or not 1 <= len(body) <= 10 * 1024 * 1024:
        raise ValueError('Invalid archived HTML encoding evidence')
    if not current_encoding_receipt(evidence, hashlib.sha256(body).hexdigest()):
        raise ValueError('Archived HTML encoding evidence does not match its bytes or policy')
    return dict(evidence)


def decode_html(body, evidence=None):
    """Decode supported public HTML and report malformed bytes without guessing an encoding."""
    receipt = encoding_evidence(body) if evidence is None else validate_encoding_evidence(body, evidence)
    try:
        return body.decode(receipt['charset']), False
    except UnicodeDecodeError:
        return body.decode(receipt['charset'], errors='replace'), True


def strict_html(body):
    """Reject malformed HTML before decoded text can become authoritative record evidence."""
    text, damaged = decode_html(body)
    if damaged:
        raise ValueError('Declared HTML encoding cannot decode the archived bytes')
    return text


def decoding_identity(body):
    """Keep charset and policy changes semantic while ignoring raw-wrapper and fetch-clock changes."""
    return {key: value for key, value in encoding_evidence(body).items() if key != 'sha256'}


def restore_html_body(body, receipt):
    """Restore only captured transport or rendering facts associated with these archived bytes."""
    if not isinstance(receipt, dict):
        raise ValueError('Invalid archived HTML response receipt')
    if 'encoding_evidence' in receipt:
        return ArchivedHtmlBody(body, receipt['encoding_evidence'])
    restored = bytes.__new__(ArchivedHtmlBody, body)
    restored.http_evidence = receipt.get('http_evidence', {})
    restored.browser_evidence = receipt.get('browser_evidence', {})
    return ArchivedHtmlBody(body, encoding_evidence(restored))

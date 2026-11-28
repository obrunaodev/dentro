"""Public HTTPS source URL validation and canonical form shared by every layer."""
import ipaddress
import re
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit


def source_url(value):
    """Validate a reviewed HTTPS origin without credentials or alternate ports."""
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) <= 32 for c in value):
        raise ValueError('Invalid source URL')
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.fragment or parsed.port not in (None, 443)):
        raise ValueError('HTTPS public source required')
    try:
        ipaddress.ip_address(parsed.hostname)
    except ValueError:
        if ('.' not in parsed.hostname or parsed.hostname.endswith(('.local', '.localhost', '.localdomain', '.internal', '.invalid', '.test'))
                or not all(re.fullmatch(r'[A-Za-z0-9-]{1,63}', part) for part in parsed.hostname.split('.'))):
            raise ValueError('Public DNS source name required')
    else:
        raise ValueError('IP literal source rejected')
    return parsed


def canonical_url(value, base=None):
    """Normalize fragments and default ports while rejecting ambiguous paths."""
    if not isinstance(value, str) or (base is not None and not isinstance(base, str)):
        raise ValueError('URL strings required')
    value = urljoin(base, value) if base else value
    parsed = urlsplit(value)
    if parsed.scheme == 'http':
        parsed = parsed._replace(scheme='https')
    parsed = parsed._replace(fragment='')
    source_url(urlunsplit(parsed))
    path = unquote(parsed.path)
    if '\\' in path or path != unquote(path) or set(path.split('/')) & {'.', '..'}:
        raise ValueError('Ambiguous source path')
    # Encode Unicode once for the HTTP request line without reinterpreting an
    # existing percent-encoded slash or changing the query parameter structure.
    path = re.sub(r'[^\x00-\x7f]+', lambda m: quote(m[0], safe=''), parsed.path or '/')
    query = re.sub(r'[^\x00-\x7f]+', lambda m: quote(m[0], safe=''), parsed.query)
    return urlunsplit(('https', parsed.hostname.lower(), path, query, ''))

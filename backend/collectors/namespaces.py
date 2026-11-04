"""Match evidenced URL namespaces without granting sibling paths or shared-platform tenants."""
from urllib.parse import parse_qs, unquote, urlsplit
from .banks import public_url


def path_in_namespace(path, prefix):
    """Respect path-segment boundaries and reject encoded traversal ambiguity."""
    if not isinstance(path, str) or not isinstance(prefix, str) or not prefix.startswith('/'):
        return False
    decoded, scope = unquote(path or '/'), unquote(prefix)
    if any(part in ('.', '..') for part in decoded.split('/')):
        return False
    if any(token in decoded.lower() for token in ('%2f', '%2e', '%5c')) or '\\' in decoded:
        return False
    boundary = scope.rstrip('/')
    return not boundary or decoded == boundary or decoded.startswith(boundary + '/')


def query_in_namespace(query, required):
    """Require every tenant discriminator without accepting an extra competing value."""
    if not isinstance(query, str) or not isinstance(required, dict):
        return False
    if any(not isinstance(key, str) or not isinstance(value, str) for key, value in required.items()):
        return False
    values = parse_qs(query, keep_blank_values=True)
    return all(key in values and values[key] and set(values[key]) == {value} for key, value in required.items())


def url_in_namespace(url, root):
    """Constrain a publisher grant to its explicit host, path and query namespace."""
    if not public_url(url) or not public_url(root):
        return False
    target, origin = urlsplit(url), urlsplit(root)
    if not target.hostname or not origin.hostname:
        return False
    if target.hostname.lower().removeprefix('www.') != origin.hostname.lower().removeprefix('www.'):
        return False
    query = parse_qs(origin.query, keep_blank_values=True)
    required = {key: values[0] for key, values in query.items() if len(values) == 1}
    if len(required) != len(query):
        return False
    return path_in_namespace(target.path, origin.path or '/') and query_in_namespace(target.query, required)

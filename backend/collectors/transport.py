"""Normalize observed HTTPS URLs and retain verified transport on official sources."""

import re
import socket
import ipaddress
import os
import ssl
from pathlib import Path
from http.client import HTTPSConnection
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import HTTPSHandler


def transport_url(url):
    """Encode raw path/query text once without changing hosts or query parameter semantics."""
    if not isinstance(url, str) or not url or any(ord(char) < 32 or ord(char) == 127 for char in url):
        raise ValueError('Invalid HTTPS source URL')
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.port not in (None, 443)
            or not parsed.netloc.isascii() or any(char.isspace() for char in parsed.netloc)
            or '\\' in parsed.netloc or '%' in parsed.netloc or url[0].isspace()):
        raise ValueError('Invalid HTTPS source authority')
    # Preserve valid escapes; a literal percent must be encoded rather than mistaken for one.
    path = re.sub(r'%(?![0-9A-Fa-f]{2})', '%25', parsed.path)
    query = re.sub(r'%(?![0-9A-Fa-f]{2})', '%25', parsed.query)
    path = quote(path, safe="/%:@!$&'()*+,;=-._~")
    query = quote(query, safe="%!$&'()*+,-./:;=?@_~")
    return urlunsplit((parsed.scheme, parsed.netloc, path, query, ''))


def public_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None,
                      family=socket.AF_UNSPEC):
    """Connect to a resolved public address while TLS retains the original hostname."""
    host, port = address
    addresses = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError('Source resolved to a non-public address')
    last_error = None
    for _, _, _, _, sockaddr in addresses:
        try:
            return socket.create_connection(sockaddr[:2], timeout, source_address)
        except OSError as exc:
            last_error = exc
    raise last_error


class PublicHTTPSConnection(HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Resolve and pin the destination in one operation, preventing DNS rebinding.
        self._create_connection = public_connection


class PublicHTTPSHandler(HTTPSHandler):
    """Use verified TLS over a connection restricted to globally routed addresses."""

    def __init__(self):
        context = ssl.create_default_context()
        bundle = os.environ.get('DENTRO_TLS_INTERMEDIATES', str(Path(__file__).resolve().parents[1] / 'reference_data/tls_intermediates.pem'))
        # Supplement incomplete publisher chains, but still require a trusted system root and hostname.
        context.load_verify_locations(cafile=bundle)
        context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
        super().__init__(context=context)

    def https_open(self, request):
        return self.do_open(PublicHTTPSConnection, request, context=self._context)

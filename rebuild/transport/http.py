"""Bounded public HTTPS requests: address pinning, size and time limits, and source failures."""
from dataclasses import dataclass
import http.client
from http.client import HTTPException
import ipaddress
import json
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
import zlib

from rebuild.core.encoding import digest
from rebuild.transport.spool import transfer_deadline


MIB = 1024 * 1024
MAX_RESPONSE = 48 * MIB


@dataclass(frozen=True)
class Response:
    """Bounded bodies returned to one official source adapter."""

    url: str
    raw: bytes
    status: int
    headers: dict


class SourceFailure(ValueError):
    """An observed source failure that must be shown as a coverage gap."""


class AlternateAddressTimeout(SourceFailure):
    """A timed-out public request with another address advertised for the same TLS hostname."""


class PublicHTTPS(http.client.HTTPSConnection):
    """Pin TLS to a resolved public address while preserving hostname validation."""

    def __init__(self, *args, address_penalties=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.address_penalties = address_penalties if address_penalties is not None else {}
        self.endpoint = None
        self.alternative = False

    def connect(self):
        addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise ValueError('Nonpublic source address rejected')
        address = min(addresses, key=lambda item: (self.address_penalties.get((self.host, item[4][0]), 0),
                                                    item[0] != socket.AF_INET))
        self.endpoint = (self.host, address[4][0])
        self.alternative = any(item[4][0] != self.endpoint[1] for item in addresses)
        transport = socket.create_connection(address[4][:2], self.timeout)
        try:
            self.sock = self._context.wrap_socket(transport, server_hostname=self.host)
        except (OSError, ssl.SSLError):
            transport.close()
            raise


def read_bounded(response, limit, deadline, *, gzip_allowed=False):
    size = response.getheader('Content-Length')
    if size is not None and (not size.isascii() or not size.isdecimal() or len(size) > 18):
        raise SourceFailure('invalid_content_length')
    if size is not None and int(size) > limit:
        raise SourceFailure('response_byte_limit')
    encoding = response.getheader('Content-Encoding')
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if gzip_allowed and encoding == 'gzip' else None
    if encoding not in (None, 'identity') and decoder is None:
        raise SourceFailure('unsupported_content_encoding')
    body = bytearray()
    transferred = 0
    while True:
        if time.monotonic() >= deadline:
            raise SourceFailure('response_deadline')
        block = response.read1(min(65536, limit + 1 - transferred))
        if not block:
            break
        transferred += len(block)
        try:
            body.extend(decoder.decompress(block, limit + 1 - len(body)) if decoder else block)
        except zlib.error as error:
            raise SourceFailure('invalid_gzip_response') from error
        if len(body) > limit or transferred > limit:
            raise SourceFailure('response_byte_limit')
    if (response.length not in (None, 0) or size is not None and transferred != int(size)
            or decoder is not None and (not decoder.eof or decoder.unused_data)):
        raise SourceFailure('incomplete_response')
    return bytes(body)


def issuer_contexts(path, hosts, *, selected_only=False):
    """Load reviewed missing intermediates for named hosts without adding trust anchors."""
    if not 0 < path.stat().st_size <= 16384:
        raise ValueError('Invalid issuer configuration size')
    rules = json.loads(path.read_bytes())
    if not isinstance(rules, dict) or (not selected_only and set(rules) - set(hosts)):
        raise ValueError('TLS issuers must belong to configured source hosts')
    contexts = {}
    for host, rule in rules.items():
        if host not in hosts:
            continue
        name = rule.get('file')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+\.der', name):
            raise ValueError('Named issuer certificate file required')
        certificate = path.with_name(name)
        if not 0 < certificate.stat().st_size <= 8192:
            raise ValueError('Issuer certificate size outside bounds')
        raw = certificate.read_bytes()
        if digest(raw) != rule.get('sha256'):
            raise ValueError('Issuer certificate fingerprint differs from reviewed identity')
        pem = ssl.DER_cert_to_PEM_cert(raw)
        binary = shutil.which('openssl')
        if binary is None:
            raise ValueError('Existing certificate verifier required for issuer supplements')
        with tempfile.NamedTemporaryFile(suffix='.pem') as checked:
            checked.write(pem.encode())
            checked.flush()
            outcome = subprocess.run([binary, 'verify', checked.name], capture_output=True, timeout=5)
        if outcome.returncode:
            raise ValueError('Issuer certificate does not chain to the existing trust store')
        context = ssl.create_default_context()
        # The supplied certificate may complete the chain, but the normal system root must still validate it.
        context.verify_flags &= ~getattr(ssl, 'VERIFY_X509_PARTIAL_CHAIN', 0)
        context.load_verify_locations(cadata=pem)
        contexts[host] = context
    return contexts


def request(url, method, body, headers, limit, deadline, *, contexts, idle_timeout=8, address_penalties=None,
            gzip_allowed=False, session_cookie=None):
    """Make one bounded public HTTPS request; `session_cookie` keeps only Set-Cookie values with that prefix."""
    parsed = urlsplit(url)
    connection = PublicHTTPS(parsed.hostname, context=contexts.get(parsed.hostname), address_penalties=address_penalties,
                             timeout=min(idle_timeout, max(0.1, deadline - time.monotonic())))
    try:
        with transfer_deadline(connection, deadline) as remember:
            target = parsed.path + ('?' + parsed.query if parsed.query else '')
            connection.request(method, target, body=body, headers={
                'user-agent': 'Dentro-publicacao/1', 'accept-encoding': 'identity', 'accept': '*/*', **headers,
            })
            remember()
            response = connection.getresponse()
            result = {key.lower(): value for key, value in response.getheaders()}
            if session_cookie is not None:
                # Keep only the publisher's own session cookie; load balancer cookies are unrelated to it.
                cookies = [value for key, value in response.getheaders()
                           if key.lower() == 'set-cookie' and value.startswith(session_cookie)]
                result.pop('set-cookie', None)
                if len(cookies) == 1:
                    result['set-cookie'] = cookies[0]
            # A successful HEAD advertises the GET size but carries no representation body.
            raw = read_bounded(response, limit, deadline, gzip_allowed=gzip_allowed) if response.status == 200 and method != 'HEAD' else b''
            return Response(url, raw, response.status, result)
    except SourceFailure:
        raise
    except TimeoutError as error:
        if address_penalties is not None and connection.endpoint and connection.alternative:
            key = connection.endpoint
            address_penalties[key] = address_penalties.get(key, 0) + 1
            raise AlternateAddressTimeout('transport_TimeoutError') from error
        raise SourceFailure('transport_TimeoutError') from error
    except (HTTPException, OSError, ValueError) as error:
        raise SourceFailure('transport_' + type(error).__name__) from error
    finally:
        connection.close()

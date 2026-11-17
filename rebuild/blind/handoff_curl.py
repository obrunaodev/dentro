"""Optional verified system-curl I/O with public-address pinning and bounded output."""
from io import BytesIO
import ipaddress
import math
import re
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from rebuild.institutions.source import source_url


class _Response:
    def __init__(self, raw, header_bytes):
        if len(header_bytes) > 65536:
            raise ValueError('Curl response headers exceed limit')
        lines = header_bytes.decode('iso-8859-1').strip().splitlines()
        if not lines or not re.fullmatch(r'HTTP/[0-9.]+ [0-9]{3}(?: .*)?', lines[0]):
            raise ValueError('Curl HTTP status missing')
        self.status = int(lines[0].split()[1])
        self.headers = {}
        for line in lines[1:]:
            if ':' not in line:
                raise ValueError('Malformed curl response header')
            key, value = line.split(':', 1)
            key, value = key.lower(), value.strip()
            if key in self.headers and self.headers[key] != value:
                if key in ('location', 'content-type', 'content-encoding'):
                    raise ValueError('Conflicting curl response headers')
            self.headers[key] = value
        self.body, self.length, self.transport_bytes = BytesIO(raw), 0, len(raw)

    def getheader(self, name, default=None):
        return self.headers.get(name.lower(), default)

    def read1(self, count):
        return self.body.read(count)


def _bounded_process(arguments, deadline, max_bytes, error_path):
    with error_path.open('wb') as errors:
        process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=errors)
        try:
            raw = process.stdout.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError('Curl response byte limit exceeded')
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()) + 1)
            except subprocess.TimeoutExpired as error:
                raise TimeoutError('System curl deadline exceeded') from error
            if process.returncode == 63:
                raise ValueError('Curl response byte limit exceeded')
            if process.returncode == 28:
                raise TimeoutError('System curl source deadline exceeded')
            if process.returncode:
                with error_path.open('rb') as stream:
                    message = stream.read(300).decode('utf-8', errors='replace')
                raise OSError('System curl failed: ' + message.strip())
            return raw
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()


def curl_hop(url, deadline, *, max_bytes):
    """Request one verified HTTPS hop using system trust and a pinned public DNS result."""
    parsed = source_url(url)
    if (type(max_bytes) is not int or not 1 <= max_bytes <= 3 * 1024 * 1024
            or not isinstance(deadline, (float, int)) or not math.isfinite(deadline)):
        raise ValueError('Bounded curl deadline and response required')
    binary = shutil.which('curl')
    if binary is None:
        raise OSError('System curl is unavailable')
    host = parsed.hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError('Nonpublic source address rejected')
    selected = next((item for item in addresses if item[0] == socket.AF_INET), addresses[0])
    address = selected[4][0]
    pinned = '[' + address + ']' if selected[0] == socket.AF_INET6 else address
    remaining = min(30, deadline - time.monotonic())
    if remaining <= 0:
        raise TimeoutError('Curl source deadline exceeded')
    with tempfile.TemporaryDirectory(prefix='dentro-handoff-curl-') as scratch:
        headers, errors = Path(scratch) / 'headers', Path(scratch) / 'errors'
        # Disable user curlrc/proxies; one hop is returned before any redirect is authorized.
        arguments = [binary, '--disable', '--globoff', '--silent', '--show-error', '--noproxy', '*', '--proto', '=https',
                     '--resolve', host + ':443:' + pinned, '--max-time', str(remaining),
                     '--connect-timeout', str(min(10, remaining)), '--max-filesize', str(max_bytes),
                     '--header', 'Accept-Encoding: identity', '--user-agent', 'Dentro-handoff/1',
                     '--dump-header', str(headers), url]
        raw = _bounded_process(arguments, deadline, max_bytes, errors)
        with headers.open('rb') as stream:
            return _Response(raw, stream.read(65537))

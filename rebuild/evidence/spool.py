"""Hash bounded public PDF transfers into an unlinked owner-only temporary file."""

from contextlib import contextmanager
import hashlib
import http.client
from io import BytesIO
import socket
from tempfile import TemporaryFile
from threading import Timer
import time

MAX_PUBLIC_PDF_BYTES = 8 * 1024 * 1024
MAX_REVIEWED_PDF_BYTES = 20 * 1024 * 1024
CHUNK_BYTES = 64 * 1024


class ResponseLimit(ValueError):
    """Expose a definite byte limit without interpreting a partial body as acquired."""

    def __init__(self, limit, *, observed=None, advertised=None):
        super().__init__('Source response byte limit exceeded')
        self.limit, self.observed, self.advertised = limit, observed, advertised


class PdfSpool:
    """Own a verified complete PDF and its computed public content identity."""

    def __init__(self, file, size, content_digest):
        self._file, self.size, self.content_digest = file, size, content_digest

    def chunks(self, deadline):
        """Replay the owned payload in bounded chunks under an absolute upload deadline."""
        self._file.seek(0)
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError('Public PDF upload deadline exceeded')
            chunk = self._file.read(CHUNK_BYTES)
            if not chunk:
                break
            yield chunk

    def close(self):
        """Release the underlying transient file."""
        self._file.close()


def _advertised_length(response):
    raw = response.getheader('Content-Length')
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal() or len(raw) > 19:
        raise ValueError('Invalid PDF Content-Length')
    return int(raw)


def _consume(response, deadline, limit, sink):
    declared = _advertised_length(response)
    if declared is not None and declared > limit:
        raise ResponseLimit(limit, advertised=declared)
    if response.getheader('Content-Encoding') not in (None, 'identity'):
        raise ValueError('Encoded PDF response rejected')
    prefix, tail, hasher, size = b'', b'', hashlib.sha256(), 0
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError('PDF response deadline exceeded')
        chunk = response.read1(min(CHUNK_BYTES, limit + 1 - size))
        if time.monotonic() >= deadline:
            raise TimeoutError('PDF response deadline exceeded')
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise ResponseLimit(limit, observed=limit + 1, advertised=declared)
        if len(prefix) < 5:
            prefix = (prefix + chunk[:5])[:5]
        tail = (tail + chunk[-1024:])[-1024:]
        hasher.update(chunk)
        if sink is not None:
            sink.write(chunk)
    if response.length not in (None, 0) or declared is not None and declared != size:
        raise ValueError('Incomplete PDF response length')
    if prefix != b'%PDF-':
        raise ValueError('Attachment is not a PDF body')
    if b'%%EOF' not in tail:
        raise ValueError('Complete PDF envelope required')
    return size, hasher.hexdigest()


def verify_stream(response, deadline, limit, *, sink=None):
    """Read and hash one complete PDF in fixed-size chunks, with an optional owned sink."""
    if type(limit) is not int or not 1 <= limit <= MAX_REVIEWED_PDF_BYTES:
        raise ValueError('Bounded PDF transfer length required')
    return _consume(response, deadline, limit, sink)


def spool_pdf(response, deadline, limit):
    """Persist one complete stream transiently and transfer close ownership to the caller."""
    file = TemporaryFile(mode='w+b', prefix='dentro-public-pdf-')
    try:
        size, checksum = verify_stream(response, deadline, limit, sink=file)
    except BaseException:
        file.close()
        raise
    return PdfSpool(file, size, checksum)


def replay_spool(raw, deadline, limit):
    """Convert a bounded retained-byte replay into the same owned upload proof."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= limit:
        raise ValueError('Bounded retained PDF bytes required')

    class RetainedBytes(BytesIO):
        length = None

        def getheader(self, name):
            return str(len(raw)) if name == 'Content-Length' else None

    with RetainedBytes(raw) as response:
        return spool_pdf(response, deadline, limit)


@contextmanager
def transfer_deadline(connection, deadline):
    """Interrupt header or body trickle on one owned transfer socket at its deadline."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('PDF transfer deadline exceeded')
    owned = None

    def remember_socket():
        nonlocal owned
        owned = getattr(connection, 'sock', None)

    def interrupt():
        transport = getattr(connection, 'sock', None) or owned
        if transport is not None:
            try:
                transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    timer = Timer(remaining, interrupt)
    timer.daemon = True
    timer.start()
    try:
        yield remember_socket
    except (OSError, http.client.HTTPException) as error:
        if time.monotonic() >= deadline:
            raise TimeoutError('PDF transfer deadline exceeded') from error
        raise
    finally:
        timer.cancel()

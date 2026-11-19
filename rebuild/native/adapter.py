"""Produce bounded native-text candidates using the installed Poppler tools."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
from xml.etree import ElementTree

MAX_PDF_BYTES = 8 * 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_PAGES = 2000
MAX_WORDS = 100000
SECONDS = 30
NS = '{http://www.w3.org/1999/xhtml}'


class NativeExtractionError(ValueError):
    """A source, native tool or bounded output could not produce a candidate."""


def _stop(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired as error:
        # Keep a stuck tool in the extraction failure contract so the caller releases its lease.
        raise NativeExtractionError('Native tool cleanup exceeded its deadline') from error


def _run(command, deadline, output_limit, *, serial_omp=False):
    process = None
    streams = selectors.DefaultSelector()
    output, errors = bytearray(), bytearray()
    try:
        env = {'PATH': os.defpath, 'LC_ALL': 'C.UTF-8', 'TZ': 'UTC'}
        if serial_omp:
            env['OMP_THREAD_LIMIT'] = '1'
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True, env=env)
        for stream, buffer, limit in ((process.stdout, output, output_limit), (process.stderr, errors, 65536)):
            streams.register(stream, selectors.EVENT_READ, (buffer, limit))
        while streams.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NativeExtractionError('Native tool deadline exceeded')
            for key, _ in streams.select(remaining):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    streams.unregister(key.fileobj)
                    continue
                buffer, limit = key.data
                if len(buffer) + len(chunk) > limit:
                    raise NativeExtractionError('Native tool output limit exceeded')
                buffer.extend(chunk)
        if process.wait(timeout=max(0.001, deadline - time.monotonic())) != 0:
            raise NativeExtractionError('Native tool rejected the source')
        return bytes(output), bytes(errors)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeExtractionError('Native tool execution failed or timed out') from error
    finally:
        streams.close()
        if process is not None:
            try:
                _stop(process)
            finally:
                process.stdout.close()
                process.stderr.close()


def _tools(deadline):
    tools = {name: shutil.which(name) for name in ('pdfinfo', 'pdftotext')}
    if any(path is None for path in tools.values()):
        raise NativeExtractionError('Installed Poppler tools required')
    output, errors = _run([tools['pdftotext'], '-v'], deadline, 65536)
    version = re.search(rb'pdftotext version ([0-9]+\.[0-9]+\.[0-9]+)', output + errors)
    if version is None:
        raise NativeExtractionError('Unrecognized Poppler version output')
    return tools, version[1].decode('ascii')


def _page_count(path, tool, deadline):
    output, errors = _run([tool, str(path)], deadline, 65536)
    pages = re.findall(rb'(?m)^Pages:\s+([0-9]+)\s*$', output)
    if errors or len(pages) != 1 or not 1 <= int(pages[0]) <= MAX_PAGES:
        raise NativeExtractionError('PDF page count unresolved or outside bounds')
    return int(pages[0])


def _number(value):
    if value is None or not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?', value):
        raise NativeExtractionError('Invalid native page coordinate')
    number = float(value)
    if not math.isfinite(number) or abs(number) > 1000000:
        raise NativeExtractionError('Native page coordinate outside bounds')
    return number


def _words(raw):
    if b'<!ENTITY' in raw:
        raise NativeExtractionError('Native XML entities are unsupported')
    try:
        tree = ElementTree.fromstring(raw)
    except ElementTree.ParseError as error:
        raise NativeExtractionError('Malformed native XML output') from error
    pages = list(tree.iter(NS + 'page'))
    if len(pages) != 1:
        raise NativeExtractionError('Native output must contain the requested page only')
    width, height = [_number(pages[0].get(key)) for key in ('width', 'height')]
    if width <= 0 or height <= 0:
        raise NativeExtractionError('Positive native page dimensions required')
    words, issues = [], []
    for word in pages[0].iter(NS + 'word'):
        if len(words) >= MAX_WORDS:
            raise NativeExtractionError('Native word count limit exceeded')
        box = [_number(word.get(key)) for key in ('xMin', 'yMin', 'xMax', 'yMax')]
        if box[0] > box[2] or box[1] > box[3] or len(word):
            raise NativeExtractionError('Invalid native word bounds or markup')
        if not word.text or not word.text.strip():
            raise NativeExtractionError('Native word lacks text')
        if box[0] < 0 or box[1] < 0 or box[2] > width or box[3] > height:
            if not issues:
                issues.append({'code': 'word_bbox_outside_page'})
        words.append({'order': len(words), 'text': word.text, 'bbox': box})
    if not words:
        issues.append({'code': 'native_text_empty'})
    return width, height, words, issues


@dataclass(frozen=True)
class NativeDocument:
    """Open one verified PDF for a bounded sequence of independent page extractions."""

    path: Path
    text_tool: str
    document_sha256: str
    page_count: int
    version: str

    def extract(self, page, *, deadline):
        """Produce one original-page candidate using this document's cached metadata."""
        if type(page) is not int or not 1 <= page <= MAX_PAGES:
            raise NativeExtractionError('Bounded one-based page required')
        if page > self.page_count:
            raise NativeExtractionError('Requested page exceeds document page count')
        raw, errors = _run([self.text_tool, '-f', str(page), '-l', str(page),
                            '-bbox-layout', '-enc', 'UTF-8', str(self.path), '-'], deadline, MAX_XML_BYTES)
        if errors:
            raise NativeExtractionError('Poppler reported unresolved source warnings')
        width, height, words, issues = _words(raw)
        candidate = {'format_version': 1, 'document_sha256': self.document_sha256,
                     'page': page, 'page_count': self.page_count, 'width': width, 'height': height,
                     'units': 'pt', 'method': {'name': 'poppler-bbox-layout', 'version': self.version},
                     'words': words, 'issues': issues, 'state': 'unresolved' if issues else 'native_candidate'}
        if len(json.dumps(candidate, ensure_ascii=False, allow_nan=False).encode()) > MAX_XML_BYTES:
            raise NativeExtractionError('Native candidate JSON limit exceeded')
        return candidate


@contextmanager
def open_document(raw_pdf, *, deadline, max_pdf_bytes=MAX_PDF_BYTES):
    """Stage and inspect one immutable bounded document in private temporary storage."""
    if not isinstance(raw_pdf, bytes) or not 0 < len(raw_pdf) <= max_pdf_bytes:
        raise NativeExtractionError('Bounded PDF bytes required')
    if not raw_pdf.startswith(b'%PDF-') or b'%%EOF' not in raw_pdf[-1024:]:
        raise NativeExtractionError('Complete PDF envelope required')
    tools, version = _tools(deadline)
    with tempfile.TemporaryDirectory(prefix='dentro-native-') as folder:
        path = Path(folder) / 'source.pdf'
        path.write_bytes(raw_pdf)
        count = _page_count(path, tools['pdfinfo'], deadline)
        yield NativeDocument(path, tools['pdftotext'], hashlib.sha256(raw_pdf).hexdigest(), count, version)


def inspect_document(raw_pdf):
    """Inspect bounded PDF identity, page count and native tool version without acceptance."""
    with open_document(raw_pdf, deadline=time.monotonic() + SECONDS) as document:
        return {'document_sha256': document.document_sha256, 'page_count': document.page_count,
                'method': {'name': 'poppler-bbox-layout', 'version': document.version}}


def extract_page(raw_pdf, one_based_page):
    """Extract one bounded Poppler word/box candidate without accepting its facts."""
    if type(one_based_page) is not int or not 1 <= one_based_page <= MAX_PAGES:
        raise NativeExtractionError('Bounded one-based page required')
    deadline = time.monotonic() + SECONDS
    with open_document(raw_pdf, deadline=deadline) as document:
        return document.extract(one_based_page, deadline=deadline)

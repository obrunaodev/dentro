"""Extract bounded native private text without rendering or running PDF actions."""
import json
from pathlib import Path
import resource
import subprocess
import sys
from tempfile import TemporaryFile
import time

MAX_PAGES = 300
MAX_PAGE_BYTES = 20_000
MAX_TEXT_BYTES = 300_000
MAX_JSON_BYTES = 2 * MAX_TEXT_BYTES


class PdfIndexError(Exception):
    """A well-framed PDF exceeded the isolated extraction policy or failed to parse."""


def read_pages(source, deadline):
    """Return page-numbered private passages under explicit time and output limits."""
    source.seek(0)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Private extraction deadline exceeded')
    with TemporaryFile() as output:
        try:
            process = subprocess.run([sys.executable, '-I', str(Path(__file__).resolve())], stdin=source,
                                     stdout=output, stderr=subprocess.DEVNULL, env={}, timeout=remaining)
        except subprocess.TimeoutExpired:
            raise PdfIndexError from None
        if process.returncode != 0 or output.tell() > MAX_JSON_BYTES:
            raise PdfIndexError
        output.seek(0)
        pages = json.load(output)
    return [(number, text) for number, text in enumerate(pages, 1) if text]


def _extract():
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_JSON_BYTES,) * 2)
    from pypdf import PdfReader

    reader = PdfReader(sys.stdin.buffer, strict=True)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= MAX_PAGES:
        return 1
    pages, total = [], 0
    for page in reader.pages:
        text = page.extract_text().replace('\x00', '').strip()
        size = len(text.encode('utf-8'))
        total += size
        if size > MAX_PAGE_BYTES or total > MAX_TEXT_BYTES:
            return 1
        pages.append(text)
    json.dump(pages, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == '__main__':
    sys.exit(_extract())

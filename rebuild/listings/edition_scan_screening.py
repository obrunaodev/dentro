"""Screen image-bearing Diário pages for retrieval without granting publication authority."""

from collections import Counter
from functools import lru_cache
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace

from rebuild.core.text import normalized
from rebuild.core.encoding import canonical, digest
from rebuild.native.pdf_images import carries_page_content, image_inventory
from rebuild.listings.range_court_dates import _ocr_archive_page, _readable_ocr
from rebuild.transport.http import MIB, SourceFailure
from rebuild.transport.bodies import retain, retain_chunks
from rebuild.native.adapter import _run


HELD = 'edition_scan_body_unresolved'
DEFERRED = 'edition_scan_screening_deferred'


@lru_cache(maxsize=1)
def _runtime():
    from rebuild.native.ocr import inspect_ocr
    runtime = inspect_ocr()
    return digest(canonical(['range-image-screen-v1', 'por', 1800, 3, runtime['tool_versions'],
                             runtime['traineddata_manifest_sha256']]))


def _read_original(cache, key, directory):
    receipt = (cache / key).read_bytes()
    if receipt == b'unreadable':
        return None
    if not re.fullmatch(rb'[a-f0-9]{64}', receipt):
        raise ValueError('Invalid scan screening receipt')
    proof = receipt.decode()
    path = directory / proof
    if path.stat().st_size > 128 * 1024:
        raise ValueError('Oversized scan screening receipt')
    raw = path.read_bytes()
    if digest(raw) != proof:
        raise ValueError('Changed scan screening evidence')
    return raw.decode(), proof


def _recover(path, page, native, cache, key, until):
    with TemporaryDirectory(prefix='dentro-edition-screen-') as folder:
        # Poppler writes beside its input. Keep concurrent pages' rasters in separate scratch directories.
        local = Path(folder) / 'edition.pdf'
        local.symlink_to(path.resolve())
        tsv = _ocr_archive_page(local, page, shutil.which('pdftoppm'), shutil.which('tesseract'), until, tsv=True)
    try:
        text = _readable_ocr(tsv)
        extra = Counter(re.findall(r'[^\W\d_]{3,}', normalized(text))) - Counter(
            re.findall(r'[^\W\d_]{3,}', normalized(native[:100000])))
        # Recognizing the letterhead a second time says nothing about the printed body.
        if sum(extra.values()) < 24 or len(extra) < 12:
            raise SourceFailure('OCR reproduced too little beyond the native layer')
        value = retain(path.parent, text.encode()).encode()
    except SourceFailure:
        value = b'unreadable'
    retain_chunks(cache, key, (value,))
    return _read_original(cache, key, path.parent)


def _sizes(path, images, deadline):
    info = shutil.which('pdfinfo')
    if info is None:
        raise ValueError('Page geometry unavailable')
    raw, _ = _run([info, '-f', str(min(images)), '-l', str(max(images)), str(path)], deadline, 4 * MIB)
    return {int(n): (float(w), float(h)) for n, w, h in re.findall(
        rb'^Page\s+(\d+) size:\s+([\d.]+) x ([\d.]+) pts', raw, re.M)}


def screen(directory, checksum, pages, deadline, *, seconds=20, diagnostics=None):
    """Return per-page OCR discovery evidence or explicit unresolved states within one CPU budget."""
    if not re.fullmatch(r'[0-9a-f]{64}', checksum) or not pages or not 0 < seconds <= 60:
        raise ValueError('Expected retained edition pages and a bounded screening budget')
    result = {}
    until = min(deadline, monotonic() + seconds)
    document = SimpleNamespace(path=directory / checksum, page_count=len(pages))
    try:
        images = image_inventory(document, deadline=until, screening_diagnostics={} if diagnostics is None else diagnostics)
        if not images:
            return result
        sizes = _sizes(document.path, images, until)
    except (OSError, ValueError):
        return {page: {'reason': HELD} for page in range(1, len(pages) + 1)}
    cache = directory / '.edition-screen'
    for page, painted in images.items():
        try:
            # Use one small page receipt per immutable PDF, page and installed OCR policy.
            if page not in sizes:
                result[page] = {'reason': HELD}
                continue
            if not carries_page_content(*sizes[page], painted):
                continue
            cache.mkdir(mode=0o700, exist_ok=True)
            key = digest(canonical([checksum, page, _runtime()]))
            if (cache / key).exists():
                found = _read_original(cache, key, directory)
            elif monotonic() + 2 < until:
                found = _recover(document.path, page, pages[page - 1], cache, key, until)
            else:
                result[page] = {'reason': DEFERRED}
                continue
            result[page] = {'text': found[0], 'screening_text_sha256': found[1]} if found else {'reason': HELD}
        except (ImportError, OSError, ValueError):
            result[page] = {'reason': DEFERRED if monotonic() >= until else HELD}
    return result

"""Upgrade authorized archived PDFs without widening isolated publication boundaries."""
import gzip
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .pdf_text import ExtractionError, extract_pdf

EXTRACTION_VERSION = 2


def _read_cache(cache):
    if not cache.exists():
        return None
    with gzip.open(cache, 'rb') as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ExtractionError('Cached PDF text exceeded its size limit')
    result = json.loads(raw)
    if (not isinstance(result, dict) or result.get('status') not in ('extracted', 'extracted_partial', 'needs_ocr')
            or not isinstance(result.get('pages'), list) or any(not isinstance(page, dict)
                or type(page.get('page')) is not int or not isinstance(page.get('text'), str) for page in result['pages'])):
        raise ExtractionError('Invalid cached PDF text')
    return result


def _extract_archive(source, cache, digest):
    if source.stat().st_size > 25 * 1024 * 1024:
        raise ExtractionError('Archived PDF exceeded its size limit')
    body = source.read_bytes()
    if not body.startswith(b'%PDF-') or hashlib.sha256(body).hexdigest() != digest:
        raise ExtractionError('Archived PDF failed integrity verification')
    status, pages = extract_pdf(str(source))
    result = {'status': status, 'pages': pages}
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=cache.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(gzip.compress(json.dumps(result, ensure_ascii=False).encode()))
        os.replace(temporary, cache)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return result


def refresh_pdf_text(document, extract=False):
    """Upgrade authorized originals while retaining page subsets and immutable raw archives."""
    if not isinstance(document, dict) or type(extract) is not bool:
        raise ValueError('Invalid authorized PDF')
    if document.get('media_type') and document['media_type'].split(';', 1)[0] != 'application/pdf':
        return document
    if document.get('act_isolated') or document.get('act_sha256') or document.get('kind') == 'gazette_act':
        return document
    key = document.get('archive_key')
    if not isinstance(key, str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', key):
        return document
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(data / 'source-archive')))
    source, digest = root / key, key.split('/')[1]
    cache = data / 'pdf-text-cache' / (digest + f'-v{EXTRACTION_VERSION}.json.gz')
    result = _read_cache(cache)
    if extract and source.exists() and (result is None or result['status'] != 'extracted'):
        result = _extract_archive(source, cache, digest)
    if result is None:
        return document
    pages = result['pages']
    if document.get('kind') == 'gazette_page' and document.get('pages'):
        selected = {page['page'] for page in document['pages']}
        pages = [page for page in pages if page['page'] in selected]
    return {**document, 'pages': pages, 'status': result['status'], 'extraction_version': EXTRACTION_VERSION}

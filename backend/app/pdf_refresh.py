"""Upgrade authorized archived PDFs without widening isolated publication boundaries."""
import gzip
import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .pdf_text import ExtractionError, extract_pdf
from .pdf_cache import read_cache

EXTRACTION_VERSION = 3


def _read_cache(cache):
    if not cache.exists():
        return None
    result = read_cache(cache)
    if (not isinstance(result, dict) or result.get('status') not in ('extracted', 'extracted_partial', 'needs_ocr', 'quarantined', 'waiting_vision')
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
    if os.environ.get('DENTRO_PDF_LAYOUT') == '1':
        from .layout_text import extract_layout_pdf
        status, pages = extract_layout_pdf(str(source))
        pages = [{**page, 'layout': {'cache_key': f"{digest}-v1/{page['page']}.json.gz",
                  'tables': len(page['layout']['tables']), 'blocks': len(page['layout']['blocks']),
                  'page': page['layout']['page'], 'engine': page['layout']['engine'],
                  'version': page['layout']['version']}} for page in pages]
    else:
        status, pages = extract_pdf(str(source))
    result = {'status': status, 'pages': pages,
              'engine': 'docling' if os.environ.get('DENTRO_PDF_LAYOUT') == '1' else 'native_ocr'}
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


def refresh_pdf_text(document, extract=False, repo=None):
    """Upgrade authorized originals while retaining page subsets and immutable raw archives."""
    if not isinstance(document, dict) or type(extract) is not bool:
        raise ValueError('Invalid authorized PDF')
    if document.get('_publication_permission_withheld') is True:
        return document
    if document.get('media_type') and document['media_type'].split(';', 1)[0] != 'application/pdf':
        return document
    isolated = bool(document.get('act_isolated') or document.get('act_sha256') or document.get('kind') == 'gazette_act')
    key = document.get('archive_key')
    if not isinstance(key, str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', key):
        return document
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(data / 'source-archive')))
    source, digest = root / key, key.split('/')[1]
    if repo is not None:
        if 'sha256' in document and document['sha256'] != digest:
            raise ExtractionError('Document identity conflicts with its archive key')
        from .page_validation_readers import required_policy
        from .document_pipeline import stored_document
        # Disk caches are disposable; hold the policy read fence through canonical resolution.
        with repo.connection() as db:
            if required_policy(db, digest) is not None:
                return _refreshed_document(document, stored_document(repo, digest))
    if isolated:
        return document
    cache = data / 'pdf-text-cache' / (digest + f'-v{EXTRACTION_VERSION}.json.gz')
    if extract and source.exists():
        cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Different official URLs can archive identical bytes under distinct job keys.
        # Serialize by fingerprint so parallel workers cannot overwrite each other's page progress.
        with cache.with_suffix('.lock').open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = _read_cache(cache)
            upgrade_layout = os.environ.get('DENTRO_PDF_LAYOUT') == '1' and result is not None and result.get('engine') != 'docling'
            if result is None or result['status'] != 'extracted' or upgrade_layout:
                result = _extract_archive(source, cache, digest)
    else:
        result = _read_cache(cache)
    if result is None and repo is not None:
        from .document_pipeline import stored_document, write_document_cache
        cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with cache.with_suffix('.pipeline-lock').open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = _read_cache(cache)
            if result is None:
                result = stored_document(repo, digest)
                if result is not None:
                    write_document_cache(cache, result)
    if repo is not None:
        # Enrollment can advance while legacy disk I/O runs outside the database lock.
        with repo.connection() as db:
            if required_policy(db, digest) is not None:
                return _refreshed_document(document, stored_document(repo, digest))
    if result is None:
        return document
    return _refreshed_document(document, result)


def _refreshed_document(document, result):
    if document.get('act_isolated') or document.get('act_sha256') or document.get('kind') == 'gazette_act':
        current = {page['page']: page for page in result['pages']}
        original = document.get('pages', [])
        # Preserve existing scope; a current whole-page decision cannot authorize widening an act.
        pages = [{**page, 'validation': current[page['page']]['validation']} for page in original
                 if page['page'] in current and page['text'].strip()
                 and page['text'] in current[page['page']]['text']]
        return {**document, 'pages': pages, 'extraction_version': EXTRACTION_VERSION,
                'status': 'extracted' if pages and len(pages)==len(original) else 'extracted_partial',
                'validation': {**result['validation'], 'accepted_pages': len(pages), 'total_pages': len(original),
                               'unresolved_pages': [page['page'] for page in original
                                                    if page['page'] not in {accepted['page'] for accepted in pages}]}}
    # Layout enrichment must not hide readable native pages while later batches are pending.
    # A canonical progressive cache contains accepted evidence only. Legacy page
    # text must not reappear in chat or classification after its validation failed.
    combined = {} if result.get('engine') == 'progressive' else {
        page['page']: page for page in document.get('pages', [])}
    for page in result['pages']:
        if page['text'].strip() or page['page'] not in combined:
            combined[page['page']] = page
    pages = [combined[number] for number in sorted(combined)]
    if document.get('kind') == 'gazette_page' and document.get('pages'):
        selected = {page['page'] for page in document['pages']}
        pages = [page for page in pages if page['page'] in selected]
    return {**document, 'pages': pages, 'status': result['status'], 'extraction_version': EXTRACTION_VERSION,
            **({'validation': result['validation'], 'validation_policy': result['validation']['policy_version']}
               if 'validation' in result else {})}

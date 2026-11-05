"""Download owned public bytes without performing synchronous whole-document extraction."""
import hashlib
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit

from collectors.authority import configured_publisher_roots
from collectors.public_session import request_public
from collectors.sources import archive_response, PDF_LIMIT
from collectors.deadline_fetch import fetch
from .ingestion_fetch import begin_fetch, complete_fetch
from .ingestion_permissions import require_fetch_permission
from .ingestion_record_context import evidence_context
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import transaction
from .ingestion_http_control import reserve_publisher
from .job_queue import Acknowledged, JobQueue, verify_lease


def download_owned_resource(repo, job):
    """Fetch one current exact file grant and atomically retain its materialization handoff."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid owned resource download')
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive')))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    reserve = int(os.environ.get('DENTRO_DOWNLOAD_RESERVE_BYTES', str(2 * 1024 ** 3)))
    if reserve < 0:
        raise ValueError('Invalid download disk reserve')
    if shutil.disk_usage(root).free < reserve + PDF_LIMIT:
        JobQueue(repo).defer(job, 'archive_disk_reserve', 60)
        return Acknowledged('waiting_storage')
    with repo.connection() as db:
        row = db.execute('SELECT url FROM linked_resources WHERE resource_key=?', (job['payload']['resource_key'],)).fetchone()
    if row is None:
        raise ValueError('Missing resource download URL')
    reserve_publisher(row['url'])
    execution = begin_fetch(repo, job)
    context = _fetch_context(repo, job, execution['input']['url'])
    permission = {'roots': [root for root, _ in configured_publisher_roots(context['definition'])],
                  'exact': [execution['input']['url']]}
    body = request_public(context['definition'], execution['input']['url'], fetcher=fetch,
                          permission=permission, limit=PDF_LIMIT, timeout=20)
    document = _archive_download(body, execution['input']['url'])
    projection = None
    if document['media_type'] == 'text/html':
        from .ingestion_html import scoped_html_projection
        projection = scoped_html_projection(body, document['url'], context['definition']['config'].get('document', {}))
    return complete_fetch(repo, job, execution['id'], document, projection=projection,
                          policy_version=projection['policy_version'] if projection is not None else 1, permission_context=context)


def _fetch_context(repo, job, url):
    resource = job['payload']['resource_key']
    with repo.connection() as db:
        candidates = db.execute('''SELECT id,source_id,record_key,record_revision FROM ingestion_resource_grants
            WHERE resource_key=? AND active=1 ORDER BY id LIMIT 32''', (resource,)).fetchall()
    for candidate in candidates:
        try:
            context = evidence_context(repo, candidate['source_id'], candidate['record_key'], candidate['record_revision'])
            with transaction(repo) as db:
                context.update(grant_id=candidate['id'], permission_fence=capture_routes(db,
                    ['shared-resources', 'source:' + context['source_id']], 'v2'))
                require_fetch_permission(db, context, resource, url)
                verify_lease(db, job)
            return context
        except RouteChanged:
            continue
    from .ingestion_edition_acquisition import edition_download_context
    return edition_download_context(repo, job, url)


def _archive_download(body, url):
    if not isinstance(body, bytes) or not 1 <= len(body) <= PDF_LIMIT:
        raise ValueError('Downloaded resource exceeds its supported size boundary')
    if body.startswith(b'%PDF-'):
        if b'%%EOF' not in body[-16384:]:
            raise ValueError('Downloaded PDF is truncated')
        media = 'application/pdf'
    else:
        if urlsplit(url).path.casefold().endswith('.pdf'):
            raise ValueError('Expected a PDF but received another document type')
        beginning = body.lstrip()[:1024].lower()
        if not (beginning.startswith(b'<!doctype html') or b'<html' in beginning or beginning.startswith((b'<main', b'<article', b'<section'))):
            raise ValueError('Unsupported or disguised downloaded document')
        if len(body) > 10 * 1024 * 1024:
            raise ValueError('Downloaded HTML exceeds its supported size boundary')
        media = 'text/html'
    digest = hashlib.sha256(body).hexdigest()
    from collectors.html_encoding import encoding_evidence
    decoding = {'encoding_evidence': encoding_evidence(body)} if media == 'text/html' else {}
    return {**decoding, 'url': url, 'sha256': digest, 'archive_key': archive_response('ingestion_resource', body, digest),
            'media_type': media, 'bytes': len(body), 'http_evidence': dict(getattr(body, 'http_evidence', {})),
            'browser_evidence': dict(getattr(body, 'browser_evidence', {}))}

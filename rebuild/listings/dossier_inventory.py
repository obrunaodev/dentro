"""Acquire explicitly enumerated attachments from the current verified official event."""

import argparse
import json
from pathlib import Path
import time
from urllib.parse import parse_qsl, urlsplit

from psycopg.errors import LockNotAvailable

from rebuild.transport.spool import MAX_REVIEWED_PDF_BYTES, replay_spool
from rebuild.evidence.storage import MAX_PUBLIC_HTML_BYTES, StorageError
from rebuild.core.encoding import digest
from rebuild.listings import dossier_inventory_store as store, dossier_manifest
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import SourceFailure


BATCH = 5
IFMG_FILES = 'https://concursos.ifmg.edu.br/arquivo.php?file='
IFMG_BUCKET = 'https://s3.sa-east-1.amazonaws.com/cdn.concursos.ifmg.edu.br/'
SIGNATURE = ('X-Amz-Algorithm', 'X-Amz-Content-Sha256', 'X-Amz-Credential', 'X-Amz-Date', 'X-Amz-Expires',
             'X-Amz-Signature', 'X-Amz-SignedHeaders')


def _ibgp_redirect(source):
    route = urlsplit(source)
    path = route.query.removeprefix('file=')
    if (route.hostname == 'novo.ibgpconcursos.com.br' and route.path.startswith('/rest/concurso/download/edital/')
            and route.query == 'file=' + path and path.startswith('site/anexos/')):
        return dossier_manifest.IBGP_FILES + path
    return None


def _ifmg_signed(source, url):
    """IFMG answers a file link with a short-lived signed URL for the same object in its S3 bucket."""
    # The unsigned bucket URL answers 403, so the object path is pinned and only the signature may vary.
    route = urlsplit(url)
    return (source.startswith(IFMG_FILES) and url.startswith(IFMG_BUCKET)
            and route.path == urlsplit(IFMG_BUCKET).path + source.removeprefix(IFMG_FILES)
            and tuple(sorted(key for key, _ in parse_qsl(route.query, keep_blank_values=True))) == SIGNATURE)


class AttachmentFetch(OfficialFetch):
    """Authorize a single recorded row and its equivalent IBGP static or IFMG signed URL, if present."""

    def __init__(self, url, parent, directory, deadline, network):
        self.alternate = _ibgp_redirect(url)
        hosts = {urlsplit(item).hostname for item in (url,parent,self.alternate) if item}
        if url.startswith(IFMG_FILES):
            hosts.add(urlsplit(IFMG_BUCKET).hostname)
        super().__init__(parent, {'hosts': hosts}, directory, deadline, network=network)
        self.source = url
        self.seen.add(self.root)

    def _authorization(self, url, parent, method, body, headers):
        if ((url,parent) not in ((self.source,self.root),(self.alternate,self.source))
                and not (parent == self.source and _ifmg_signed(self.source, url))):
            raise SourceFailure('inventory_attachment_redirect_unverified')
        return super()._authorization(url, parent, method, body, headers)

    def _record(self, response, parent, method, *, cached=False):
        # Persist only the validated body in the object store. A 200 login/error page is not raw evidence.
        self.receipts.append({'url': response.url, 'parent': parent, 'status': response.status,
                              'bytes': len(response.raw), 'media': response.headers.get('content-type','')[:256]})
        return None


def _persist(response, form, storage, deadline):
    media = response.headers.get('content-type', '').partition(';')[0].strip().lower()
    content = response.raw
    checksum = digest(content)
    if form == 'html':
        if media != 'text/html' or len(content) > MAX_PUBLIC_HTML_BYTES:
            raise SourceFailure('inventory_attachment_media_or_size_unverified')
        if storage.ensure_html(content) != checksum:
            raise StorageError('Stored HTML digest mismatch')
    else:
        if media not in ('application/pdf','application/octet-stream'):
            raise SourceFailure('inventory_attachment_media_unverified')
        spool = replay_spool(content, deadline, MAX_REVIEWED_PDF_BYTES)
        try:
            storage.ensure_spooled(spool, deadline=deadline)
        finally:
            spool.close()
    return {'sha256': checksum, 'bytes': len(content), 'media': media, 'final_url': response.url}


def _download(item, directory, deadline, storage, network):
    _, _, _, entry, tries, parent = item
    url, form = entry['url'], entry['format']
    fetch = AttachmentFetch(url, parent['url'], directory, deadline, network)
    try:
        limit = MAX_PUBLIC_HTML_BYTES if form == 'html' else MAX_REVIEWED_PDF_BYTES
        response = fetch(url, parent=parent['url'], limit=limit)
        return 'acquired', {**_persist(response, form, storage, deadline),
                            'manifest': parent, 'receipts': fetch.receipts}
    except (OSError, ValueError, StorageError) as error:
        issue = str(error)[:240]
        retryable = (isinstance(error, (OSError, StorageError)) or issue.startswith(('transport_', 'http_5'))
                     or issue in ('incomplete_response', 'response_deadline', 'http_429', 'scope_budget_exhausted'))
        return ('pending' if retryable and tries < 2 else 'gap',
                {'issue': issue, 'manifest': parent, 'receipts': fetch.receipts})


def _collect_step(connection, scan, directory, deadline, storage, network):
    if scan.frontier:
        return dossier_manifest.manifest(scan.proof, scan.frontier[0], directory, deadline, network), []
    with connection.transaction():
        items = store.pending(connection, scan, limit=BATCH)
    results = []
    for item in items:
        if time.monotonic() >= deadline:
            break
        results.append((item, *_download(item, directory, deadline, storage, network)))
    return None, results


def run_one(connection, artifacts, storage, *, contest_id=None, reobserve=False, network=None):
    """Perform one leased inventory step, checkpointing a manifest page or a bounded download batch."""
    scan = store.claim(connection, contest_id=contest_id, reobserve=reobserve)
    if scan is None:
        return {'state': 'idle'}
    summary = {'contest_id': str(scan.job.contest_id), 'generation': scan.job.generation,
               'observation': scan.observation}
    directory = Path(artifacts) / 'dossier-inventory'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with connection.transaction():
            before = store.current(connection, scan)
        receipt, downloads = _collect_step(connection, scan, directory, time.monotonic() + 150, storage, network)
        with connection.transaction():
            if not store.fence(connection, scan, before):
                return {**summary, 'state': 'held'}
            if receipt is not None:
                store.save_manifest(connection, scan, receipt)
            for item, status, result in downloads:
                store.save_download(connection, scan, item, result, status)
            state = store.release(connection, scan)
    except (LockNotAvailable, SourceFailure, store.LostLease) as error:
        return {**summary, 'state': 'held', 'issue': str(error)[:240]}
    return {**summary, 'state': state, 'manifest_pages': int(receipt is not None),
            'download_attempts': len(downloads)}


def main():
    """Run one D03 step or poll for verified events in PostgreSQL."""
    from uuid import UUID

    from rebuild.listings import runner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--contest', type=UUID)
    parser.add_argument('--reobserve', action='store_true')
    parser.add_argument('--interval', type=int)
    args = parser.parse_args()
    if args.reobserve and (args.contest is None or args.interval is not None):
        parser.error('--reobserve requires --contest and runs once')
    if args.interval is not None and not 5 <= args.interval <= 300:
        parser.error('--interval must be between 5 and 300 seconds')
    storage = runner.configured_public_storage()
    while True:
        with runner.connect() as connection:
            print(json.dumps(run_one(connection,args.artifacts,storage,contest_id=args.contest,
                                     reobserve=args.reobserve)),flush=True)
        if args.interval is None:
            return
        time.sleep(args.interval)


if __name__ == '__main__':
    main()

"""Retain daily DOU pages and progress approved exact policies through C2, D1 and D2."""
import argparse
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import sys
import time

from psycopg import OperationalError
from pypdf.errors import PdfReadError

from rebuild.core.text import normalized
from rebuild.evidence.storage import PublicStorage, StorageError
from rebuild.evidence.store import promote
from rebuild.events.transport import fetch
from rebuild.extraction.queue import enroll
from rebuild.extraction.read import assemble
from rebuild.extraction.worker import work_one
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.inventory.qualifications import exact_issue
from rebuild.listings import daily_dou_store as intake, direct, routes, runner
from rebuild.listings.direct_authority import ADAPTER, validate_configuration, validate_receipt
from rebuild.listings.range_dou_pages import PUBLICATION_ID, _observation, _plan, capture_page
from rebuild.institutions.sync import boundary
from rebuild.publishers.authority import lock as authority_lock
from rebuild.publishers.publisher import extract_page, qualify, validate


@dataclass(frozen=True)
class QualifiedOpening:
    """Identify a current exact native checkpoint for later opening and role review."""
    run_id: str
    origin_id: str
    source: str
    listing: str
    publication: str
    publication_day: date
    publication_id: str
    pdf_sha256: str


def _capture(connection, job, work, fetcher):
    payload = intake.checkpoint(connection, job)
    groups, gaps = _plan(payload, job['day'], [job['publication_id']], (work / 'bodies').resolve())
    if gaps or len(groups) != 1:
        raise ValueError('Exact daily DOU listing replay failed')
    ((edition, page), ((row, listing_digest),)), = groups.items()
    receipt, text = capture_page(job['day'], edition, page, time.monotonic() + 60, fetcher)
    observation = _observation(row, listing_digest, normalized(text))
    if observation['title_match'] != 'unique':
        raise ValueError('Printed DOU page does not establish a unique listed title')
    raw = receipt['raw']
    attachment = {'edition': edition, 'page': page, 'observation': observation, 'text_sha256': digest(text.encode()),
                  'receipt': {key: value for key, value in receipt.items() if key != 'raw'}}
    stamp = datetime.fromisoformat(attachment['receipt']['retrieved_at'])
    if stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp):
        raise ValueError('UTC DOU transport timestamp required')
    intake.checkpoint(connection, job)
    return attachment, raw


def _approved_source(policy, publication, attachment, checksum, raw):
    if type(policy) is not dict or type(policy.get('reader')) is not dict:
        raise ValueError('An approved exact DOU publisher policy is required')
    reader = policy['reader']
    config = {'adapter': ADAPTER, 'revision': 1, 'pages': [reader.get('source_url')],
              'direct': {'qualification_id': '0' * 64, 'policy': policy}}
    validate_configuration(config)
    rel = policy['relationship']
    asserted = reader.get('required_text')
    institution_name = re.sub(r' \([A-Z][A-Z0-9-]{1,15}\)$', '', policy['institution']['name'])
    issuers = [normalized(part) for part in publication.get('issuer', '').split('/')]
    if (not isinstance(asserted, list) or not asserted or not isinstance(asserted[0], str)
            or normalized(asserted[0]) != normalized(publication['title'])
            or normalized(institution_name) != normalized(reader['issuing_authority'])
            or issuers.count(normalized(reader['issuing_authority'])) != 1
            or (reader['publication_date'], reader['section'], reader['page'], reader['page_digest'])
               != (publication['date'], '3', attachment['page'], checksum)
            or (rel['publisher_key'], reader['gazette_name'])
               != ('diario-oficial-da-uniao', 'Diário Oficial da União')):
        raise ValueError('Reviewed issuer, heading, date, locator or digest differs from the captured DOU publication')
    if not isinstance(rel.get('authority_evidence'), dict):
        raise ValueError('Bounded publisher authority evidence is required')
    validate_receipt(attachment['receipt'], config['direct'], raw)
    text = extract_page(raw)
    validate(policy, raw, text)
    return text


def approve(connection, storage, publication_id, policy, reviewer, reason):
    """Record explicit operator approval of an exact previously captured official PDF."""
    boundary(connection)
    if (not isinstance(publication_id, str) or not PUBLICATION_ID.fullmatch(publication_id)
            or any(not isinstance(field, str) or not 1 <= len(field.strip()) <= 500 for field in (reviewer, reason))):
        raise ValueError('Official publication ID, reviewer and review reason required')
    approval = {'policy': policy, 'reviewer': reviewer.strip(), 'reason': reason.strip()}
    row = connection.execute('''SELECT state,publication,attachment,document_digest
        FROM public.dentro_iaia_daily_dou_intake WHERE publication_id=%s AND conflict_at IS NULL''',
        (publication_id,)).fetchone()
    if row is None or row[0] not in ('captured', 'approved', 'qualified'):
        raise ValueError('Unambiguous captured DOU candidate required')
    _, publication, attachment, checksum = row
    _approved_source(policy, publication, attachment, checksum, _read_capture(storage, attachment, checksum))
    return intake.approve(connection, publication_id, checksum, approval)


def _current_qualification(connection, job, policy, raw, text):
    issuer, rel, reader = (policy[key] for key in ('institution', 'relationship', 'reader'))
    with connection.transaction():
        if intake.current_lease(connection, job) is None:
            raise ValueError('Daily DOU approval lease changed')
        authority_lock(connection, policy, write=True)
        # Existing authority can be reused when its current directory membership is still exact.
        selected = exact_issue(connection, policy, {issuer['directory_scope_key']: {'state': 'observed'}},
                               {issuer['institution_id']})
        if selected['reader_state'] == 'verified':
            return selected['qualification_id']
        overlap = connection.execute('''SELECT 1 FROM public.dentro_iaia_publisher_relationship
            WHERE institution_id=%s AND publisher_key=%s AND directory_scope_key=%s AND directory_native_id=%s
              AND effective_from<=%s AND (effective_until IS NULL OR effective_until>=%s) LIMIT 1''',
            (issuer['institution_id'], rel['publisher_key'], issuer['directory_scope_key'], issuer['directory_native_id'],
             reader['publication_date'], reader['publication_date'])).fetchone()
        if overlap is not None:
            raise ValueError('Current exact publisher authority requires independent adjudication')
        return qualify(connection, policy, raw, text)['qualification_id']


def _read_capture(storage, attachment, checksum):
    if not isinstance(storage, PublicStorage) or attachment['storage_bucket'] != storage.bucket:
        raise ValueError('Captured DOU PDF belongs to a different public evidence namespace')
    raw = storage.read(checksum)
    if raw is None:
        raise StorageError('Captured DOU PDF is missing from public evidence storage')
    return raw


def _certify(connection, job, storage):
    intake.checkpoint(connection, job)
    checksum = job['checksum']
    raw = _read_capture(storage, job['attachment'], checksum)
    policy = job['approval']['policy']
    text = _approved_source(policy, job['publication'], job['attachment'], checksum, raw)
    qualification_id = _current_qualification(connection, job, policy, raw, text)
    return _native_checkpoint(connection, job, storage, raw, policy, qualification_id)


def _native_checkpoint(connection, job, storage, raw, policy, qualification_id):
    reader, rel = policy['reader'], policy['relationship']
    url, scope, day = reader['source_url'], rel['act_scope'], reader['publication_date']
    source, listing = 'dou-daily', job['publication_id']
    inputs = {'adapter': ADAPTER, 'revision': 1, 'pages': [url],
              'direct': {'qualification_id': qualification_id, 'policy': policy}}
    route = {'authority_url': rel['publisher_url'], 'scope': scope, 'link_text': scope,
             'effective_from': day, 'effective_until': day, 'adapter': ADAPTER}
    generation = routes.register(connection, source, listing, route, inputs)
    receipt = {**job['attachment']['receipt'], 'raw': raw, 'daily_dou': {
        'publication_id': listing, 'run_id': job['run_id'], 'root': job['root'],
        'checkpoint_attempt': job['attempt'], 'checkpoint_sha256': job['checkpoint_sha256'],
        **job['attachment']['observation']}}

    def replay(request, allowed, deadline, *, max_bytes):
        if request != url or allowed != [url] or len(raw) > max_bytes or deadline < time.monotonic():
            raise ValueError('Retained DOU PDF transfer exceeded its exact source boundary')
        return receipt

    direct.run(connection, source, listing, inputs, route_generation=generation, fetcher=replay)
    item = direct.material(inputs)
    publication, item_sha, checksum = item['publication_id'], digest(canonical(item)), job['checksum']
    promote(connection, storage, source, listing, publication, item_sha)
    run = enroll(connection, storage, source, listing, publication, item_sha, checksum)['run_id']
    work_one(connection, storage, run, page=1)
    native = assemble(connection, run, limit=1)
    if native['page_count'] != 1 or native['status'] != 'native_evidence':
        raise ValueError('DOU native checkpoint is unavailable or needs independent repair')
    origin = digest(canonical([source, listing, publication, item_sha, url, checksum]))
    return QualifiedOpening(run, origin, source, listing, publication, job['day'], listing, checksum)


def run_one(connection, work, storage, *, fetcher=fetch):
    """Discover one settled observation and progress at most one leased intake candidate."""
    boundary(connection)
    if not isinstance(work, Path) or not isinstance(storage, PublicStorage) or not callable(fetcher):
        raise ValueError('Retained crawler evidence directory and PDF transport required')
    discovered = intake.discover(connection)
    job = intake.claim(connection)
    if job is None:
        return {'state': 'idle', 'discovery': discovered}
    result = {'publication_id': job['publication_id'], 'discovery': discovered}
    try:
        if job['state'] == 'discovered':
            attachment, raw = _capture(connection, job, work, fetcher)
            if storage.ensure(raw)['content_digest'] != attachment['receipt']['sha256']:
                raise StorageError('Captured DOU PDF storage returned a different digest')
            state = intake.finish(connection, job, attachment={**attachment, 'storage_bucket': storage.bucket})
            return dict(result, state=state)
        qualified = _certify(connection, job, storage)
        intake.checkpoint(connection, job)
    except (OSError, ValueError, StorageError, PdfReadError) as error:
        state = intake.finish(connection, job, error=str(error)[:500])
        return dict(result, state=state, reason=str(error)[:500])
    state = intake.finish(connection, job, qualified=qualified)
    return dict(result, state=state, **(asdict(qualified) if state == 'qualified' else {}))


def _worker(args):
    storage = runner.configured_public_storage()
    delay = args.interval
    while True:
        try:
            with runner.connect() as connection:
                result = run_one(connection, args.work, storage)
        except (OperationalError, OSError) as error:
            if args.interval is None:
                raise
            delay = min(delay * 2, 300)
            print(json.dumps({'state': 'worker_error', 'error': type(error).__name__, 'retry_seconds': delay}),
                  file=sys.stderr, flush=True)
        else:
            print(json.dumps(result, default=str, sort_keys=True), flush=True)
            if args.interval is None:
                return
            delay = args.interval
        time.sleep(delay)


def main():
    """Run the bounded worker or explicitly approve one captured exact issue."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    worker = commands.add_parser('run')
    worker.add_argument('--work', required=True, type=Path)
    worker.add_argument('--interval', type=int)
    approval = commands.add_parser('approve')
    approval.add_argument('--publication', required=True)
    approval.add_argument('--policy', required=True, type=Path)
    approval.add_argument('--reviewer', required=True)
    approval.add_argument('--reason', required=True)
    args = parser.parse_args()
    if args.command == 'run':
        if args.interval is not None and not 5 <= args.interval <= 300:
            parser.error('Polling interval must be between 5 and 300 seconds')
        return _worker(args)
    if not 0 < args.policy.stat().st_size <= 120000:
        parser.error('A bounded exact publisher policy is required')
    with runner.connect() as connection:
        state = approve(connection, runner.configured_public_storage(), args.publication,
                        decode(args.policy.read_bytes()), args.reviewer, args.reason)
    print(json.dumps({'state': state, 'publication_id': args.publication}))


if __name__ == '__main__':
    main()

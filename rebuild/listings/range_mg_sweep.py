"""Acquire every numbered SEPLAG candidate's public gallery in bounded PostgreSQL slices."""
import argparse
from datetime import date
from functools import partial
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from rebuild.core.text import normalized
from rebuild.core.encoding import canonical, digest
from rebuild.listings import date_range, range_store
from rebuild.listings.range_active_index import PUBLIC_NOTICE, _mg_archive, _mg_candidate_list, _status
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.range_handoff import _body
from rebuild.transport.http import MIB, Response, SourceFailure, issuer_contexts
from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.range_mg_gallery import _form, read_gallery
from rebuild.listings.range_members import TRANSIENT, transient_members
from rebuild.institutions.sync import connect
from rebuild.institutions.sync import boundary


ROOT_ID = 'mg-active-recruitment'
MAX_GALLERIES = 366
REFERENCE_ATTEMPTS = 4
REDIRECTS = frozenset({301, 302, 303, 307, 308})


def _result(task, window, state, requests, **content):
    root, url, _, day = task
    return {'root': root, 'root_url': url, 'adapter': 'portal', 'day': day.isoformat(), 'state': state,
            'window': [value.isoformat() for value in window], 'requests': requests,
            'editions': [], 'publications': [], 'official_acts': [], **content}


def _observe_roster(task, window, directory, cache, deadline, *, contexts):
    _, url, profile, _ = task
    fetch = OfficialFetch(url, profile, directory, deadline, cache=cache, contexts=contexts)
    try:
        archive = _mg_archive(url, fetch, profile)
        gaps, scope = [], profile['institution_scope']
        candidates = _mg_candidate_list(archive, scope, window[1].year, gaps)
        if not 1 <= len(candidates) <= MAX_GALLERIES:
            raise SourceFailure('active_mg_gallery_roster_count_unverified')
    except (ValueError, OSError) as error:
        return _result(task, window, 'blocked', fetch.receipts, gaps=[{'url': url, 'reason': str(error)[:240]}])
    reference = None
    for _, candidate in candidates[:REFERENCE_ATTEMPTS]:
        try:
            response = fetch(candidate, parent=archive.url, timeout=8)
            if response.url == candidate:
                _form(response)
                reference = {'url': response.url, 'sha256': digest(response.raw)}
                break
        except (ValueError, OSError):
            continue
    gaps.extend([{'reason': 'active_index_unlisted_contests_unqualified', 'url': archive.url},
                 {'reason': 'active_index_other_authorities_and_powers_unqualified', 'url': url}])
    if reference is None:
        gaps.append({'reason': 'active_mg_gallery_reference_unavailable', 'url': archive.url})
    roster = {'url': archive.url, 'sha256': digest(archive.raw), 'candidates': [list(item) for item in candidates],
              'reference': reference}
    return _result(task, window, 'partial', fetch.receipts, gallery_roster=roster, gaps=gaps)


def _response(directory, receipt):
    raw = _body(directory, receipt['sha256'], 3 * MIB)
    if len(raw) != receipt['bytes']:
        raise SourceFailure('active_mg_gallery_body_size_mismatch')
    return Response(receipt['url'], raw, 200, {})


def _replay_roster(requests, directory, hosts):
    captures = iter(requests)

    def fetch(url, *, parent=None):
        row = next(captures, {})
        if (row.get('url'), row.get('parent')) != (url, parent):
            raise SourceFailure('active_mg_gallery_roster_edge_mismatch')
        for _ in range(4):
            if row.get('method') != 'GET' or urlsplit(row['url']).hostname not in hosts:
                break
            if row.get('status') == 200:
                return _response(directory, row)
            if row.get('status') not in REDIRECTS:
                break
            child = next(captures, {})
            if child.get('parent') != row['url']:
                break
            row = child
        raise SourceFailure('active_mg_gallery_roster_edge_unverified')

    return fetch


def _gallery_tasks(root, roster, window, directory, receipt, requests):
    metadata, url, profile = root
    scope = profile['institution_scope']
    archive = _mg_archive(url, _replay_roster(requests, directory, profile['hosts']), profile)
    candidates = _mg_candidate_list(archive, scope, window[1].year, [])
    if (not 1 <= len(candidates) <= MAX_GALLERIES or [list(item) for item in candidates] != roster['candidates']
            or (archive.url, digest(archive.raw)) != (roster['url'], roster['sha256'])):
        raise SourceFailure('active_mg_gallery_roster_changed')
    grouped = {}
    for title, gallery in candidates:
        grouped.setdefault(gallery, []).append(title)
    tasks = []
    for gallery, titles in grouped.items():
        candidate = {'url': gallery, 'titles': titles, 'roster_receipt': receipt, 'archive_url': archive.url,
                     'archive_sha256': roster['sha256'], 'institution_scope': scope}
        key = 'mg-gallery-' + digest(canonical([metadata['id'], gallery]))
        tasks.append(({**metadata, 'id': key, 'kind': 'institution_portal'}, url,
                      {'adapter': 'portal', 'hosts': profile['hosts'], 'gallery': candidate}))
    return tasks


class _GalleryFetch:
    def __init__(self, official, directory, requests, archive, reference):
        self.official, self.directory = official, directory.resolve()
        # The caller replays the exact parent archive from the official directory before opening this gallery.
        official.seen.add(archive)
        if reference:
            official.seen.add(reference.url)
        self.retained = {}
        for row in requests:
            if row['method'] == 'GET' and row['status'] in (200, 500):
                key = row['url'], row['parent']
                if key in self.retained and row['sha256'] != self.retained[key]['sha256']:
                    raise SourceFailure('active_mg_gallery_retained_edge_conflict')
                self.retained[key] = row
        self.receipts = official.receipts

    def __call__(self, url, *, parent=None, limit=3 * MIB):
        row = self.retained.get((url, parent))
        if row is None:
            return self.official(url, parent=parent, limit=limit, timeout=8)
        self.receipts.append(row)
        if row['status'] == 500:
            raise SourceFailure('http_500')
        response = _response(self.directory, row)
        if len(response.raw) > limit:
            raise SourceFailure('active_mg_gallery_retained_body_limit')
        self.official.seen.add(url)
        return response


def _observe_gallery(task, window, directory, cache, deadline, *, contexts, first_requests, reference, prior_requests):
    root, url, profile, _ = task
    candidate = profile['gallery']
    official = OfficialFetch(url, profile, directory, deadline, cache=cache, contexts=contexts)
    try:
        fetch = _GalleryFetch(official, directory, [*first_requests, *prior_requests.get(root['id'], ())],
                              candidate['archive_url'], reference)
    except SourceFailure as error:
        return _result(task, window, 'blocked', official.receipts,
                       gaps=[{'reason': str(error), 'url': candidate['url']}])
    observed = read_gallery(fetch, candidate['url'], candidate['institution_scope'], candidate['archive_url'], reference)
    state = ('partial' if observed['pages'] else 'blocked') if observed['gaps'] else 'checked'
    leads = [dict(row, kind='gallery_document_lead') for row in observed['attachments']
             if PUBLICATION.search(normalized(row['title']))]
    return _result(task, window, state, fetch.receipts, gallery=_gallery_material(candidate, observed),
                   gaps=observed['gaps'], publications=leads)


def _gallery_material(candidate, observed):
    status = _status({'attachments': observed['attachments'], 'pagination': bool(observed['gaps'])})
    return {**candidate, 'pages': observed['pages'], 'attachments': observed['attachments'], 'closure_check': status,
            'current_activity': 'unverified', 'edital_years': sorted(
                {int(PUBLIC_NOTICE.fullmatch(title)[3]) for title in map(normalized, candidate['titles'])})}


def _reference(roster, requests, directory):
    expected = roster['reference']
    if expected is None:
        return None
    captures = [row for row in requests if (row['url'], row['sha256']) == (expected['url'], expected['sha256'])
                and row['status'] == 200 and row['parent'] == roster['url']]
    if len(captures) != 1 or expected['url'] not in {url for _, url in roster['candidates']}:
        raise SourceFailure('active_mg_gallery_reference_unverified')
    response = _response(directory, captures[0])
    _form(response)
    return response


def _replay_gallery(candidate, requests, directory, reference):
    captures = iter(requests)

    def fetch(url, *, parent=None, limit=3 * MIB):
        row = next(captures, {})
        if (row.get('url'), row.get('parent'), row.get('method')) != (url, parent, 'GET'):
            raise SourceFailure('active_mg_gallery_replay_edge_mismatch')
        if row['status'] == 500:
            raise SourceFailure('http_500')
        if row['status'] != 200 or not 0 < row['bytes'] <= limit:
            raise SourceFailure('active_mg_gallery_replay_response_unverified')
        return _response(directory, row)

    observed = read_gallery(fetch, candidate['url'], candidate['institution_scope'], candidate['archive_url'], reference)
    if observed['gaps'] or next(captures, None) is not None:
        raise SourceFailure('active_mg_gallery_replay_incomplete')
    return _gallery_material(candidate, observed)


def verify_gallery_receipt(result, directory, *, root, roster_checkpoint):
    """Replay one completed gallery's exact authority chain, pager and document leads."""
    if (result.get('state') != 'checked' or result.get('gaps') or result.get('official_acts')
            or root[0]['id'] != ROOT_ID or root[2].get('active_index_family') != 'mg'):
        raise SourceFailure('active_mg_gallery_replay_scope_unverified')
    directory = directory.resolve()
    _, input_digest, receipt, source = roster_checkpoint
    metadata, url, profile = root
    expected = digest(canonical([metadata, url, profile, result['window'][0]]))
    if (input_digest != expected or digest(canonical(source)) != receipt
            or source['root'] != metadata or source['root_url'] != url
            or source['window'] != result['window'] or result['day'] != result['window'][0]):
        raise SourceFailure('active_mg_gallery_replay_roster_mismatch')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    roster = source['gallery_roster']
    tasks = _gallery_tasks(root, roster, window, directory, receipt, source['requests'])
    candidates = [plan['gallery'] for entry, target, plan in tasks
                  if (entry, target) == (result['root'], result['root_url'])]
    if len(candidates) != 1:
        raise SourceFailure('active_mg_gallery_replay_candidate_unverified')
    reference = _reference(roster, source['requests'], directory)
    gallery = _replay_gallery(candidates[0], result['requests'], directory, reference)
    if gallery != result['gallery']:
        raise SourceFailure('active_mg_gallery_replay_material_mismatch')
    return gallery


def _sweep(connection, root, window, work, observation, contexts, max_tasks, deadline, retry_gaps, exports):
    roster_observation = 'mg-gallery-roster-v1-' + observation
    roster_identity = date_range.run_identity([root], window, roster_observation)
    roster_export, gallery_export = exports or (f'checkpoints-{roster_identity[:32]}.jsonl', 'checkpoints.jsonl')
    retry = transient_members(connection, [root], window, roster_observation)
    saved = range_store.previous(connection, roster_identity, ROOT_ID, window[0])
    if retry_gaps and saved is not None and saved[0] == 1 and saved[3]['state'] == 'blocked':
        retry.add(ROOT_ID)
    roster_result = date_range.run(connection, [root], window, roster_observation, work, max_tasks=1,
                                   seconds=min(45, deadline - time.monotonic()), retry_gaps=bool(retry),
                                   observer=partial(_observe_roster, contexts=contexts), export_name=roster_export)
    saved = range_store.previous(connection, roster_result['run_id'], ROOT_ID, window[0])
    summary = {'roster_run_id': roster_result['run_id'], 'roster_checkpoint_file': roster_export}
    if saved is None:
        return dict(summary, state='pending')
    _, _, receipt, result = saved
    roster = result.get('gallery_roster')
    if roster is None:
        pending = transient_members(connection, [root], window, roster_observation)
        if retry_gaps and saved[0] == 1 and result['state'] == 'blocked':
            pending = True
        return dict(summary, state='pending' if pending else 'blocked', gaps=result['gaps'])
    summary['scope_gaps'] = result['gaps']
    return _advance_galleries(connection, root, window, work, observation, contexts, max_tasks, deadline,
                              roster, receipt, result['requests'], summary, retry_gaps, gallery_export)


def _advance_galleries(connection, root, window, work, observation, contexts, max_tasks, deadline,
                       roster, receipt, requests, summary, retry_gaps, export_name):
    directory = (work / 'bodies').resolve()
    try:
        tasks = _gallery_tasks(root, roster, window, directory, receipt, requests)
        reference = _reference(roster, requests, directory)
    except (ValueError, FileNotFoundError) as error:
        return dict(summary, state='blocked', gaps=[{'reason': str(error)[:240], 'url': roster['url']}])
    gallery_observation = 'mg-gallery-v1-' + observation + '-' + receipt
    identity = date_range.run_identity(tasks, window, gallery_observation)
    prior, _ = _gallery_retries(connection, tasks, identity, window[0], retry_gaps)
    first = [row for row in requests if row['parent'] == roster['url'] and row['status'] in (200, 500)]
    report = date_range.run(connection, tasks, window, gallery_observation, work,
                            max_tasks=max_tasks, seconds=deadline - time.monotonic(),
                            retry_gaps=bool(prior), retry_roots=prior.keys(),
                            reader_parents={child['id']: (summary['roster_run_id'], root[0]['id'])
                                            for child, _, _ in tasks},
                            observer=partial(_observe_gallery, contexts=contexts, first_requests=first,
                                             reference=reference, prior_requests=prior), export_name=export_name)
    pending, transient = _gallery_retries(connection, tasks, identity, window[0], retry_gaps)
    states = report['states']
    state = ('pending' if states.get('pending') or pending else
             'partial' if states.get('partial') or states.get('blocked') else 'complete')
    return {**summary, **report, 'state': state, 'transient_retries_pending': transient, 'retries_pending': len(pending),
            'listed_candidates': len(roster['candidates']), 'gallery_checkpoint_file': export_name}


def _gallery_retries(connection, tasks, identity, day, retry_gaps):
    prior, transient = {}, 0
    for metadata, _, _ in tasks:
        key = metadata['id']
        saved = range_store.previous(connection, identity, key, day)
        if not saved or saved[0] != 1 or saved[3]['state'] not in ('partial', 'blocked'):
            continue
        temporary = any(gap['reason'] in TRANSIENT for gap in saved[3]['gaps'])
        transient += temporary
        if retry_gaps or temporary:
            prior[key] = saved[3]['requests']
    return prior, transient


def advance(connection, root, window, work, observation, *, max_tasks, seconds, contexts=None, retry_gaps=False,
            claim_token=None):
    """Checkpoint the approved MG publisher roster and resume a bounded slice of its galleries."""
    boundary(connection)
    if (root[0]['id'] != ROOT_ID or root[2].get('active_index_family') != 'mg'
            or not 0 <= (window[1] - window[0]).days <= 365
            or not isinstance(work, Path) or not re.fullmatch('[A-Za-z0-9_.-]{1,64}', observation)
            or type(max_tasks) is not int or not 1 <= max_tasks <= MAX_GALLERIES
            or type(seconds) is not int or not 1 <= seconds <= 1800 or type(retry_gaps) is not bool
            or claim_token is not None and (not isinstance(claim_token, str)
                                             or not re.fullmatch('[a-f0-9]{32}', claim_token))):
        raise ValueError('Bounded SEPLAG gallery sweep inputs required')
    # Daily leases own independent exports. The command-line workflow keeps its existing filenames.
    exports = tuple(f'checkpoints-{digest(canonical([lane, claim_token]))[:32]}.jsonl'
                    for lane in ('mg-gallery-roster', 'mg-gallery')) if claim_token else None
    key = date_range.run_identity([root], window, 'mg-gallery-lock-v1-' + observation)
    locked, = connection.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,723106))', (key,)).fetchone()
    if not locked:
        return {'state': 'busy'}
    try:
        return _sweep(connection, root, window, work.resolve(), observation, contexts, max_tasks,
                      time.monotonic() + seconds, retry_gaps, exports)
    finally:
        connection.execute('SELECT pg_advisory_unlock(hashtextextended(%s,723106))', (key,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roots', type=Path, required=True)
    parser.add_argument('--profiles', type=Path, default=Path(__file__).with_name('range_sources.json'))
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--observation', required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--max-tasks', type=int, default=12)
    parser.add_argument('--seconds', type=int, default=95)
    parser.add_argument('--tls-issuers', type=Path)
    parser.add_argument('--retry-gaps', action='store_true', help='Grant one additional attempt to incomplete galleries')
    args = parser.parse_args()
    root, = date_range.roots_and_profiles(args.roots, args.profiles, [ROOT_ID])
    contexts = issuer_contexts(args.tls_issuers, set(root[2]['hosts'])) if args.tls_issuers else None
    with connect() as connection:
        result = advance(connection, root, (args.start, args.end), args.work, args.observation,
                         max_tasks=args.max_tasks, seconds=args.seconds, contexts=contexts,
                         retry_gaps=args.retry_gaps)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()

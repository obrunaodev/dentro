"""Advance one namespace-scoped hierarchy page with a source-wide finite frontier."""
import hashlib
import json
from urllib.parse import urldefrag
from urllib.error import URLError

from .archive import read_public_archive
from .banks import public_url
from .html_encoding import ArchivedHtmlBody, encoding_evidence
from .protocols import parse_html, permitted_listing


def validate_frontier(source, cursor):
    """Replay every bounded incoming edge before allowing the child HTTP request."""
    state = cursor.get('hierarchy')
    if state is None:
        return {'frontier': [{'url': source['url'], 'ancestors': []}], 'visited': [], 'gaps': [], 'pages': 0}
    if (not isinstance(state, dict) or set(state) != {'frontier', 'visited', 'gaps', 'pages'}
            or not isinstance(state['frontier'], list) or len(state['frontier']) > 200
            or not isinstance(state['visited'], list) or len(state['visited']) > 200
            or not isinstance(state['gaps'], list) or len(state['gaps']) > 200
            or type(state['pages']) is not int or not 0 <= state['pages'] <= 100):
        raise ValueError('Invalid institutional hierarchy frontier')
    if not state['frontier']:
        raise ValueError('Institutional hierarchy traversal is already checkpointed')
    if any(not isinstance(url, str) or not public_url(url) or len(url) > 16384 for url in state['visited']):
        raise ValueError('Invalid institutional hierarchy visited page')
    for item in state['frontier']:
        if (not isinstance(item, dict) or set(item) != {'url', 'ancestors'}
                or not public_url(item['url']) or not permitted_listing(source, item['url'])
                or not isinstance(item['ancestors'], list) or len(item['ancestors']) > 3):
            raise ValueError('Invalid institutional hierarchy edge')
    current = state['frontier'][0]
    expected = source['url']
    for proof in current['ancestors']:
        if (not isinstance(proof, dict) or not {'url', 'requested_url', 'sha256', 'archive_key', 'record_key', 'target', 'encoding_evidence'} <= proof.keys()
                or proof['requested_url'] != expected or not permitted_listing(source, proof['url'])):
            raise ValueError('Institutional hierarchy ancestor chain changed')
        _, body = read_public_archive(proof['archive_key'], proof['sha256'], 5 * 1024 * 1024)
        body = ArchivedHtmlBody(body, proof['encoding_evidence'])
        rows, _ = parse_html(body, source, proof['url'])
        matches = [row for row in rows if row['record_key'] == proof['record_key']
                   and row['record_type'] == 'navigation' and row['url'] == proof['target']]
        if len(matches) != 1:
            raise ValueError('Institutional hierarchy edge is absent from retained parent')
        expected = proof['target']
    if current['url'] != expected:
        raise ValueError('Institutional hierarchy target has no complete parent chain')
    return state


def collect_hierarchy_page(source, result, cursor):
    """Return one archived page and its remaining frontier without declaring site exhaustion."""
    from .sources import _listing_page, archive_response
    state = validate_frontier(source, cursor)
    current, rest = state['frontier'][0], state['frontier'][1:]
    if state['pages'] >= 100:
        return _unresolved_branch(result, cursor, {**state, 'pages': 99}, current, [], 'hierarchy_budget_exhausted')
    requested = {**cursor, 'next_url': current['url']}
    try:
        url, body, rows, metadata = _listing_page(source, requested)
    except (OSError, URLError, ValueError) as error:
        if not current['ancestors']:
            raise
        return _unresolved_branch(result, cursor, state, current, rest, type(error).__name__)
    observed = metadata['observed_url']
    digest = hashlib.sha256(body).hexdigest()
    archive = archive_response(source['id'], body, digest)
    visited = list(dict.fromkeys([*state['visited'], urldefrag(url)[0], urldefrag(observed)[0]]))
    gaps = list(state['gaps'])
    if urldefrag(observed)[0] in state['visited']:
        gaps.append({'url': observed, 'reason': 'hierarchy_duplicate_or_cycle'})
        metadata['hierarchy_receipt']['duplicate_observed_page'] = True
        rows = []
    if metadata.get('hierarchy_error'):
        gaps.append({'url': observed, 'reason': metadata['hierarchy_error']})
    receipt = {'url': observed, 'requested_url': url, 'sha256': digest, 'archive_key': archive,
        'page': cursor['page'], 'raw_rows': metadata['raw_rows'], 'unresolved_rows': metadata['unresolved_rows'],
        'exhaustion': 'unknown', 'hierarchy_receipt': metadata['hierarchy_receipt'],
        'hierarchy_ancestors': current['ancestors'], 'observations': len(rows)}
    for name in ('http_evidence', 'browser_evidence'):
        if hasattr(body, name):
            receipt[name] = getattr(body, name)
    receipt['encoding_evidence'] = encoding_evidence(body)
    ancestors = current['ancestors']
    for row in rows:
        row.update(source_definition={key: value for key, value in source.items() if key != 'research_context'},
                   research_context=source.get('research_context', {}), geography=source['geography'],
                   jurisdiction_hint=source['jurisdiction'], listing_evidence={
                       **{key: receipt[key] for key in ('url', 'requested_url', 'sha256', 'archive_key', 'encoding_evidence')},
                       'hierarchy_ancestors': ancestors, 'page': cursor['page']})
        for name in ('http_evidence', 'browser_evidence'):
            if name in receipt:
                row['listing_evidence'][name] = dict(receipt[name])
        if row['record_type'] != 'navigation':
            continue
        target = urldefrag(row['url'])[0]
        if target in visited or any(item['url'] == target for item in rest):
            gaps.append({'url': target, 'reason': 'hierarchy_duplicate_or_cycle'})
        elif len(ancestors) >= 3 or len(rest) >= 200 or state['pages'] + 1 >= 100:
            gaps.append({'url': target, 'reason': 'hierarchy_budget_exhausted'})
        else:
            parent = {key: receipt[key] for key in ('url', 'requested_url', 'sha256', 'archive_key', 'encoding_evidence')}
            parent.update(record_key=row['record_key'], target=row['url'])
            rest.append({'url': target, 'ancestors': [*ancestors, parent]})
    gaps.extend({'url': proof['url'], 'reason': proof['reason']}
                for proof in metadata['hierarchy_receipt']['rows'] if 'reason' in proof)
    if len(gaps) > 200:
        gaps = [*gaps[:199], {'url': observed, 'reason': 'hierarchy_budget_exhausted',
                             'unretained_gap_count': len(gaps) - 199}]
        rest = []
    state = {'frontier': rest, 'visited': visited, 'gaps': gaps, 'pages': state['pages'] + 1}
    if len(json.dumps(state, ensure_ascii=False).encode()) > 512 * 1024:
        state = {'frontier': [], 'visited': visited, 'pages': state['pages'],
            'gaps': [{'url': observed, 'reason': 'hierarchy_budget_exhausted',
                      'unretained_frontier_count': len(rest), 'unretained_gap_count': len(gaps)}]}
        rest, gaps = [], state['gaps']
    following = {**cursor, 'page': cursor['page'] + 1, 'hierarchy': state}
    following.pop('next_url', None)
    blocked = None if rest else _terminal_reason(gaps)
    result.update(url=url, sha256=digest, archive_key=archive, search_batch={'pages': [receipt],
        'pages_processed': 1, 'next_cursor': following, 'listing_complete': False,
        'start_date': cursor['start_date'], 'end_date': cursor['end_date'], 'failure': None,
        'blocked': blocked, 'hierarchy_gaps': gaps, 'listing_checked_at': result['checked_at']})
    return rows


def _unresolved_branch(result, cursor, state, current, rest, boundary):
    reason = 'hierarchy_budget_exhausted' if boundary == 'hierarchy_budget_exhausted' else 'hierarchy_branch_unreadable'
    gaps = [*state['gaps'], {'url': current['url'], 'reason': reason, 'boundary': boundary}]
    if state['pages'] >= 100:
        raise ValueError('Institutional hierarchy traversal exceeds its global budget')
    if len(gaps) > 200:
        gaps = [*gaps[:199], {'url': current['url'], 'reason': 'hierarchy_budget_exhausted',
                             'unretained_gap_count': len(gaps) - 199}]
        rest = []
    following = {**cursor, 'page': cursor['page'] + 1, 'hierarchy': {
        'frontier': rest, 'visited': state['visited'], 'gaps': gaps, 'pages': state['pages'] + 1}}
    result['search_batch'] = {'pages': [], 'pages_processed': 1, 'next_cursor': following,
        'listing_complete': False, 'failure': None, 'blocked': None if rest else _terminal_reason(gaps),
        'hierarchy_gaps': gaps, 'start_date': cursor['start_date'], 'end_date': cursor['end_date'],
        'listing_checked_at': result['checked_at']}
    return []


def _terminal_reason(gaps):
    if any(gap['reason'] == 'hierarchy_budget_exhausted' for gap in gaps):
        return 'hierarchy_budget_exhausted'
    return 'hierarchy_branches_incomplete' if gaps else 'hierarchy_exhaustion_unproven'

"""Read current official native evidence without granting reviewed act membership."""
import argparse
from dataclasses import asdict, dataclass
import json

from rebuild.evidence.source import _resolve_metadata_locked, _verify_first_origin
from rebuild.extraction.queue import _context, _identity, _policy, StaleWork
from rebuild.extraction.validation import cache_key, decide
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import connect
from rebuild.institutions.sync import boundary
from rebuild.listings.store import StalePage
from rebuild.catalog.act_assembly import MAX_PAGES, MAX_TEXT_BYTES, MAX_WORDS, NativeSource


_MAX_NATIVE_JSON = 2 * 1024 * 1024


@dataclass(frozen=True)
class _NativeWindow:
    context: dict
    source: NativeSource
    provenance: dict
    pages: range
    checkpoints: dict
    reasons: dict


def _current_version(connection, context):
    if _policy(connection) != context['policy_revision']:
        raise StaleWork('Native run uses a superseded policy')
    try:
        version = _resolve_metadata_locked(connection, context['source_key'], context['listing_key'],
                                           context['publication_id'], context['item_digest'])
    except StalePage as error:
        raise StaleWork('Native run source is no longer current') from error
    if (version.scan_id, version.generation) != (context['scan_id'], context['route_generation']):
        raise StaleWork('Native run uses an older acquired observation')
    return version


def _origin(connection, version, origin_id, content_digest):
    row = connection.execute('''SELECT source_key,listing_key,publication_id,item_digest,source_url,final_url,
        content_digest,receipt_scan_id,receipt_page,route_generation,acquired_at
        FROM public.dentro_iaia_public_document_origin WHERE origin_id=%s''', (origin_id,)).fetchone()
    identity = (version.source, version.listing, version.publication, version.item_digest)
    if (row is None or row[:4] != identity or row[6] != content_digest
            or origin_id != digest(canonical([*identity, row[4], content_digest]))):
        raise ValueError('The D1 origin does not belong to this native run')
    current = [attachment for attachment in version.attachments
               if (attachment.source_url, attachment.content_digest) == (row[4], content_digest)]
    if len(current) != 1:
        raise StaleWork('The D1 origin has no exact current acquired receipt')
    attachment = current[0]
    expected = (*identity, attachment.source_url, attachment.final_url, content_digest,
                version.scan_id, attachment.receipt_page, version.generation, attachment.acquired_at)
    if row != expected:
        # D1 keeps the first verified receipt even when a new authorized scan reacquires the same bytes.
        _verify_first_origin(connection, version, row)
    names = ('source_url', 'final_url', 'document_digest', 'scan_id', 'receipt_page', 'generation', 'acquired_at')
    first = dict(zip(names, (*row[4:10], row[10].isoformat())))
    active = dict(zip(names, (*expected[4:10], attachment.acquired_at.isoformat())))
    binding = digest(canonical([origin_id, version.binding_digest, active]))
    return binding, {'listing_key': version.listing, 'publication_id': version.publication,
                     'material_digest': version.item_digest, 'first_receipt': first, 'current_receipt': active}


def _checkpoint_rows(connection, run_id, first, last):
    rows = connection.execute('''SELECT w.page,w.state,w.decision_id,d.candidate_id,d.policy_revision,d.decision,
        c.cache_key,c.content_digest,c.page,c.region,c.method_name,c.method_version,c.configuration_digest,
        CASE WHEN jsonb_typeof(c.candidate->'words')='array' THEN jsonb_array_length(c.candidate->'words') END
        FROM public.dentro_iaia_native_page_work w
        LEFT JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
        LEFT JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id
        WHERE w.run_id=%s AND w.page BETWEEN %s AND %s ORDER BY w.page''', (run_id,first,last)).fetchall()
    return {row[0]:row for row in rows}


def _checkpoint_reason(row, context):
    if row is None:
        return 'native_page_missing'
    page,state,decision_id,candidate_id,revision,decision,key,body,number,region,method,version,config,count = row
    if state != 'done':
        return 'native_page_' + (state if state != 'pending' else 'awaiting_work')
    expected = (context['content_digest'], page, 'full-page', context['method_name'],
                context['method_version'], context['configuration_digest'])
    if (revision != context['policy_revision'] or (body,number,region,method,version,config) != expected
            or key != cache_key(body,page,method,version,config)
            or decision_id != digest(canonical([candidate_id,revision])) or type(decision) is not dict):
        return 'native_checkpoint_mismatch'
    if decision.get('state') != 'native_evidence':
        return 'native_page_unresolved'
    if type(count) is not int or count < 1:
        return 'native_checkpoint_mismatch'
    return None


def _bounded_payloads(connection, accepted):
    if not accepted or sum(row[13] for row in accepted) > MAX_WORDS:
        return {}
    ids = [row[3] for row in accepted]
    size, = connection.execute('''SELECT sum(octet_length(candidate::text))
        FROM public.dentro_iaia_native_candidate WHERE candidate_id=ANY(%s::char(64)[])''', (ids,)).fetchone()
    if size is None or size > _MAX_NATIVE_JSON:
        return {}
    return dict(connection.execute('''SELECT candidate_id,candidate FROM public.dentro_iaia_native_candidate
        WHERE candidate_id=ANY(%s::char(64)[])''', (ids,)).fetchall())


def _project_pages(pages, checkpoints, reasons, payloads, context):
    result = []
    for page in pages:
        row = checkpoints.get(page)
        reason = reasons[page]
        if reason is None:
            candidate_id, decision = row[3], row[5]
            payload = payloads.get(candidate_id)
            if payload is None:
                reason = 'native_window_budget'
            elif digest(canonical(payload)) != candidate_id or decide(payload, context, page) != decision:
                reason = 'native_checkpoint_mismatch'
            else:
                result.append({'page': page, 'state': 'native_evidence', 'candidate_id': candidate_id,
                               'decision_id': row[2], 'decision_digest': digest(canonical(decision)),
                               'width': payload['width'], 'height': payload['height'],
                               'units': 'pt', 'reading_order': 'tool_order_only', 'words': payload['words']})
        if reason is not None:
            result.append({'page': page, 'state': 'pending', 'reason': reason})
    if sum(len(word['text'].encode()) for page in result for word in page.get('words', ())) > MAX_TEXT_BYTES:
        return [{'page': page['page'], 'state': 'pending', 'reason': 'native_window_budget'}
                if page['state'] == 'native_evidence' else page for page in result]
    return result


def _native_window_locked(connection, run_id, origin_id, first_page, limit):
    _identity(run_id)
    _identity(origin_id)
    if type(first_page) is not int or not 1 <= first_page <= 2000 or type(limit) is not int or not 1 <= limit <= MAX_PAGES:
        raise ValueError('A bounded first PDF page and window size are required')
    context = _context(connection, run_id)
    version = _current_version(connection, context)
    receipt, provenance = _origin(connection, version, origin_id, context['content_digest'])
    if first_page > context['page_count']:
        raise ValueError('First page lies outside the original PDF')
    last = min(first_page + limit - 1, context['page_count'])
    pages = range(first_page, last + 1)
    checkpoints = _checkpoint_rows(connection, run_id, first_page, last)
    reasons = {page: _checkpoint_reason(checkpoints.get(page), context) for page in pages}
    source = NativeSource(version.source, origin_id, receipt, context['content_digest'], run_id)
    return _NativeWindow(context, source, provenance, pages, checkpoints, reasons)


def read_native_window(connection, run_id, origin_id, *, first_page=1, limit=MAX_PAGES):
    """Read a bounded snapshot of accepted words and their current official receipt, with act membership pending."""
    boundary(connection)
    with connection.transaction():
        # A reader that waits for a policy writer must see the newly committed revision.
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        window = _native_window_locked(connection, run_id, origin_id, first_page, limit)
        payloads = _bounded_payloads(connection, [window.checkpoints[page] for page in window.pages
                                                  if window.reasons[page] is None])
    # Hash and validate the bounded immutable snapshot after releasing authority locks.
    result = _project_pages(window.pages, window.checkpoints, window.reasons, payloads, window.context)
    return {'source': asdict(window.source), 'provenance': window.provenance,
            'native_policy_revision': window.context['policy_revision'],
            'page_count': window.context['page_count'], 'pages': result,
            'next_page': window.pages.stop if window.pages.stop <= window.context['page_count'] else None,
            'act_membership': 'pending_review', 'read_time_evidence': True, 'fact_approval': False}


def main():
    """Expose the read-only evidence window for an exact native run and D1 origin."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('read',))
    parser.add_argument('--run', required=True)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--first-page', type=int, default=1)
    parser.add_argument('--limit', type=int, default=MAX_PAGES)
    args = parser.parse_args()
    with connect() as connection:
        value = read_native_window(connection, args.run, args.origin, first_page=args.first_page, limit=args.limit)
    print(json.dumps(value, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()

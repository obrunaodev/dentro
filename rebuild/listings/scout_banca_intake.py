"""Associate fresh scout referrals with exact signed catalog openings."""
from time import monotonic
import re

from psycopg.types.json import Jsonb

from rebuild.catalog.notice_parent import resolve_reviewed_parent
from rebuild.events.act_snapshots import _lock
from rebuild.institutions.source import digest
from rebuild.listings.dossier_event_authority import opening_act
from rebuild.listings.scout_opening_admission import admit
from rebuild.listings.range_http import retain
from rebuild.listings.source_url_registry import _beneficiary_scope, record_banca_binding


# Only the monitoring tag's correlation IDs vary per request. Every other byte,
# including the tag URL, other attributes and edital markup, remains significant.
_MONITOR_IDS = re.compile(rb'(<script\b(?=[^<>]*\bsrc="[^"<>]*/ruxitagentjs_[^"<>]+")'
                          rb'[^<>]*\bdata-dtconfig=")([^"<>]+)(")', re.I)


def _without_request_ids(raw):
    return _MONITOR_IDS.sub(lambda match: match[1] + re.sub(
        rb'(?:(?<=\|)|^)(rid=RID_|rpid=)-?\d+(?=\||$)', rb'\g<1>', match[2]
    ) + match[3], raw)


def _retained_opening(work, checksum):
    if not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('Invalid retained opening digest')
    path = (work / checksum).resolve()
    if not path.is_relative_to(work.resolve()) or not 0 < path.stat().st_size <= 3 * 1024 * 1024:
        raise ValueError('Invalid retained opening evidence')
    return path.read_bytes()


def _known_routes(db, scope, event, edital):
    return db.execute("""SELECT DISTINCT evidence->>'contest_id', evidence->>'opening_sha256'
        FROM public.dentro_iaia_official_source_history
        WHERE scope=%s AND kind='banca' AND url=%s AND evidence->>'opening_url'=%s
        ORDER BY 1,2 LIMIT 2""", (scope, event, edital)).fetchall()


def _reviewed_capture(work, raw, routes, checksum):
    if work is None or len(routes) != 1:
        return checksum
    saved = routes[0][1]
    try:
        prior = _retained_opening(work, saved)
    except (OSError, ValueError):
        return checksum
    if (digest(prior) == saved and raw.lstrip().startswith(b'<') and prior.lstrip().startswith(b'<')
            and _without_request_ids(raw) == _without_request_ids(prior)):
        return saved
    return checksum


def bind_referral(db, scope, day, referral, fetch, *, work=None, reference=None, opening_executor=None, guard=None):
    """Register a verified event only for the signed opening with the same URL and verified document."""
    if (referral.get('status') != 'evidence_ready' or not referral.get('official_chain')
            or not (referral.get('edital_sha256') or referral.get('candidate_sha256'))):
        return {'status': 'held', 'reason': 'organizer_evidence_required'}
    edital, event = referral['edital_url'], referral['candidate']
    try:
        expected = referral.get('edital_sha256')
        if work is not None and expected is not None:
            raw = _retained_opening(work, expected)
        else:
            body = fetch(edital, monotonic() + 12)
            if body.url != edital or body.status != 200 or not body.raw:
                return {'status': 'held', 'reason': 'opening_source_unavailable'}
            raw = body.raw
        checksum = digest(raw)
    except (OSError, ValueError):
        return {'status': 'held', 'reason': 'opening_source_unavailable'}
    if expected is not None and expected != checksum:
        return {'status': 'held', 'reason': 'opening_source_changed'}
    parent = resolve_reviewed_parent(db, edital, checksum)
    if parent.get('reason') == 'opening_not_bound':
        reviewed = _reviewed_capture(work, raw, _known_routes(db, scope, event, edital), checksum)
        if reviewed != checksum:
            checksum = reviewed
            parent = resolve_reviewed_parent(db, edital, checksum)
    if parent.get('reason') == 'opening_not_bound' and reference is not None and work is not None:
        retain(work, raw)
        admission = admit(db, scope, day, reference, referral, raw, checksum, work=work)
        if admission['status'] == 'held':
            return admission
        parent = resolve_reviewed_parent(db, edital, checksum)
    if not parent.get('opening_identity'):
        return {'status': 'held', 'reason': parent.get('reason', 'signed_opening_required')}
    contest = parent['contest_id']
    with db.transaction():
        _lock(db, contest)
        if guard is not None:
            guard(contest)
        # The current revision must still identify the exact beneficiary and opening.
        row = db.execute("""SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=%s ORDER BY revision DESC LIMIT 1""", (contest,)).fetchone()
        if row is None:
            return {'status': 'held', 'reason': 'signed_opening_required'}
        snapshot, = row
        opening = opening_act(snapshot)
        if (_beneficiary_scope(snapshot['beneficiary']) != scope or opening is None
                or opening['identity'] != parent['opening_identity'] or opening['source']['url'] != edital
                or opening['source']['document_digest'] != checksum):
            return {'status': 'held', 'reason': 'opening_scope_or_identity_changed'}
        if (contest, checksum) in _known_routes(db, scope, event, edital):
            if opening_executor is None:
                return {'status': 'linked', 'contest_id': contest}
            existing = db.execute("""SELECT DISTINCT evidence->'opening_executor'
                FROM public.dentro_iaia_official_source_history
                WHERE scope=%s AND kind='banca' AND url=%s AND evidence->>'contest_id'=%s
                  AND evidence->>'opening_url'=%s AND evidence->>'opening_sha256'=%s
                  AND evidence ? 'opening_executor'""", (scope, event, contest, edital, checksum)).fetchall()
            if existing == [(opening_executor,)]:
                return {'status': 'linked', 'contest_id': contest}
            if existing:
                return {'status': 'held', 'reason': 'signed_executor_conflict'}
        record_banca_binding(db, scope, day, contest, checksum, referral, opening_executor=opening_executor)
        return {'status': 'linked', 'contest_id': contest}


def advance(db, table, work, verify, fetch):
    """Reverify one live receipt per daily slice and record scoped handoff outcomes."""
    day, = db.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
    job = db.execute(f"""SELECT scope,day,reference_url,outcome FROM (
          SELECT DISTINCT ON (scope) scope,day,reference_url,outcome FROM {table}
          WHERE kind='banca' AND outcome->>'status'='evidence_ready'
          ORDER BY scope,day DESC
        ) latest WHERE COALESCE(outcome->>'catalog_checked_on','')<>%s
        AND (NOT outcome ? 'catalog_bindings'
             OR outcome->'catalog_bindings' @> %s)
        ORDER BY day,scope LIMIT 1""", (day.isoformat(), Jsonb([{'status': 'held'}]))).fetchone()
    if job is None:
        return None
    scope, original_day, reference, prior = job
    current = verify(reference, work)
    candidates = [current, *current.get('other_referrals', [])] if current['status'] == 'evidence_ready' else []
    bindings = [{'candidate': ref['candidate'], 'edital_url': ref['edital_url'],
                 **bind_referral(db, scope, day, ref, fetch, work=work, reference=reference)} for ref in candidates]
    if not bindings:
        bindings = [{'status': 'held', 'reason': current['reason']}]
    result = {**prior, 'catalog_checked_on': day.isoformat(), 'catalog_bindings': bindings}
    changed = db.execute(f"""UPDATE {table} SET outcome=%s
        WHERE scope=%s AND kind='banca' AND day=%s AND outcome=%s""",
        (Jsonb(result), scope, original_day, Jsonb(prior))).rowcount
    return {'scope': scope, 'status': 'processed' if changed else 'receipt_changed', 'bindings': bindings}

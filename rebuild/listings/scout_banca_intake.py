"""Associate fresh scout referrals with exact signed catalog openings."""
from time import monotonic
import re

from psycopg.types.json import Jsonb

from rebuild.catalog.notice_parent import resolve_reviewed_parent
from rebuild.events.act_snapshots import _lock
from rebuild.institutions.source import digest
from rebuild.listings.dossier_event_authority import opening_act
from rebuild.listings.source_url_registry import _beneficiary_scope, _record


def bind_referral(db, scope, day, referral, fetch, *, work=None):
    """Register a verified event only for the signed opening with the same URL and bytes."""
    if (referral.get('status') != 'evidence_ready' or not referral.get('official_chain')
            or not (referral.get('edital_sha256') or referral.get('candidate_sha256'))):
        return {'status': 'held', 'reason': 'organizer_evidence_required'}
    edital, event = referral['edital_url'], referral['candidate']
    try:
        expected = referral.get('edital_sha256')
        if work is not None and expected is not None:
            # Gazette HTML can change its request metadata between consecutive reads.
            if not re.fullmatch('[a-f0-9]{64}', expected):
                raise ValueError('Invalid retained opening digest')
            path = (work / expected).resolve()
            if not path.is_relative_to(work.resolve()) or not 0 < path.stat().st_size <= 3 * 1024 * 1024:
                raise ValueError('Invalid retained opening evidence')
            checksum = digest(path.read_bytes())
        else:
            body = fetch(edital, monotonic() + 12)
            if body.url != edital or body.status != 200 or not body.raw:
                return {'status': 'held', 'reason': 'opening_source_unavailable'}
            checksum = digest(body.raw)
    except (OSError, ValueError):
        return {'status': 'held', 'reason': 'opening_source_unavailable'}
    if expected is not None and expected != checksum:
        return {'status': 'held', 'reason': 'opening_source_changed'}
    parent = resolve_reviewed_parent(db, edital, checksum)
    if not parent.get('opening_identity'):
        return {'status': 'held', 'reason': parent.get('reason', 'signed_opening_required')}
    contest = parent['contest_id']
    with db.transaction():
        _lock(db, contest)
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
        proof = {'contest_id': contest, 'opening_url': edital, 'opening_sha256': checksum,
                 'official_chain': referral['official_chain'],
                 'organizer_evidence_sha256': referral.get('candidate_sha256') or referral['edital_sha256']}
        _record(db, [scope], 'banca', contest + ':' + digest(event.encode()), day, event, proof)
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
                 **bind_referral(db, scope, day, ref, fetch, work=work)} for ref in candidates]
    if not bindings:
        bindings = [{'status': 'held', 'reason': current['reason']}]
    result = {**prior, 'catalog_checked_on': day.isoformat(), 'catalog_bindings': bindings}
    changed = db.execute(f"""UPDATE {table} SET outcome=%s
        WHERE scope=%s AND kind='banca' AND day=%s AND outcome=%s""",
        (Jsonb(result), scope, original_day, Jsonb(prior))).rowcount
    return {'scope': scope, 'status': 'processed' if changed else 'receipt_changed', 'bindings': bindings}

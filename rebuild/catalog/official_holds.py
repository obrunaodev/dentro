"""Read captured authority changes that affect the latest immutable iaia reference."""

from rebuild.listings.store import boundary
from .wire import UUID, check


_LATEST = '''WITH head AS MATERIALIZED (
    SELECT revision,sequence,opening_proof_id,role_proof_id,source_key,listing_key,route_generation
    FROM public.dentro_iaia_official_outbox WHERE contest_id=%s ORDER BY revision DESC LIMIT 1
)
SELECT h.revision,h.sequence,c.cause_id,c.kind,c.review_proof_id,c.source_key,c.listing_key,c.route_generation,c.recorded_at
FROM head h LEFT JOIN LATERAL (
    SELECT cause_id FROM public.dentro_iaia_official_hold WHERE review_proof_id=h.opening_proof_id
    UNION ALL
    SELECT cause_id FROM public.dentro_iaia_official_hold WHERE review_proof_id=h.role_proof_id
    UNION ALL
    SELECT cause_id FROM public.dentro_iaia_official_hold
        WHERE (source_key,listing_key,route_generation)=(h.source_key,h.listing_key,h.route_generation)
) matched ON true LEFT JOIN public.dentro_iaia_official_hold c USING (cause_id)
ORDER BY c.cause_id'''


def read_official_holds(connection, contest_id):
    """Return captured holds on the latest reference in one SQL snapshot."""
    boundary(connection)
    check(contest_id,UUID)
    with connection.transaction():
        rows = connection.execute(_LATEST,(contest_id,)).fetchall()
    result = {'contest_id':contest_id,'revision':None,'sequence':None,'status':'no_captured_hold','causes':[]}
    if not rows:
        return result
    result['revision'],result['sequence'] = rows[0][:2]
    for _,_,cause_id,kind,proof,source,listing,generation,stamp in rows:
        if cause_id is None:
            continue
        dependency = {'review_proof_id':proof} if proof is not None else {
            'source_key':source,'listing_key':listing,'route_generation':generation}
        result['causes'].append({'cause_id':cause_id,'kind':kind,'dependency':dependency,'recorded_at':stamp.isoformat()})
    if result['causes']:
        result['status'] = 'captured_hold'
    return result

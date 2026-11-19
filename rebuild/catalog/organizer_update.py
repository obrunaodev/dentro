"""Append organizer evidence only to the existing contest cited by the issuer."""

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.gazette_correction import supersedes
from rebuild.institutions.source import canonical, digest


def publish_organizer(connection, item):
    """Keep an unbound or multiply bound announcement out of the catalog."""
    url, = item['authorization_urls']
    rows = connection.execute('''WITH cited AS (
        SELECT DISTINCT ON (s.contest_id,a.act->'identity') s.contest_id,a.act
        FROM public.dentro_iaia_official_act_snapshot s
        CROSS JOIN LATERAL jsonb_array_elements(s.snapshot->'acts') a(act)
        WHERE a.act->>'lifecycle'='authorized' AND a.act#>>'{source,url}'=%s
        ORDER BY s.contest_id,a.act->'identity',s.revision DESC
    )
    SELECT cited.act, head.snapshot FROM cited
    CROSS JOIN LATERAL (SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=cited.contest_id ORDER BY revision DESC LIMIT 1) head
    LIMIT 2''', (url,)).fetchall()
    if not rows:
        return {'status': 'pending', 'reason': 'unresolved_contest_reference'}
    if len(rows) != 1:
        return {'status': 'pending', 'reason': 'ambiguous_organizer_authorization'}
    cited, head = rows[0]
    authorization = next((act for act in head['acts'] if act['identity'] == cited['identity']), None)
    if authorization is None or (authorization['source']['url'] != cited['source']['url']
                                 and not supersedes(authorization, cited)):
        return {'status': 'pending', 'reason': 'organizer_authorization_changed'}
    signed = item.get('signed_on', item['published_on'])
    if authorization['published_on'] > signed:
        return {'status': 'pending', 'reason': 'organizer_predates_authorization'}
    if head['lifecycle'] not in ('authorized', 'committee_formed', 'banca_selected'):
        return {'status': 'pending', 'reason': 'organizer_contest_already_progressed'}
    beneficiary = authorization['beneficiary']
    stable = {key: value for key, value in item.items() if key not in ('sha256', 'scope_sha256')}
    organizer = {'name': item['organizer'], 'stage': item['stage']}
    proof = item['sha256']
    if item['stage'] == 'contract_signed':
        organizer |= {'roles': item['roles'], 'scope_source_url': item['scope_source_url']}
        proof = digest(canonical([proof, item['scope_sha256']]))
    identity = {'issuer_id': beneficiary['institution_id'], 'kind': 'organizer_selection',
                'identifier': digest(canonical(item['url'])), 'signed_on': signed}
    return publish_act(connection, {'identity': identity, 'references': [authorization['identity']],
        'beneficiary': beneficiary, 'lifecycle': 'banca_selected', 'published_on': item['published_on'],
        'source': {'url': item['url'], 'document_digest': digest(canonical(stable)), 'proof_id': proof},
        'facts': {'organizer': organizer}})

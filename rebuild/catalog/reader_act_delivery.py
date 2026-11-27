"""Reconcile direct municipal issuer aliases before signed publication."""

import re

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key, validate_evidence
from rebuild.institutions.source import canonical, digest


def _issuer_ids(beneficiary):
    territory = {key: beneficiary[key] for key in ('level','power','jurisdiction_uf','jurisdiction_city')}
    name = normalized(beneficiary['name'])
    if territory['level'] == 'state':
        # State publications use the existing exact territory/name identity. Two
        # subordinate employers can share a secretariat and even an edital number.
        expected = 'institution:' + digest(canonical([territory, name]))
        if beneficiary['institution_id'] != expected:
            raise ValueError('State original lacks the exact verified employer identity')
        return {expected}
    prefixes = (('municipio', 'prefeitura', 'prefeitura municipal') if territory['power'] == 'executive'
                else ('camara','camara municipal'))
    place = re.fullmatch('(?:' + '|'.join(prefixes) + r') (d[aeo] .+)', name)
    if territory['level'] != 'municipal' or place is None:
        raise ValueError('Shared original requires a direct municipal authority')
    return {beneficiary['institution_id'], *('institution:' + digest(canonical([territory, prefix + ' ' + place[1]]))
                                             for prefix in prefixes)}


def _bindings(connection, keys):
    for key in sorted(keys):
        _lock(connection, key)
    # Probe the binding PK and its first-revision FK. Scanning every revision's
    # JSON for each incoming original would make intake grow with national history.
    rows = connection.execute("""SELECT b.act_key,b.identity,s.snapshot
        FROM public.dentro_iaia_official_act_contest b
        JOIN public.dentro_iaia_official_act_snapshot s
          ON (s.contest_id,s.revision)=(b.contest_id,b.first_revision)
        WHERE b.act_key=ANY(%s::char(64)[])""", (sorted(keys),)).fetchall()
    found = {}
    for key, identity, snapshot in rows:
        originals = [act for act in snapshot['acts'] if act['identity'] == identity]
        if len(originals) != 1 or identity != keys[key]:
            raise ValueError('Historical municipal binding lacks its exact first-revision original')
        found[key] = originals[0]
    return found


def publish(connection, evidence):
    """Publish a replayed municipal original through an existing verified issuer identity when available."""
    validate_evidence(evidence)
    identities = [evidence['identity'], *evidence['references']]
    alternatives = [[dict(identity, issuer_id=issuer) for issuer in _issuer_ids(evidence['beneficiary'])]
                    for identity in identities]
    keys = {act_key(identity):identity for group in alternatives for identity in group}
    with connection.transaction():
        known = _bindings(connection, keys)
        matches = [[known[act_key(i)] for i in group if act_key(i) in known] for group in alternatives]
        prior = [group[0] for group in matches if group]
        if (any(len(group)>1 for group in matches) or len({act['identity']['issuer_id'] for act in prior})>1
                or any(act['beneficiary']['institution_id'] != act['identity']['issuer_id'] or any(
                    act['beneficiary'][field] != evidence['beneficiary'][field]
                    for field in ('level','power','jurisdiction_uf','jurisdiction_city')) for act in prior)):
            return {'status':'pending', 'reason':'conflicting_municipal_issuer_bindings'}
        if not prior:
            return publish_act(connection, evidence)
        authority = prior[0]['beneficiary']
        if (evidence['identity']['kind'] == 'publicacao' and len(matches)==2 and matches[1]
                and re.fullmatch(r'https://diariomunicipal[.]sc[.]gov[.]br/atos/[1-9][0-9]*',evidence['source']['url'])):
            same = _reissued_post(connection, matches[1][0]['identity'], evidence)
            if same is not None:
                return publish_act(connection, _verified_finding(same, evidence))
        if matches[0]:
            act = matches[0][0]
            if (act['source']['document_digest'] != evidence['source']['document_digest']
                    or (act['published_on'] != evidence['published_on'] and not all(
                        re.fullmatch(r'https://diariomunicipal[.]sc[.]gov[.]br/atos/[1-9][0-9]*',a['source']['url'])
                        for a in (act,evidence))) or act['lifecycle'] != evidence['lifecycle']
                    or any(not group for group in matches[1:])
                    or act['references'] != [group[0]['identity'] for group in matches[1:]]):
                return {'status':'pending', 'reason':'conflicting_municipal_original'}
            return publish_act(connection, _verified_finding(act, evidence))
        issuer = authority['institution_id']
        return publish_act(connection, dict(evidence, beneficiary=authority,
                           identity=dict(evidence['identity'],issuer_id=issuer),
                           references=[dict(ref,issuer_id=issuer) for ref in evidence['references']]))


def _verified_finding(stored, observation):
    finding = observation['facts'].get('whole_homologation')
    # A second publisher ID may serve the same bytes under another caption. Only
    # the original verified identity can add an interpretation to its signed act.
    if not finding or any(stored[key] != observation[key] for key in
                          ('identity', 'beneficiary', 'references', 'published_on', 'source', 'lifecycle')):
        return stored
    return {**stored, 'facts': {**stored['facts'], 'whole_homologation': finding}}


def _reissued_post(connection, parent, evidence):
    # A republication can receive a fresh publisher ID and date with identical original
    # bytes. Keep both acquisition receipts and reuse the one existing catalog posting.
    row = connection.execute('''SELECT s.snapshot FROM public.dentro_iaia_official_act_contest b
        JOIN LATERAL (SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=b.contest_id ORDER BY revision DESC LIMIT 1) s ON true
        WHERE b.act_key=%s''', (act_key(parent),)).fetchone()
    if row is None:
        return None
    for prior in row[0]['acts']:
        if (prior['identity']['kind']=='publicacao' and prior['references']==[parent]
                and re.fullmatch(r'https://diariomunicipal[.]sc[.]gov[.]br/atos/[1-9][0-9]*',prior['source']['url'])
                and prior['source']['document_digest']==evidence['source']['document_digest']):
            return prior
    return None

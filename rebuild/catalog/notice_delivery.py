"""Publish exact verified notices under their existing contest on the signed catalog lane."""

from functools import partial

from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.reviewed_notice_proof import notice_proof_id
from rebuild.core.urls import source_url
from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.contest_identity_store import _existing, with_current_contest_opening
from rebuild.catalog.opening_act_store import _observation, _read


class _Held(ValueError):
    """Abort the entire batch when an authoritative relationship cannot be published."""


class _DryRun(Exception):
    """Carry a proposed result out of the transaction after rolling it back."""

    def __init__(self, outcome):
        self.outcome = {**outcome, 'status':'dry_run'}


def _result(outcome, dry_run):
    if dry_run:
        raise _DryRun(outcome)
    return outcome


def _send(connection, act, contest):
    result = publish_act(connection, act, contest_id=contest)
    if result['status'] not in ('queued', 'replayed') or result['contest_id'] != contest:
        raise _Held(result.get('reason', 'contest_binding_conflict'))
    return result


def _notice(opening, row):
    issuer_id = opening['identity']['issuer_id']
    day, url = row['published_on'], row['source_url']
    # This identity addresses the dated publisher posting, even when its PDF has no signature date.
    identity = {'issuer_id': issuer_id, 'kind': 'publicacao', 'identifier': row['title'], 'signed_on': day}
    proof = notice_proof_id(opening['identity'], url, day, row['sha256'])
    return {'identity': identity, 'references': [opening['identity']],
            'beneficiary': opening['beneficiary'], 'lifecycle': None, 'published_on': day,
            'source': {'url': url, 'document_digest': row['sha256'], 'proof_id': proof}, 'facts': {}}


def _lock_batch(connection, opening, contest, links):
    keys = {act_key(opening['identity']), *(act_key(_notice(opening, row)['identity']) for row in links)}
    for key in sorted(keys):
        _lock(connection, key)
    _lock(connection, contest)


def _send_links(connection, opening, contest, links, *, existing=()):
    posted = {(act['source']['url'], act['published_on']): act
              for act in existing}
    outcomes = []
    for link in sorted(links, key=lambda row: (row['published_on'], row['source_url'])):
        key = link['source_url'], link['published_on']
        act = _notice(opening, link)
        if key in posted:
            if posted[key]['source']['document_digest'] != link['sha256']:
                raise _Held('notice_source_changed')
            if posted[key]['identity'] != act['identity']:
                outcomes.append({'status':'already_present', 'contest_id':contest, 'source_url':key[0]})
                continue
        outcomes.append(_send(connection, act, contest))
        posted[key] = act
    return outcomes


def _current_head(connection, contest):
    row = connection.execute('''SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1''', (contest,)).fetchone()
    return row[0] if row else None


def _legacy_opening(connection, observation, url, proof):
    issuer = observation['issuer']
    institution = issuer['institution_id']
    row = connection.execute('''SELECT government_level,power FROM public.dentro_iaia_institution
        WHERE institution_id=%s AND provenance_kind IN ('directory_member','first_party_self_description')''',
        (institution,)).fetchone()
    if row is None:
        raise _Held('reviewed_institution_unavailable')
    level, power = row
    identity = {'issuer_id': institution, 'kind': 'edital', 'identifier': observation['opening']['number'],
                'signed_on': observation['opening']['act_date']}
    beneficiary = {'institution_id': institution, 'name': issuer['name'], 'level': level, 'power': power,
                   'jurisdiction_uf': None, 'jurisdiction_city': None}
    source = {'url':url, 'document_digest':observation['source']['document_digest'], 'proof_id':proof}
    return {'identity':identity, 'references':[], 'beneficiary':beneficiary, 'lifecycle':'edital_published',
            'published_on':observation['publication']['publication_date'], 'source':source, 'facts':{}}


def _publish_legacy(binding, source, allow_initial, dry_run, connection, proof, review, observation):
    assigned = _existing(connection, proof, observation)
    contest = binding['contest_id']
    if assigned is None or assigned['contest_id'] != contest:
        raise _Held('reviewed_parent_changed')
    current = _read(connection, proof, _observation(proof, review, observation, contest))
    if current.get('act_id') != binding['opening_act_id']:
        raise _Held('reviewed_opening_act_changed')
    origin = connection.execute('''SELECT final_url,content_digest FROM public.dentro_iaia_public_document_origin
        WHERE origin_id=%s''', (observation['source']['origin_id'],)).fetchone()
    if origin != source or observation['source']['document_digest'] != source[1]:
        raise _Held('reviewed_opening_source_changed')
    opening = _legacy_opening(connection, observation, source[0], proof)
    _lock_batch(connection, opening, contest, binding['verified_notice_links'])
    head = _current_head(connection, contest)
    prior = [act for act in head['acts'] if act['identity'] == opening['identity']] if head else []
    if head and not prior or prior and prior[0]['source'] != opening['source']:
        raise _Held('existing_opening_differs')
    if not head and not allow_initial:
        raise _Held('current_lifecycle_review_required')
    if not head:
        opening['facts']['opening_status_review_source'] = allow_initial
        _send(connection, opening, contest)
    notices = _send_links(connection, prior[0] if prior else opening, contest, binding['verified_notice_links'])
    return _result({'status':'published', 'contest_id':contest, 'notices':notices}, dry_run)


def _publish_current(connection, binding, source, dry_run):
    contest, identity = binding['contest_id'], binding['opening_identity']
    links = binding['verified_notice_links']
    with connection.transaction():
        head = _current_head(connection, contest)
        if head is None:
            raise _Held('current_opening_unavailable')
        candidates = [act for act in head['acts'] if act['identity'] == identity]
        if len(candidates) != 1:
            raise _Held('current_opening_unavailable')
        opening, = candidates
        _lock_batch(connection, opening, contest, links)
        if _current_head(connection, contest) != head:
            raise _Held('current_opening_changed')
        if (opening['source']['url'], opening['source']['document_digest']) != source:
            raise _Held('current_opening_source_changed')
        notices = _send_links(connection, opening, contest, links, existing=head['acts'])
        return _result({'status':'published','contest_id':contest,'notices':notices}, dry_run)


def publish_reviewed_notices(connection, binding, opening_url, opening_digest, *, allow_initial=None, dry_run=False):
    """Queue a locally replayed notice batch with one transaction and an exact opening fence."""
    if binding['status'] != 'resolved' or not binding['verified_notice_links']:
        return {'status':'held', 'reason':'verified_notice_links_required'}
    source_url(opening_url)
    if allow_initial is not None:
        source_url(allow_initial)
    proof = binding.get('proof_id')
    source = opening_url, opening_digest
    if proof is None:
        try:
            return _publish_current(connection, binding, source, dry_run)
        except _DryRun as preview:
            return preview.outcome
        except _Held as error:
            return {'status':'held','reason':str(error)}
    with connection.transaction():
        row = connection.execute('''SELECT observation->>'issuer_binding_id'
            FROM public.dentro_iaia_contest_opening WHERE review_proof_id=%s''', (proof,)).fetchone()
    if row is None:
        return {'status':'held', 'reason':'reviewed_parent_unavailable'}
    operation = partial(_publish_legacy, binding, source, allow_initial, dry_run)
    try:
        return with_current_contest_opening(connection, proof, operation, issuer_binding_id=row[0],
                                             pending=lambda _, reason: {'status':'held','reason':reason})
    except _DryRun as preview:
        return preview.outcome
    except _Held as error:
        return {'status':'held','reason':str(error)}

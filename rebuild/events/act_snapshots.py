"""Assign contests from explicit act citations and append immutable evidence snapshots."""

from uuid import UUID, uuid4

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from rebuild.events.act_snapshots_evidence import (
    LIFECYCLES, act_key, collective_closure_allowed, collective_lifecycle, material, validate_evidence,
)
from rebuild.events.gazette_correction import supersedes
from rebuild.institutions.source import canonical, digest


def _authority(connection):
    if (not isinstance(connection, psycopg.Connection)
            or connection.info.dbname != 'dentro_iaia' or connection.info.user != 'dentro_iaia_app'
            or connection.info.transaction_status not in (TransactionStatus.IDLE, TransactionStatus.INTRANS)):
        raise ValueError('iaia application authority required')


def _lock(connection, key):
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313116))', (key,))


def _binding(connection, key, identity):
    row = connection.execute('''SELECT contest_id,identity FROM public.dentro_iaia_official_act_contest
        WHERE act_key=%s''', (key,)).fetchone()
    if row is None:
        return None
    contest_id, stored = row
    if identity != stored:
        raise ValueError('Stored act identity differs from its lookup key')
    return contest_id


def _target(connection, evidence, key, ref_keys, requested):
    for value in sorted([key, *ref_keys]):
        _lock(connection, value)
    own = _binding(connection, key, evidence['identity'])
    references = [_binding(connection, act_key(ref), ref) for ref in evidence['references']]
    targets = {target for target in (own, requested, *references) if target is not None}
    if len(targets) > 1:
        return None, False, 'conflicting_contest_references'
    if any(reference is None for reference in references):
        return None, False, 'unresolved_contest_reference'
    if not targets and evidence['lifecycle'] is None:
        return None, False, 'missing_contest_anchor'
    return (next(iter(targets)) if targets else uuid4()), own is not None, None


def _head(connection, contest_id):
    row = connection.execute('''SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1''', (contest_id,)).fetchone()
    return row[0] if row else None


def _previous_material(connection, contest_id, evidence_digest):
    row = connection.execute('''SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s AND evidence_digest=%s''', (contest_id, evidence_digest)).fetchone()
    return row[0] if row else None


def _chronology(evidence):
    # Dated acts control stage. Stage order breaks ties when multiple acts share a signed/publication day.
    stage = evidence['lifecycle']
    return (evidence['published_on'], evidence['identity']['signed_on'],
            LIFECYCLES.index(stage) if stage is not None else -1)


def _assemble(contest_id, head, acts):
    acts = sorted(acts, key=_chronology)
    beneficiary = dict(acts[0]['beneficiary'])
    lifecycle, it_status, workplace = None, 'unresolved', None
    for act in acts:
        beneficiary.update({key: value for key, value in act['beneficiary'].items() if value is not None})
        if act['lifecycle'] is not None:
            lifecycle = act['lifecycle']
        facts = act['facts']
        # Absent keys convey no new finding. Explicit values can withdraw an earlier finding.
        it_status = facts.get('it_status', it_status)
        workplace = facts.get('workplace_ufs', workplace)
    return {'contest_id': str(contest_id), 'revision': head['revision'] + 1 if head else 1,
            'beneficiary': beneficiary, 'lifecycle': collective_lifecycle(lifecycle, acts), 'acts': acts,
            'it_status': it_status, 'workplace_ufs': workplace}


def _pending(reason):
    return {'status': 'pending', 'reason': reason}


def _update_acts(acts, evidence, bound):
    index = next((i for i, act in enumerate(acts) if act['identity'] == evidence['identity']), None)
    if bound != (index is not None):
        raise ValueError('Official act binding differs from its current snapshot')
    if index is None:
        return [*acts, evidence]
    existing = acts[index]
    if ((existing['source']['document_digest'] != evidence['source']['document_digest']
             or existing['published_on'] != evidence['published_on']) and not supersedes(evidence, existing)
            or existing['lifecycle'] != evidence['lifecycle']
            or not {act_key(ref) for ref in existing['references']} <= {act_key(ref) for ref in evidence['references']}):
        return None
    return [*acts[:index], evidence, *acts[index + 1:]]


def _write(connection, contest_id, evidence, key, bound):
    _lock(connection, str(contest_id))
    head = _head(connection, contest_id)
    if head is None and evidence['lifecycle'] is None:
        return _pending('missing_contest_anchor')
    if head and head['beneficiary']['institution_id'] != evidence['beneficiary']['institution_id']:
        return _pending('conflicting_contest_beneficiary')
    if head and bound and any(supersedes(act, evidence) for act in head['acts']):
        return {'status': 'replayed', 'snapshot': head}
    if head and bound:
        prior_act = next((act for act in head['acts'] if act['identity'] == evidence['identity']), None)
        current = (prior_act['facts'] if prior_act and
                   prior_act['source']['document_digest'] == evidence['source']['document_digest'] else {})
        # The independent archive may be unavailable during a routine authorization recheck.
        prior = {name: current[name] for name in ('history_it', 'history_assessment', 'role_homologation')
                 if name in current and name not in evidence['facts']}
        if prior:
            evidence = {**evidence, 'facts': {**evidence['facts'], **prior}}
        saved = current.get('collective_authorization_evidence', ())
        if saved:
            findings = {act_key(item['authorization']):item for item in saved}
            for item in evidence['facts'].get('collective_authorization_evidence', ()):
                key = act_key(item['authorization'])
                if key in findings and findings[key] != item:
                    return _pending('conflicting_collective_authorization_evidence')
                findings[key] = item
            evidence = {**evidence, 'facts': {**evidence['facts'],
                        'collective_authorization_evidence': [findings[key] for key in sorted(findings)]}}
    value = material(evidence)
    checksum = digest(canonical(value))
    previous = _previous_material(connection, contest_id, checksum)
    if previous is not None:
        if not any(material(act) == value for act in previous['acts']):
            raise ValueError('Stored official act differs from its material digest')
        return {'status': 'replayed', 'snapshot': head}
    acts = _update_acts(head['acts'] if head else [], evidence, bound)
    if acts is None:
        return _pending('conflicting_act_evidence')
    snapshot = _assemble(contest_id, head, acts)
    if snapshot['lifecycle'] == 'finalized' and not collective_closure_allowed(acts):
        return _pending('collective_role_coverage_incomplete')
    connection.execute('''INSERT INTO public.dentro_iaia_official_act_snapshot
        (contest_id,revision,evidence_digest,snapshot) VALUES (%s,%s,%s,%s)''',
        (contest_id, snapshot['revision'], checksum, Jsonb(snapshot)))
    if not bound:
        connection.execute('''INSERT INTO public.dentro_iaia_official_act_contest
            (act_key,identity,contest_id,first_revision) VALUES (%s,%s,%s,%s)''',
            (key, Jsonb(evidence['identity']), contest_id, snapshot['revision']))
    return {'status': 'recorded', 'snapshot': snapshot}


def record_act(connection, evidence, *, contest_id=None):
    """Append validated evidence atomically, using citations or an independently verified contest ID."""
    _authority(connection)
    key, refs = validate_evidence(evidence)
    if contest_id is not None and not isinstance(contest_id, UUID):
        if not isinstance(contest_id, str):
            raise ValueError('Expected a verified contest UUID')
        contest_id = UUID(contest_id)
    with connection.transaction():
        target, bound, reason = _target(connection, evidence, key, refs, contest_id)
        if reason is not None:
            return _pending(reason)
        return _write(connection, target, evidence, key, bound)

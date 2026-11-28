"""Apply official catalog revisions without changing the synthetic projection."""
from functools import partial
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from rebuild.catalog.availability_receiver import apply_availability
from rebuild.catalog.availability_wire import VERSION as AVAILABILITY_VERSION
from rebuild.catalog.lifecycle_receiver import apply_lifecycle
from rebuild.catalog.lifecycle_wire import VERSION as LIFECYCLE_VERSION
from rebuild.catalog.official_catalog_wire import validate_envelope
from rebuild.catalog.official_hold_wire import VERSION as AUTHORITY_HOLD_VERSION, validate_reference_binding
from rebuild.catalog.replacement_wire import VERSION as REPLACEMENT_VERSION, validate_restoration
from rebuild.delivery.ordered_inbox import SequenceGap, commit_in_order
from rebuild.delivery.contract import UUID, ContractError, check, digest


def receive_official(connection, message, *, fail_before_commit=False, correction=None):
    """Commit a validated official revision through the shared iaia event lane."""
    validate_envelope(message)
    if message['schema_version'] == AVAILABILITY_VERSION:
        return commit_in_order(connection, message, apply_availability, fail_before_commit=fail_before_commit)
    if message['schema_version'] == LIFECYCLE_VERSION:
        apply = partial(apply_lifecycle, correction=correction)
        return commit_in_order(connection, message, apply, fail_before_commit=fail_before_commit)
    if message['payload']['variant'] == 'identity_correction':
        raise ContractError('Official catalog identity corrections require reconciliation')
    return commit_in_order(connection, message, _apply_revision, fail_before_commit=fail_before_commit)


def lock_official_contest(connection, contest_id):
    """Serialize official revisions and future admissions in their owning transaction."""
    check(contest_id, UUID)
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError('Contest locking requires an open transaction')
    # Delivery takes the event lane first. Callers must not take that lane after this lock.
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313014))', (contest_id,))


def _apply_revision(connection, message):
    payload = message['payload']
    contest, revision = payload['contest_id'], payload['revision']
    lock_official_contest(connection, contest)
    fingerprint = message['payload_digest']
    latest = connection.execute('''SELECT revision,payload FROM dentro_app_official_catalog_revision
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1''', (contest,)).fetchone()
    current = latest[0] if latest else 0
    if revision <= current:
        prior = connection.execute('''SELECT payload_digest FROM dentro_app_official_catalog_revision
            WHERE contest_id=%s AND revision=%s''', (contest, revision)).fetchone()
        if prior is None or prior[0] != fingerprint:
            raise ContractError('Conflicting official catalog revision')
        return 'stale'
    if revision != current + 1:
        raise SequenceGap('Official catalog revision gap')

    is_replacement = message['schema_version'] == REPLACEMENT_VERSION
    restored_hold = None
    if latest is not None:
        _validate_lineage(payload, latest[1], is_replacement)
        if latest[1]['variant'] == 'replacement_hold':
            restored_hold = _restoration(connection,payload,latest[1])
    elif payload['variant'] == 'replacement_hold':
        raise ContractError('Replacement hold requires its saved reference')
    if message['schema_version'] == AUTHORITY_HOLD_VERSION:
        _validate_authority_hold(connection, payload)
    connection.execute('''INSERT INTO dentro_app_official_catalog_revision
        (contest_id,revision,payload_digest,payload,message_id) VALUES (%s,%s,%s,%s,%s)''',
        (contest, revision, fingerprint, Jsonb(payload), message['message_id']))
    scope = payload['effective_scope']
    if payload['variant'] in ('reference','reviewed_replacement'):
        _bind_opening_act(connection, scope['act_id'], contest)
        if restored_hold is None:
            _project_reference(connection, contest, scope, revision)
        else:
            _restore_reference(connection, contest, scope, revision, restored_hold)
    else:
        _withdraw(connection, contest, scope, revision)
    return 'applied'


def _validate_lineage(payload, previous, is_replacement):
    replacement_variants = ('reviewed_replacement','replacement_hold')
    if (previous['variant'] in replacement_variants) != is_replacement:
        raise ContractError('Official revisions cannot change authority family')
    if not is_replacement:
        return
    if payload['effective_scope'] != previous['effective_scope']:
        raise ContractError('Replacement offering identity cannot be rebound')
    if payload['variant']=='replacement_hold' and (
            previous['variant']!='reviewed_replacement'
            or payload['reference_revision']!=previous['revision']
            or payload['proof_id']!=previous['replacement']['proof_id']
            or payload['reference_payload_digest']!=digest(previous)):
        raise ContractError('Replacement hold must bind the exact reviewed revision')


def _restoration(connection, payload, hold):
    contest = payload['contest_id']
    row = connection.execute('''SELECT payload FROM dentro_app_official_catalog_revision
        WHERE contest_id=%s AND revision=%s''', (contest,hold['reference_revision'])).fetchone()
    if row is None or row[0]['variant'] != 'reviewed_replacement':
        raise ContractError('Replacement hold is missing its saved reference')
    validate_restoration(payload,hold,row[0])
    proof = payload['replacement']['proof_id']
    if connection.execute('''SELECT 1 FROM dentro_app_official_catalog_revision
        WHERE contest_id=%s AND payload#>>'{replacement,proof_id}'=%s LIMIT 1''', (contest,proof)).fetchone():
        raise ContractError('Previously projected replacement proof cannot restore a hold')
    return hold


def _validate_authority_hold(connection, payload):
    scope, cause = payload['effective_scope'], payload['cause']
    prior = connection.execute('''SELECT r.payload_digest,r.payload,i.ack->>'schema_version'
        FROM dentro_app_official_catalog_revision r JOIN dentro_app_official_catalog_projection p
          ON (p.contest_id,p.reference_revision)=(r.contest_id,r.revision)
        JOIN dentro_app_transfer_inbox i ON i.message_id=r.message_id
        WHERE r.contest_id=%s AND r.revision=%s AND p.act_id=%s AND p.offering_id=%s''',
        (payload['contest_id'], cause['reference_revision'], scope['act_id'], scope['offering_id'])).fetchone()
    if prior is None or prior[0] != cause['reference_payload_digest']:
        raise ContractError('Official authority hold does not match a stored offering reference')
    validate_reference_binding(payload, prior[1], reference_schema=prior[2])


def _bind_opening_act(connection, act_id, contest):
    # Only the validated opening reference claims this binding. Other act types may cover multiple contests.
    connection.execute('''INSERT INTO dentro_app_official_opening_act (act_id,contest_id) VALUES (%s,%s)
        ON CONFLICT (act_id) DO NOTHING''', (act_id, contest))
    bound = connection.execute('''SELECT 1 FROM dentro_app_official_opening_act
        WHERE act_id=%s AND contest_id=%s''', (act_id, contest)).fetchone()
    if bound is None:
        raise ContractError('Official opening act identity cannot be rebound')


def _project_reference(connection, contest, scope, revision):
    # An opening reference cannot restore a withdrawn scope, including an offering first seen later.
    changed = connection.execute('''INSERT INTO dentro_app_official_catalog_projection AS existing
        (contest_id,act_id,offering_id,reference_revision,withdrawal_revision)
        VALUES (%s,%s,%s,%s,(SELECT revision FROM dentro_app_official_catalog_revision
            WHERE contest_id=%s AND payload->>'variant'='withdrawal' AND payload#>>'{effective_scope,kind}'='contest'
            ORDER BY revision DESC LIMIT 1))
        ON CONFLICT (offering_id) DO UPDATE SET reference_revision=EXCLUDED.reference_revision,
            synchronized_at=clock_timestamp()
        WHERE existing.contest_id=EXCLUDED.contest_id AND existing.act_id=EXCLUDED.act_id''',
        (contest, scope['act_id'], scope['offering_id'], revision, contest))
    if changed.rowcount != 1:
        raise ContractError('Official offering identity cannot be rebound')


def _restore_reference(connection, contest, scope, revision, hold):
    changed = connection.execute('''UPDATE dentro_app_official_catalog_projection SET reference_revision=%s,
        withdrawal_revision=NULL,synchronized_at=clock_timestamp()
        WHERE contest_id=%s AND act_id=%s AND offering_id=%s AND reference_revision=%s AND withdrawal_revision=%s''',
        (revision,contest,scope['act_id'],scope['offering_id'],hold['reference_revision'],hold['revision']))
    if changed.rowcount != 1:
        raise ContractError('Restoration does not match the projected offering hold')


def _withdraw(connection, contest, scope, revision):
    if scope['kind'] == 'offering':
        changed = connection.execute('''UPDATE dentro_app_official_catalog_projection
            SET withdrawal_revision=%s,synchronized_at=clock_timestamp()
            WHERE contest_id=%s AND act_id=%s AND offering_id=%s''',
            (revision, contest, scope['act_id'], scope['offering_id']))
    else:
        # A known act anchors the claim to this contest before any sibling can be withdrawn.
        changed = connection.execute('''UPDATE dentro_app_official_catalog_projection AS candidate
            SET withdrawal_revision=%s,synchronized_at=clock_timestamp()
            WHERE candidate.contest_id=%s AND EXISTS (SELECT 1 FROM dentro_app_official_catalog_projection AS anchor
                WHERE anchor.contest_id=candidate.contest_id AND anchor.act_id=%s)''',
            (revision, contest, scope['act_id']))
    if changed.rowcount == 0:
        raise ContractError('Official withdrawal does not match a known scope')

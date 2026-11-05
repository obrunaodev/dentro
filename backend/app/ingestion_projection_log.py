"""Retain immutable fact inputs behind finite workspace aggregation frontiers."""
import hashlib
import json
import re

from .ingestion_storage import encode, identifier, identity


def retain_fact_changes(db, workspace, packets):
    """Append changed fact slots atomically; callers retain their permission and lease guards."""
    identifier(workspace)
    if not isinstance(packets, list) or not 1 <= len(packets) <= 32:
        raise ValueError('Expected between one and thirty-two projection fact packets')
    versions = [_version(packet) for packet in packets]
    if len({value['input_key'] for value in versions}) != len(versions):
        raise ValueError('Duplicate projection input in one change batch')
    db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation)
        VALUES (?,0) ON CONFLICT DO NOTHING''', (workspace,))
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    request = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?' + suffix,
                         (workspace,)).fetchone()
    changed = []
    for version in versions:
        previous = db.execute('''SELECT fingerprint FROM ingestion_projection_changes WHERE workspace_id=? AND input_key=?
            ORDER BY generation DESC,ordinal DESC LIMIT 1''', (workspace, version['input_key'])).fetchone()
        if previous is None or previous['fingerprint'] != version['fingerprint']:
            changed.append(version)
    if not changed:
        return request['desired_generation']
    generation = request['desired_generation'] + 1
    for ordinal, version in enumerate(changed):
        db.execute('''INSERT INTO ingestion_projection_fact_versions VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING''',
            tuple(version[field] for field in ('fingerprint', 'association_id', 'generation', 'page', 'stage', 'policy_version', 'payload_sha256', 'payload')))
        db.execute('INSERT INTO ingestion_projection_changes VALUES (?,?,?,?,?)',
            (workspace, generation, ordinal, version['input_key'], version['fingerprint']))
    db.execute('UPDATE ingestion_projection_requests SET desired_generation=? WHERE workspace_id=?', (generation, workspace))
    return generation


def _version(packet):
    if not isinstance(packet, dict) or set(packet) != {'association_id', 'generation', 'page', 'stage', 'policy_version', 'fact'}:
        raise ValueError('Invalid projection fact packet')
    for field in ('association_id', 'stage'):
        identifier(packet[field])
    for field in ('generation', 'page', 'policy_version'):
        if type(packet[field]) is not int or not 1 <= packet[field] <= (2 ** 63 - 1 if field == 'generation' else 2 ** 31 - 1):
            raise ValueError('Invalid projection fact version')
    payload = encode(packet['fact'])
    fields = {field: packet[field] for field in ('association_id', 'generation', 'page', 'stage', 'policy_version')}
    digest = hashlib.sha256(payload.encode()).hexdigest()
    return {**fields, 'payload': payload, 'payload_sha256': digest,
        'fingerprint': identity({**fields, 'payload_sha256': digest}),
        'input_key': identity({field: packet[field] for field in ('association_id', 'page', 'stage')})}


def fact_version(db, fingerprint):
    """Read only exact immutable version bytes whose identity and payload hashes still agree."""
    if not isinstance(fingerprint, str) or re.fullmatch('[a-f0-9]{64}', fingerprint) is None:
        raise ValueError('Invalid projection fact fingerprint')
    row = db.execute('SELECT * FROM ingestion_projection_fact_versions WHERE fingerprint=?', (fingerprint,)).fetchone()
    if row is None:
        raise ValueError('Missing immutable projection fact version')
    packet = {field: row[field] for field in ('association_id', 'generation', 'page', 'stage', 'policy_version')}
    packet['fact'] = json.loads(row['payload'])
    checked = _version(packet)
    if any(checked[field] != row[field] for field in ('fingerprint', 'payload_sha256', 'payload')):
        raise ValueError('Immutable projection fact version changed')
    return packet


def change_highwater(db, workspace):
    """Capture a finite observed event frontier independently of later publication requests."""
    identifier(workspace)
    row = db.execute('SELECT MAX(generation) AS generation FROM ingestion_projection_changes WHERE workspace_id=?', (workspace,)).fetchone()
    return row['generation'] if row['generation'] is not None else 0


def change_page(db, workspace, highwater, cursor=(0, -1)):
    """Read at most thirty-two immutable events without extending the active frontier."""
    identifier(workspace)
    if (type(highwater) is not int or not 0 <= highwater <= 2 ** 63 - 1 or not isinstance(cursor, (tuple, list)) or len(cursor) != 2
            or type(cursor[0]) is not int or not 0 <= cursor[0] <= highwater
            or type(cursor[1]) is not int or not -1 <= cursor[1] <= 31):
        raise ValueError('Invalid projection change frontier')
    return [dict(row) for row in db.execute('''SELECT * FROM ingestion_projection_changes
        WHERE workspace_id=? AND generation<=? AND (generation>? OR (generation=? AND ordinal>?))
        ORDER BY generation,ordinal LIMIT 32''', (workspace, highwater, cursor[0], cursor[0], cursor[1])).fetchall()]


def bootstrap_highwater(db, workspace):
    """Capture the last legacy association without interpreting unrelated page contents."""
    identifier(workspace)
    row = db.execute('SELECT MAX(id) AS id FROM contest_resources WHERE workspace_id=?', (workspace,)).fetchone()
    return row['id'] if row['id'] is not None else ''


def bootstrap_page(db, workspace, highwater, policy_version, cursor=('', 0, '')):
    """Read a bounded legacy fact page; new or changed slots arrive through the change log."""
    identifier(workspace)
    if (not isinstance(highwater, str) or len(highwater) > 240 or type(policy_version) is not int or not 1 <= policy_version <= 2 ** 31 - 1
            or not isinstance(cursor, (tuple, list)) or len(cursor) != 3 or not isinstance(cursor[0], str)
            or len(cursor[0]) > 240 or cursor[0] > highwater or type(cursor[1]) is not int or not 0 <= cursor[1] <= 2 ** 31 - 1
            or not isinstance(cursor[2], str) or len(cursor[2]) > 240):
        raise ValueError('Invalid projection bootstrap frontier')
    rows = db.execute('''SELECT fact.* FROM contest_resources association JOIN ingestion_page_facts fact
        ON fact.association_id=association.id AND fact.generation=association.desired_generation
        WHERE association.workspace_id=? AND association.id<=? AND fact.policy_version=? AND
        (association.id>? OR (association.id=? AND (fact.page>? OR (fact.page=? AND fact.stage>?))))
        ORDER BY association.id,fact.page,fact.stage LIMIT 32''',
        (workspace, highwater, policy_version, cursor[0], cursor[0], cursor[1], cursor[1], cursor[2])).fetchall()
    return [{field: row[field] for field in ('association_id', 'generation', 'page', 'stage', 'policy_version')}
        | {'fact': json.loads(row['payload'])} for row in rows]

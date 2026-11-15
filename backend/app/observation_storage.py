"""Store and verify observation content inside an existing PostgreSQL transaction."""
from dataclasses import dataclass, field
import hashlib
import json
from math import ceil

from .ingestion_storage import IngestionContention
from .observation_semantics import CANONICAL_POLICY, semantic_fingerprint
from .observation_content import (
    ObservationContent, StorageCodecError, TextBlob, TextSlot, UnresolvedObservation,
    prepare_observation, reconstruct_observation, storage_policy,
    verify_snapshot_manifest, verify_text_blob,
)


_POLICY_ID, _POLICY = storage_policy()
_POLICY_TEXT = json.dumps(_POLICY, sort_keys=True, ensure_ascii=True, separators=(',', ':'))
_SEAL = object()
_BATCH = _POLICY['maximum_slot_batch']
_MAX_BYTES = _POLICY['maximum_record_bytes']


class StorageContention(IngestionContention):
    """Abort the caller transaction without resetting its existing retry budget."""
    code = 'storage_contention'


@dataclass(frozen=True)
class PreparedStorage:
    """Carry codec-verified immutable data prepared before publication locks."""
    content: ObservationContent
    original_text: str = field(repr=False)
    template_text: str = field(repr=False)
    blob_rows: tuple = field(repr=False)
    lock_keys: tuple
    semantic_sha256: str
    seal: object = field(repr=False)


@dataclass(frozen=True)
class ObservationReadToken:
    """Fence an observation's storage and parent identity without granting source authority."""
    observation_id: int
    run_id: int
    source_id: str
    checked_at: str
    source_status: str
    binding: tuple
    original_sha256: str
    original_bytes: int
    legacy_text: str | None = field(repr=False)
    seal: object = field(repr=False)


@dataclass(frozen=True)
class LoadedObservation:
    """Return verified original bytes with an internal, non-public commit token."""
    raw: bytes = field(repr=False)
    token: ObservationReadToken


@dataclass(frozen=True)
class StoredObservation:
    """Report database-assigned event identity and representation generation."""
    observation_id: int
    storage_version: int
    storage_generation: int


def _error(code, reason):
    raise StorageCodecError(code, reason)


def _lock_key(kind, identity):
    raw = b'dentro:observation-storage-lock:v1\0' + kind.encode('ascii') + b'\0' + identity.encode('ascii')
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], 'big', signed=True)


_CONTROL_KEY = _lock_key('control', 'singleton')


def prepare_storage(raw):
    """Verify original input outside locks; preserve unsupported historical input unchanged."""
    content = prepare_observation(raw)
    if isinstance(content, UnresolvedObservation):
        return content
    original = raw.decode('utf-8') if isinstance(raw, bytes) else raw
    blobs = tuple((b.blob_sha256, b.kind, b.literal.decode('utf-8'), b.literal_bytes)
                  for b in sorted(content.blobs, key=lambda blob: blob.blob_sha256))
    keys = () if content.storage_version == 1 else (
        _lock_key('snapshot', content.snapshot_id),
        *(_lock_key('blob', b[0]) for b in blobs))
    try:
        semantic = semantic_fingerprint(json.loads(original))
    except (ValueError,UnicodeError):
        return UnresolvedObservation(raw,'storage_unsupported_input','Observation exceeds canonical JSON parsing limits')
    return PreparedStorage(content, original, content.template.decode('utf-8'), blobs, keys,semantic, _SEAL)


def _connection(db, writing=False):
    if not hasattr(db, 'raw') or not hasattr(db.raw, 'info'):
        raise ValueError('An existing PostgreSQL adapter is required')
    if writing and db.raw.info.transaction_status != 2:
        raise ValueError('Storage writes require an already-open caller transaction')


def _positive(value):
    if type(value) is not int or value < 1:
        raise ValueError('A positive observation or run ID is required')


def _try_lock(db, key, shared=False):
    function = 'pg_try_advisory_xact_lock_shared' if shared else 'pg_try_advisory_xact_lock'
    if not db.execute('SELECT '+function+'(?)', (key,)).fetchone()[0]:
        raise StorageContention('Observation content is busy; retry the whole operation within its existing budget')


def _abort(db, exc):
    db.raw.rollback()
    if getattr(exc, 'sqlstate', None) in ('55P03', '40P01'):
        raise StorageContention('Observation storage lock acquisition timed out') from exc
    if getattr(exc, 'sqlstate', None) in ('23503','23505','23514'):
        _error('storage_integrity_error', 'Database rejected inconsistent observation storage')
    raise exc


def _check_control(row):
    if (row is None or row['required_capability'] != 'observation-storage-v1'
            or row['mode'] not in ('inline_only','mixed','normalized_required','rollback_compatible')
            or row['encoding'] != 'UTF8'):
        _error('storage_unsupported_format', 'Observation storage control is unavailable or incompatible')


def _read_control(db):
    row = db.execute("SELECT c.*,current_setting('server_encoding') AS encoding FROM observation_storage_control c WHERE id=1").fetchone()
    _check_control(row)
    return row


def _control(db, prepared):
    _try_lock(db, _CONTROL_KEY, shared=True)
    row = _read_control(db)
    referenced = prepared.content.storage_version == 2 and row['mode'] in ('mixed', 'normalized_required')
    if referenced:
        policy = db.execute('''SELECT CASE WHEN octet_length(descriptor)=? THEN descriptor ELSE NULL END AS descriptor
            FROM observation_storage_policies WHERE policy_id=?''', (len(_POLICY_TEXT),_POLICY_ID)).fetchone()
        if row['write_policy_id'] != _POLICY_ID or policy is None or policy['descriptor'] != _POLICY_TEXT:
            _error('storage_unsupported_format', 'Current storage write policy is not the supported registered policy')
    return referenced


def _root(db, snapshot_id):
    row = db.execute('''SELECT r.snapshot_id,r.format_version,r.codec_version,r.policy_id,r.original_sha256,
        r.original_bytes,r.template_sha256,r.template_bytes,r.slot_count,octet_length(r.template) AS actual_template_bytes,
        CASE WHEN octet_length(r.template)<=? THEN r.template ELSE NULL END AS template,
        CASE WHEN octet_length(p.descriptor)=? THEN p.descriptor ELSE NULL END AS policy_descriptor,
        (SELECT count(*) FROM observation_snapshot_strings s WHERE s.snapshot_id=r.snapshot_id) AS actual_slots
        FROM observation_snapshots r LEFT JOIN observation_storage_policies p ON p.policy_id=r.policy_id
        WHERE r.snapshot_id=?''', (_MAX_BYTES,len(_POLICY_TEXT),snapshot_id)).fetchone()
    if row is None:
        _error('storage_unavailable', 'Required observation snapshot is missing')
    if (row['policy_id'] != _POLICY_ID or row['policy_descriptor'] != _POLICY_TEXT
            or row['format_version'] != 2 or row['codec_version'] != 1):
        _error('storage_unsupported_format', 'Stored snapshot policy or codec is unsupported')
    if not 1 <= row['slot_count'] <= _POLICY['maximum_slots'] or row['actual_slots'] != row['slot_count']:
        _error('storage_integrity_error', 'Stored snapshot manifest is incomplete')
    if row['template'] is None or not 1 <= row['original_bytes'] <= _MAX_BYTES:
        _error('storage_budget_exceeded', 'Stored snapshot exceeds the bounded read budget')
    if row['actual_template_bytes'] != row['template_bytes']:
        _error('storage_integrity_error', 'Stored template length is inconsistent')
    return row


def _slots(db, snapshot_id, count):
    result, after = [], -1
    for _ in range(ceil(count / _BATCH)):
        rows = db.execute('''SELECT ordinal,byte_offset,json_pointer,blob_sha256 FROM observation_snapshot_strings
            WHERE snapshot_id=? AND ordinal>? ORDER BY ordinal LIMIT ?''', (snapshot_id, after, _BATCH)).fetchall()
        if not rows:
            _error('storage_unavailable', 'Required observation string slots are missing')
        result.extend(TextSlot(r['ordinal'], r['byte_offset'], r['json_pointer'], r['blob_sha256']) for r in rows)
        after = max(row['ordinal'] for row in rows)
    if len(result) != count:
        _error('storage_integrity_error', 'Stored string count changed')
    return tuple(sorted(result,key=lambda slot:slot.ordinal))


def _blob_rows(db, slots, original_bytes):
    hashes = sorted({slot.blob_sha256 for slot in slots})
    result, remaining = [], original_bytes
    for start in range(0, len(hashes), _POLICY['maximum_blob_batch']):
        keys = hashes[start:start + _POLICY['maximum_blob_batch']]
        rows = db.execute('''SELECT blob_sha256,kind,literal_bytes,octet_length(literal) AS actual_bytes,
            sum(octet_length(literal)) OVER () AS batch_bytes,
            CASE WHEN sum(octet_length(literal)) OVER ()<=? AND octet_length(literal)=literal_bytes
            THEN literal ELSE NULL END AS literal FROM observation_text_blobs
            WHERE blob_sha256 IN ('''+','.join('?' for _ in keys)+')', (remaining,*keys)).fetchall()
        for row in rows:
            if row['batch_bytes'] > remaining:
                _error('storage_budget_exceeded', 'Stored blob bodies exceed the original byte budget')
            if row['actual_bytes'] != row['literal_bytes']:
                _error('storage_integrity_error', 'Stored blob length is inconsistent')
        remaining -= sum(row['actual_bytes'] for row in rows)
        result.extend(TextBlob(r['blob_sha256'], r['literal'].encode('utf-8'), r['literal_bytes'], r['kind']) for r in rows)
    return tuple(result)


def _same_root(row, prepared):
    c = prepared.content
    actual = (row['snapshot_id'], row['original_sha256'], row['original_bytes'], row['template'],
              row['template_sha256'], row['template_bytes'], row['slot_count'])
    wanted = (c.snapshot_id, c.original_sha256, c.original_bytes, prepared.template_text,
              c.template_sha256, len(c.template), len(c.slots))
    if actual != wanted:
        _error('storage_integrity_error', 'Existing snapshot identity has different bytes or metadata')


def _bulk(db, statement, rows, width):
    placeholders = ','.join('('+','.join('?' for _ in range(width))+')' for _ in rows)
    return db.execute(statement.replace('{values}', placeholders), tuple(value for row in rows for value in row))


def _intern_blobs(db, prepared, existing):
    for start in range(0, len(prepared.blob_rows), _POLICY['maximum_blob_batch']):
        rows = prepared.blob_rows[start:start + _POLICY['maximum_blob_batch']]
        if not existing:
            missing = db.execute('''SELECT 1 FROM observation_snapshot_strings s
                LEFT JOIN observation_text_blobs b ON b.blob_sha256=s.blob_sha256
                WHERE s.blob_sha256 IN ('''+','.join('?' for _ in rows)+''') AND b.blob_sha256 IS NULL LIMIT 1''',
                tuple(row[0] for row in rows)).fetchone()
            if missing is not None:
                _error('storage_unavailable', 'A retained snapshot already references a missing blob')
            _bulk(db, '''INSERT INTO observation_text_blobs(blob_sha256,kind,literal,literal_bytes)
                VALUES {values} ON CONFLICT DO NOTHING''', rows, 4)
        check = _bulk(db, '''SELECT count(*) AS count,bool_and(b.kind=v.kind AND b.literal_bytes=v.size
            AND CASE WHEN octet_length(b.literal)=v.size
            THEN convert_to(b.literal,'UTF8')=convert_to(v.literal,'UTF8') ELSE false END) AS equal
            FROM observation_text_blobs b JOIN (VALUES {values}) v(hash,kind,literal,size)
            ON b.blob_sha256=v.hash''', rows, 4).fetchone()
        if check['count'] != len(rows):
            _error('storage_unavailable', 'Referenced snapshot has missing text blobs')
        if check['equal'] is not True:
            _error('storage_integrity_error', 'Stored blob identity has different bytes or kind')


def _intern_snapshot(db, prepared):
    c = prepared.content
    for key in prepared.lock_keys:
        _try_lock(db, key)
    identities = db.execute('''SELECT snapshot_id FROM observation_snapshots WHERE snapshot_id=?
        OR (policy_id=? AND original_sha256=?)''', (c.snapshot_id,c.policy_id,c.original_sha256)).fetchall()
    if any(row['snapshot_id'] != c.snapshot_id for row in identities):
        _error('storage_integrity_error', 'Original payload has a conflicting snapshot representation')
    exists = bool(identities)
    if not exists and db.execute('SELECT 1 FROM source_observations WHERE payload_snapshot_id=? LIMIT 1',
                                (c.snapshot_id,)).fetchone() is not None:
        _error('storage_unavailable', 'An observation already references the missing snapshot')
    if exists:
        _same_root(_root(db, c.snapshot_id), prepared)
        if _slots(db, c.snapshot_id, len(c.slots)) != c.slots:
            _error('storage_integrity_error', 'Existing snapshot manifest has different slots')
    _intern_blobs(db, prepared, exists)
    if not exists:
        db.execute('''INSERT INTO observation_snapshots(snapshot_id,format_version,codec_version,policy_id,
            original_sha256,original_bytes,template,template_sha256,template_bytes,slot_count)
            VALUES (?,2,1,?,?,?,?,?,?,?)''', (c.snapshot_id, c.policy_id, c.original_sha256, c.original_bytes,
            prepared.template_text, c.template_sha256, len(c.template), len(c.slots)))
        for start in range(0, len(c.slots), _BATCH):
            rows = [(c.snapshot_id,s.ordinal,s.byte_offset,s.json_pointer,s.blob_sha256) for s in c.slots[start:start+_BATCH]]
            _bulk(db, 'INSERT INTO observation_snapshot_strings VALUES {values}', rows, 5)


def _bind(db, prepared, run_id, expected, referenced):
    c = prepared.content
    if referenced:
        _intern_snapshot(db, prepared)
        fields = (prepared.template_text, 2, c.policy_id, c.original_sha256, c.template_sha256, c.snapshot_id)
    else:
        if expected is not None and expected.binding[0] == 2:
            _error('storage_unsupported_format', 'Reverse conversion requires its reviewed migration worker')
        fields = (prepared.original_text, 1, None, None, None, None)
    if expected is not None and (expected.binding[0]==1 and not referenced or
            referenced and expected.binding==(2,expected.binding[1],c.policy_id,c.original_sha256,c.template_sha256,c.snapshot_id)):
        return StoredObservation(expected.observation_id,expected.binding[0],expected.binding[1])
    columns = 'payload,payload_storage_version,payload_storage_policy_id,original_payload_sha256,payload_projection_sha256,payload_snapshot_id'
    returning = ' RETURNING id,payload_storage_version,payload_storage_generation'
    if expected is None:
        row = db.execute('INSERT INTO source_observations(run_id,'+columns+') VALUES (?,?,?,?,?,?,?)'+returning,
                         (run_id,*fields)).fetchone()
    else:
        row = db.execute('UPDATE source_observations SET '+','.join(name+'=?' for name in columns.split(','))+
                         ' WHERE id=?'+returning, (*fields,expected.observation_id)).fetchone()
    if row is None:
        _error('storage_changed', 'Observation disappeared before binding')
    return StoredObservation(row['id'], row['payload_storage_version'], row['payload_storage_generation'])


def _listing_key(db, prepared, stored):
    values = (stored.observation_id,stored.storage_generation,CANONICAL_POLICY,
              prepared.content.original_sha256,prepared.content.original_bytes,prepared.semantic_sha256)
    db.execute('INSERT INTO observation_listing_keys VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING',values)
    row = db.execute('''SELECT original_sha256,original_bytes,semantic_sha256 FROM observation_listing_keys
        WHERE observation_id=? AND storage_generation=? AND canonical_policy=?''',values[:3]).fetchone()
    if row is None or tuple(row.values()) != values[3:]:
        _error('storage_integrity_error','Observation listing key conflicts with its prepared bytes')


def store_observation(db, prepared, run_id, expected=None):
    """Atomically insert or losslessly rebind prepared content; never commit the caller transaction."""
    _connection(db, writing=True)
    _positive(run_id)
    if not isinstance(prepared, PreparedStorage) or prepared.seal is not _SEAL:
        raise ValueError('Use prepare_storage before entering publication locks')
    if expected is not None:
        _token(expected)
        if (expected.run_id != run_id or expected.original_sha256 != prepared.content.original_sha256
                or expected.original_bytes != prepared.content.original_bytes):
            raise ValueError('Storage conversion must preserve the original event bytes and run')
    try:
        timeout = db.execute('''SELECT current_setting('lock_timeout') AS previous,
            (SELECT setting::integer FROM pg_settings WHERE name='lock_timeout') AS milliseconds''').fetchone()
        ceiling = 1000 if timeout['milliseconds'] == 0 else min(1000,timeout['milliseconds'])
        db.execute("SELECT set_config('lock_timeout',?,true)", (str(ceiling),))
        from .observation_write import restricted_writer, write_restricted
        if restricted_writer(db):
            result = write_restricted(db, prepared, run_id, expected)
            _listing_key(db, prepared, result)
            db.execute("SELECT set_config('lock_timeout',?,true)", (timeout['previous'],))
            return result
        referenced = _control(db, prepared)
        if expected is not None:
            _recheck(db, expected, update=True)
        else:
            parent = db.execute('SELECT id FROM source_runs WHERE id=? FOR SHARE NOWAIT', (run_id,)).fetchone()
            if parent is None:
                _error('storage_changed', 'Observation parent run is missing')
        result = _bind(db, prepared, run_id, expected, referenced)
        _listing_key(db, prepared, result)
        db.execute("SELECT set_config('lock_timeout',?,true)", (timeout['previous'],))
        return result
    except Exception as exc:
        _abort(db, exc)


_BINDING_COLUMNS = ('payload_storage_version','payload_storage_generation','payload_storage_policy_id',
                    'original_payload_sha256','payload_projection_sha256','payload_snapshot_id')


def restore_inline_observation(db, prepared, expected, migration_id):
    """Restore verified original bytes only from the unchanged, migration-pinned referenced binding."""
    _connection(db, writing=True)
    _token(expected)
    if not isinstance(migration_id, str) or not 1 <= len(migration_id) <= 240:
        raise ValueError('An explicit rollback pin owner is required')
    if not isinstance(prepared, PreparedStorage) or prepared.seal is not _SEAL:
        raise ValueError('Use prepare_storage before rollback locks')
    c = prepared.content
    if (expected.binding[0] != 2 or c.storage_version != 2 or expected.binding[5] != c.snapshot_id
            or expected.original_sha256 != c.original_sha256 or expected.original_bytes != c.original_bytes):
        raise ValueError('Rollback must retain the exact pinned snapshot and original event bytes')
    try:
        timeout = db.execute('''SELECT current_setting('lock_timeout') AS previous,
            (SELECT setting::integer FROM pg_settings WHERE name='lock_timeout') AS milliseconds''').fetchone()
        ceiling = 100 if timeout['milliseconds'] == 0 else min(100, timeout['milliseconds'])
        db.execute("SELECT set_config('lock_timeout',?,true)", (str(ceiling),))
        from .observation_write import restricted_writer, write_restricted
        if restricted_writer(db):
            result = write_restricted(db, prepared, expected.run_id, expected, migration_id)
            _listing_key(db, prepared, result)
            db.execute("SELECT set_config('lock_timeout',?,true)", (timeout['previous'],))
            return result
        _try_lock(db, _CONTROL_KEY, shared=True)
        if _read_control(db)['mode'] != 'rollback_compatible':
            _error('storage_unsupported_format', 'Reverse conversion requires rollback-compatible mode')
        _recheck(db, expected, update=True)
        if db.execute('''SELECT 1 FROM observation_storage_pins WHERE snapshot_id=?
            AND owner_kind='migration' AND owner_id=? FOR SHARE NOWAIT''', (c.snapshot_id, migration_id)).fetchone() is None:
            _error('storage_unavailable', 'Rollback snapshot is not pinned by this migration')
        # An existing referenced binding prevents this verifier from recreating
        # missing content; corrupted shared bytes must remain an explicit error.
        _intern_snapshot(db, prepared)
        row = db.execute('''UPDATE source_observations SET payload=?,payload_storage_version=1,
            payload_storage_policy_id=NULL,original_payload_sha256=NULL,payload_projection_sha256=NULL,
            payload_snapshot_id=NULL WHERE id=? RETURNING id,payload_storage_version,payload_storage_generation''',
            (prepared.original_text, expected.observation_id)).fetchone()
        if row is None:
            _error('storage_changed', 'Rollback observation disappeared')
        stored = StoredObservation(row['id'], row['payload_storage_version'], row['payload_storage_generation'])
        _listing_key(db, prepared, stored)
        db.execute("SELECT set_config('lock_timeout',?,true)", (timeout['previous'],))
        return stored
    except Exception as exc:
        _abort(db, exc)


def _row(db, observation_id, source_id):
    row = db.execute('''SELECT o.id AS observation_id,o.run_id,r.source_id,r.checked_at,r.status AS source_status,
        o.payload_storage_version,o.payload_storage_generation,o.payload_storage_policy_id,
        o.original_payload_sha256,o.payload_projection_sha256,o.payload_snapshot_id,octet_length(o.payload) AS physical_bytes,
        c.mode,c.required_capability,current_setting('server_encoding') AS encoding,
        CASE WHEN octet_length(o.payload)<=? THEN o.payload ELSE NULL END AS physical_payload
        FROM source_observations o JOIN source_runs r ON r.id=o.run_id
        LEFT JOIN observation_storage_control c ON c.id=1 WHERE o.id=? AND r.source_id=?''',
        (_MAX_BYTES,observation_id,source_id)).fetchone()
    if row is None:
        _error('storage_unavailable', 'Observation is unavailable in this source context')
    _check_control(row)
    if row['physical_bytes'] > _MAX_BYTES:
        _error('storage_budget_exceeded', 'Observation exceeds the bounded read budget')
    return row


def _token(token):
    if not isinstance(token, ObservationReadToken) or token.seal is not _SEAL:
        raise ValueError('A verified internal observation read token is required')
    _positive(token.observation_id)
    _positive(token.run_id)
    if not isinstance(token.binding,tuple) or len(token.binding) != len(_BINDING_COLUMNS):
        raise ValueError('A complete observation storage binding is required')


def _matches(db, token, locking=False, update=False):
    query = 'SELECT id FROM source_observations WHERE id=? AND run_id=?'
    params = [token.observation_id, token.run_id]
    for name, value in zip(_BINDING_COLUMNS, token.binding):
        query += ' AND '+name+' IS NOT DISTINCT FROM ?'
        params.append(value)
    if token.legacy_text is not None:
        query += " AND CASE WHEN octet_length(payload)=? THEN convert_to(payload,'UTF8')=convert_to(CAST(? AS TEXT),'UTF8') ELSE false END"
        params.extend((token.original_bytes,token.legacy_text))
    if locking:
        query += ' FOR UPDATE NOWAIT' if update else ' FOR SHARE NOWAIT'
    if db.execute(query, tuple(params)).fetchone() is None:
        return False
    parent = '''SELECT r.id FROM source_runs r JOIN observation_storage_control c ON c.id=1
        WHERE r.id=? AND r.source_id=? AND r.checked_at=? AND r.status=?
        AND c.required_capability='observation-storage-v1'
        AND c.mode IN ('inline_only','mixed','normalized_required','rollback_compatible')'''
    if locking:
        parent += ' FOR SHARE OF r NOWAIT'
    return db.execute(parent, (token.run_id,token.source_id,token.checked_at,token.source_status)).fetchone() is not None


def _recheck(db, token, update=False):
    if not _matches(db, token, locking=True, update=update):
        _error('storage_changed', 'Observation or parent identity changed after its verified read')


def recheck_observation(db, token):
    """Recheck a verified storage token; callers must also retain canonical evidence and lease fences."""
    _connection(db, writing=True)
    _token(token)
    try:
        from .observation_write import restricted_writer, fence_restricted
        if restricted_writer(db):
            fence_restricted(db, token)
            return
        _try_lock(db,_CONTROL_KEY,shared=True)
        _read_control(db)
        _recheck(db, token)
    except Exception as exc:
        _abort(db, exc)


def _load_content(db, row):
    root = _root(db, row['payload_snapshot_id'])
    if (root['policy_id'],root['original_sha256'],root['template_sha256'],root['template']) != (
            row['payload_storage_policy_id'],row['original_payload_sha256'],row['payload_projection_sha256'],row['physical_payload']):
        _error('storage_integrity_error', 'Observation binding does not match its snapshot')
    slots = _slots(db, root['snapshot_id'], root['slot_count'])
    content = ObservationContent(2,root['codec_version'],root['policy_id'],root['original_sha256'],root['original_bytes'],
        root['template'].encode('utf-8'),root['template_sha256'],slots,_blob_rows(db,slots,root['original_bytes']),root['snapshot_id'])
    return reconstruct_observation(content)


def load_observation(db, observation_id, source_id):
    """Load by observation and source context, never by an arbitrary content digest."""
    _connection(db)
    _positive(observation_id)
    if not isinstance(source_id,str) or not source_id or len(source_id)>240:
        raise ValueError('An explicit source context is required')
    row = _row(db, observation_id, source_id)
    version = row['payload_storage_version']
    if type(version) is not int or version not in (1,2):
        _error('storage_unsupported_format', 'Observation storage format is unsupported')
    if version == 1 and row['payload_snapshot_id'] is not None:
        _error('storage_integrity_error', 'Inline observation has an inconsistent referenced binding')
    raw = row['physical_payload'].encode('utf-8')
    original_sha = hashlib.sha256(raw).hexdigest() if version == 1 else row['original_payload_sha256']
    token = ObservationReadToken(observation_id,row['run_id'],source_id,row['checked_at'],row['source_status'],
        tuple(row[name] for name in _BINDING_COLUMNS),original_sha,len(raw) if version == 1 else 0,
        row['physical_payload'] if version == 1 else None,_SEAL)
    try:
        if version == 2:
            raw = _load_content(db,row)
            token = ObservationReadToken(observation_id,row['run_id'],source_id,row['checked_at'],row['source_status'],
                token.binding,original_sha,len(raw),None,_SEAL)
    except StorageCodecError:
        if not _matches(db,token):
            _error('storage_changed', 'Observation binding changed during content retrieval')
        raise
    if not _matches(db,token):
        _error('storage_changed', 'Observation changed during its verified read')
    return LoadedObservation(raw,token)


def _without_pages(payload):
    payload['documents'] = [{**{key:value for key,value in doc.items() if key!='pages'},
                             'extracted_pages':len(doc.get('pages',[]))} for doc in payload.get('documents',[])]
    return payload


def _review_referenced(db,row):
    root = _root(db,row['payload_snapshot_id'])
    if (root['policy_id'],root['original_sha256'],root['template_sha256'],root['template']) != (
            row['payload_storage_policy_id'],row['original_payload_sha256'],row['payload_projection_sha256'],row['physical_payload']):
        _error('storage_integrity_error','Review binding differs from its snapshot')
    slots = _slots(db,root['snapshot_id'],root['slot_count'])
    manifest = ObservationContent(2,root['codec_version'],root['policy_id'],root['original_sha256'],root['original_bytes'],
        root['template'].encode(),root['template_sha256'],slots,(),root['snapshot_id'])
    verify_snapshot_manifest(manifest)
    selected = tuple(s for s in slots if '/pages/' not in s.json_pointer)
    blobs = {b.blob_sha256:verify_text_blob(b) for b in _blob_rows(db,selected,root['original_bytes'])}
    payload = json.loads(root['template'])
    for slot in selected:
        if slot.blob_sha256 not in blobs:
            _error('storage_unavailable','Returned review text is unavailable')
        parts = slot.json_pointer.split('/')[1:]
        target = payload
        for part in parts[:-1]:
            target = target[int(part)] if isinstance(target,list) else target[part]
        target[parts[-1]] = blobs[slot.blob_sha256]
    return _without_pages(payload)


def load_review_payload(db, observation_id, source_id):
    """Verify review metadata and returned text while excluding page bodies; never issue a full-content token."""
    _connection(db)
    _positive(observation_id)
    if not isinstance(source_id,str) or not source_id or len(source_id)>240:
        raise ValueError('An explicit source context is required')
    row = _row(db,observation_id,source_id)
    if row['payload_storage_version']==1:
        return _without_pages(json.loads(load_observation(db,observation_id,source_id).raw))
    if row['payload_storage_version']!=2:
        _error('storage_unsupported_format','Unsupported review storage format')
    token = ObservationReadToken(observation_id,row['run_id'],source_id,row['checked_at'],row['source_status'],
        tuple(row[name] for name in _BINDING_COLUMNS),row['original_payload_sha256'],0,None,_SEAL)
    try:
        result = _review_referenced(db,row)
    except StorageCodecError:
        if not _matches(db,token):
            _error('storage_changed','Review input changed during metadata hydration')
        raise
    if not _matches(db,token):
        _error('storage_changed','Review input changed during metadata hydration')
    return result

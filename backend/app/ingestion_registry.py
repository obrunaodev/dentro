"""Track reader readiness and coverage against stable existing-registry identities."""
import json
import time

from .ingestion_storage import encode, identifier, identity

READER_STATES = ('unconfigured', 'navigation_only', 'enumeration_ready', 'broken', 'unsupported')


def synchronize_channel(db, entry):
    """Retain a channel and old source aliases when its evidenced endpoint or reader changes."""
    source_id = identifier(entry['id'])
    channel_id = 'channel:' + identity({'registry_source': source_id})
    from collectors.registry import validate_source
    definition = validate_source(entry['definition']) if entry.get('definition') is not None else None
    aliases = {source_id}
    if definition is not None:
        aliases.add(identifier(definition['id']))
    fingerprint = _reader_fingerprint(definition)
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    _lock_aliases(db, aliases)
    if hasattr(db, 'raw'):
        db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', ('channel:' + source_id,))
    previous = db.execute('SELECT * FROM ingestion_reader_states WHERE channel_id=?' + suffix, (channel_id,)).fetchone()
    changed = previous is not None and previous['fingerprint'] != fingerprint
    revision = 1 if previous is None else previous['reader_revision'] + int(changed)
    payload = {'registry_source_id': source_id, 'url': entry['url'], 'geography': entry['geography'],
               'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'role': entry['kind']}
    db.execute('''INSERT INTO ingestion_channels(id,payload,reader_revision) VALUES (?,?,?)
        ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,reader_revision=excluded.reader_revision''',
        (channel_id, encode(payload), revision))
    ambiguous = [alias for alias in sorted(aliases) if _claim_alias(db, alias, channel_id)]
    if previous is None or changed:
        db.execute('''INSERT INTO ingestion_reader_states VALUES (?,?,?,?,?,?)
            ON CONFLICT(channel_id) DO UPDATE SET reader_revision=excluded.reader_revision,state=excluded.state,
            fingerprint=excluded.fingerprint,receipt=excluded.receipt,updated_at=excluded.updated_at''',
            (channel_id, revision, 'unconfigured', fingerprint, encode({'reason': 'reader_requires_validation'}), int(time.time())))
    for alias in ambiguous:
        db.execute("""UPDATE ingestion_reader_states SET state='unconfigured',receipt=?,updated_at=?
            WHERE fingerprint=? AND channel_id IN (SELECT channel_id FROM ingestion_channel_alias_claims WHERE source_id=?)""",
            (encode({'reason': 'ambiguous_registry_alias', 'alias': alias}), int(time.time()), fingerprint, alias))
    return channel_id, revision


def _lock_aliases(db, aliases):
    # Take shared alias identities before reader rows so concurrent sources cannot
    # hold their own reader while waiting to invalidate one another.
    if hasattr(db, 'raw'):
        for alias in sorted(aliases):
            db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', ('channel-alias:' + alias,))


def _claim_alias(db, alias, channel):
    existing = db.execute('SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?', (alias,)).fetchone()
    claims = {channel} if existing is None else {channel, existing['channel_id']}
    db.executemany('INSERT INTO ingestion_channel_alias_claims VALUES (?,?) ON CONFLICT DO NOTHING',
                   [(alias, value) for value in sorted(claims)])
    # Keep the old mapping for audit; a contested alias cannot be used as a reader.
    db.execute('INSERT INTO ingestion_channel_aliases VALUES (?,?) ON CONFLICT DO NOTHING', (alias, channel))
    return _ambiguous_alias(db, alias)


def _ambiguous_alias(db, alias):
    return len(db.execute('SELECT channel_id FROM ingestion_channel_alias_claims WHERE source_id=? LIMIT 2', (alias,)).fetchall()) > 1


def reader_status(db, source_id):
    """Read separate technical readiness without changing publisher authority."""
    identifier(source_id)
    if _ambiguous_alias(db, source_id):
        return {'state': 'unconfigured', 'channel_id': None, 'reader_revision': None,
                'receipt': {'reason': 'ambiguous_registry_alias', 'alias': source_id}}
    row = db.execute('''SELECT r.* FROM ingestion_channel_aliases a JOIN ingestion_reader_states r
        ON r.channel_id=a.channel_id WHERE a.source_id=?''', (source_id,)).fetchone()
    if row is None:
        return {'state': 'unconfigured', 'channel_id': None, 'reader_revision': None, 'receipt': {}}
    return {**dict(row), 'receipt': json.loads(row['receipt'])}


def _reader_fingerprint(definition):
    return identity({'recipe': None if definition is None else {key: value for key, value in definition.items()
        if key not in ('id', 'label', 'enabled', 'registry_id', 'research_context')}})


def bind_observed_channel(db, source_id, definition):
    """Bind account-derived source aliases only to the matching current registry recipe."""
    from collectors.registry import validate_source
    from .ingestion_routes import RouteChanged
    if not isinstance(definition, dict) or 'registry_id' not in definition:
        return
    row = db.execute('SELECT payload FROM registry_sources WHERE id=?', (definition['registry_id'],)).fetchone()
    if row is None:
        return
    synchronize_channel(db, json.loads(row['payload']))
    current = reader_status(db, definition['registry_id'])
    if (current['channel_id'] is None or current['receipt'].get('reason') == 'ambiguous_registry_alias'
            or _ambiguous_alias(db, source_id)):
        raise RouteChanged('Registry reader alias has competing publisher claims')
    if current['fingerprint'] != _reader_fingerprint(validate_source(definition)):
        return
    old = db.execute('SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?', (source_id,)).fetchone()
    if old is not None and old['channel_id'] != current['channel_id']:
        raise RouteChanged('Observed source alias has conflicting channel ownership')
    db.execute('INSERT INTO ingestion_channel_aliases VALUES (?,?) ON CONFLICT DO NOTHING', (source_id, current['channel_id']))


def validate_reader_result(db, entry, result):
    """Record a probe result; a readable PDF or navigation page cannot prove enumeration."""
    if not isinstance(result, dict) or not isinstance(result.get('status'), str):
        raise ValueError('Invalid reader validation result')
    channel, revision = synchronize_channel(db, entry)
    definition = entry.get('definition')
    typed = definition is not None and any(key in definition['config'] for key in ('record_reader', 'record_mapping'))
    if result['status'] in ('blocked', 'needs_ocr'):
        state = 'broken'
    elif result['status'] in ('unsupported', 'document_only'):
        state = 'unsupported'
    elif typed and result.get('enumeration_verified') is True:
        state = 'enumeration_ready'
    elif result['status'] in ('sample_validated', 'navigation_validated'):
        state = 'navigation_only'
    else:
        state = 'unconfigured'
    aliases = [entry['id']]
    from collectors.registry import validate_source
    if definition is not None:
        aliases.append(validate_source(definition)['id'])
    if any(_ambiguous_alias(db, alias) for alias in aliases):
        state = 'unconfigured'
        result = {'reason': 'ambiguous_registry_alias', 'probe': result}
    db.execute('UPDATE ingestion_reader_states SET state=?,receipt=?,updated_at=? WHERE channel_id=? AND reader_revision=?',
               (state, encode(result), int(time.time()), channel, revision))
    return state


def retain_listing_coverage(db, run):
    """Retain page receipts separately from edition indexing and candidate processing."""
    source = identifier(run['source'])
    bind_observed_channel(db, source, run.get('source_definition'))
    reader = reader_status(db, source)
    if reader['channel_id'] is None:
        return
    batch = run.get('search_batch')
    if not isinstance(batch, dict) or 'requested_window' not in batch:
        return
    definition = run['source_definition']
    scope = identity({'geography': definition['geography'], 'context': definition.get('research_context', {})})
    window = encode(batch['requested_window'])
    keys = (reader['channel_id'], reader['reader_revision'], scope, window)
    for page in batch['pages']:
        request = page.get('request_cursor')
        if request is None:
            continue
        following = page['next_cursor']
        terminal = page.get('exhaustion') in ('explicit_end', 'reconciled_total')
        valid = following is not None and _cursor_key(following) != _cursor_key(request) or following is None and terminal
        db.execute('''INSERT INTO ingestion_coverage_pages VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(channel_id,reader_revision,scope_hash,window_key,cursor_key) DO UPDATE SET
            next_key=excluded.next_key,state=excluded.state,payload=excluded.payload''',
            (*keys, _cursor_key(request), _cursor_key(following) if following is not None else None,
             'complete' if valid else 'blocked', encode(page)))
    first = {'start_date': batch['requested_window']['from_date'], 'end_date': batch['requested_window']['to_date'],
             'page': definition['config'].get('pagination', {}).get('start', 1)}
    if definition['config'].get('date_partition') == 'day':
        first['publication_date'] = first['start_date']
    elif definition['config'].get('date_partition')=='month':
        from collectors.date_partitions import monthly_cursor
        first=monthly_cursor(first)
    state, counts = _coverage_chain(db, keys, _cursor_key(first))
    if reader['state'] != 'enumeration_ready' or batch.get('failure'):
        state = 'blocked'
    kind = ('institution_directory' if definition['config'].get('authority_directory') is True else
            'concurso_page' if definition['config'].get('record_reader', {}).get('self_link') is True else 'publication_listing')
    payload = {'latest_batch': batch, 'chain': counts, 'reader_state': reader['state'], 'national_coverage_verified': False,
        'inventory_kind': kind}
    db.execute('''INSERT INTO ingestion_coverage VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(channel_id,reader_revision,scope_hash,window_key,stage) DO UPDATE SET
        state=excluded.state,payload=excluded.payload,updated_at=excluded.updated_at''',
        (reader['channel_id'], reader['reader_revision'], scope, window, 'listing_enumeration',
         state, encode(payload), int(time.time())))


def _cursor_key(cursor):
    return identity({key: value for key, value in cursor.items()
        if key not in ('source', 'listing_cache', 'previous_page_sha256')})


def audit_listing_identities(db, run):
    """Check the exact completed page chain for repeated or unprovable identities."""
    batch = run.get('search_batch', {})
    if batch.get('listing_complete') is not True or batch.get('blocked'):
        return None
    if len(batch.get('pages', [])) != 1:
        return 'pagination_identity_chain_unproven'
    page = batch['pages'][0]
    definition = run['source_definition']
    reader = reader_status(db, identifier(run['source']))
    if reader['channel_id'] is None:
        return 'pagination_history_missing'
    scope = identity({'geography': definition['geography'], 'context': definition.get('research_context', {})})
    window = encode(batch['requested_window'])
    keys = (reader['channel_id'], reader['reader_revision'], scope, window)
    first = {'start_date': batch['requested_window']['from_date'], 'end_date': batch['requested_window']['to_date'],
             'page': definition['config'].get('pagination', {}).get('start', 1)}
    if definition['config'].get('date_partition') == 'day':
        first['publication_date'] = first['start_date']
    elif definition['config'].get('date_partition')=='month':
        from collectors.date_partitions import monthly_cursor
        first=monthly_cursor(first)
    current, target = _cursor_key(first), _cursor_key(page['request_cursor'])
    visited, identities = set(), set()
    while current != target:
        if current in visited or len(visited) >= 1000:
            return 'pagination_identity_chain_unproven'
        visited.add(current)
        row = db.execute('''SELECT next_key,state,payload FROM ingestion_coverage_pages WHERE
            channel_id=? AND reader_revision=? AND scope_hash=? AND window_key=? AND cursor_key=?''',
            (*keys, current)).fetchone()
        if row is None or row['state'] != 'complete' or row['next_key'] is None:
            return 'pagination_history_missing'
        reason = _include_listing_identities(json.loads(row['payload']), identities)
        if reason:
            return reason
        current = row['next_key']
    return _include_listing_identities(page, identities)


def _include_listing_identities(page, identities):
    keys = page.get('record_keys')
    if (not isinstance(keys, list) or any(not isinstance(key, str) for key in keys)
            or type(page.get('identity_rows')) is not int):
        return 'pagination_history_missing'
    if page['identity_rows'] != len(keys) or len(set(keys)) != len(keys) or identities.intersection(keys):
        return 'publisher_duplicate_records'
    if len(identities) + len(keys) > 100000:
        return 'pagination_identity_budget_exhausted'
    identities.update(keys)
    return None


def _coverage_chain(db, keys, current):
    seen = set()
    while current is not None and len(seen) < 5000:
        if current in seen:
            return 'blocked', {'pages': len(seen), 'reason': 'repeated_cursor'}
        seen.add(current)
        row = db.execute('''SELECT next_key,state FROM ingestion_coverage_pages WHERE
            channel_id=? AND reader_revision=? AND scope_hash=? AND window_key=? AND cursor_key=?''', (*keys, current)).fetchone()
        if row is None:
            return 'partial', {'pages': len(seen) - 1, 'reason': 'missing_continuation_receipt'}
        if row['state'] == 'blocked':
            return 'blocked', {'pages': len(seen) - 1, 'reason': 'reader_did_not_prove_continuation'}
        current = row['next_key']
    return ('bounded_complete' if current is None else 'partial'), {'pages': len(seen), 'reason': None if current is None else 'coverage_chain_budget'}


def backfill_channels(repo, after='', limit=100):
    """Backfill existing registry aliases in bounded keyset batches without activating readers."""
    from .ingestion_storage import transaction
    if not isinstance(after, str) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid channel backfill cursor')
    with transaction(repo) as db:
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        rows = db.execute('SELECT id,payload FROM registry_sources WHERE id>? ORDER BY id LIMIT ?' + suffix, (after, limit)).fetchall()
        entries = [json.loads(row['payload']) for row in rows]
        aliases = {entry['id'] for entry in entries}
        from collectors.registry import validate_source
        aliases.update(validate_source(entry['definition'])['id'] for entry in entries if entry.get('definition') is not None)
        # Registry order and recipe-alias order differ; lock the whole batch before
        # touching any reader, including when two batches contain crossed duplicates.
        _lock_aliases(db, aliases)
        for entry in entries:
            synchronize_channel(db, entry)
            from .ingestion_employers import index_employer
            index_employer(db, entry)
        ambiguous = db.execute('''SELECT COUNT(*) FROM (SELECT source_id FROM ingestion_channel_alias_claims
            GROUP BY source_id HAVING COUNT(*)>1) contested''').fetchone()[0]
    return {'after': rows[-1]['id'] if rows else after, 'processed': len(rows), 'complete': len(rows) < limit,
            'ambiguous_aliases': ambiguous}

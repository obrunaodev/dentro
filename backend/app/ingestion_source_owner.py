"""Keep new account queries on their verified channel's explicitly activated ingestion owner."""
import json
import time

from collectors.registry import validate_source
from .ingestion_authority import qualified_definition, require_authority
from .ingestion_registry import bind_observed_channel, reader_status
from .ingestion_routes import RouteChanged, _lock_routes, capture_routes
from .ingestion_storage import encode, identifier, transaction


def source_owner(repo, source, definition):
    """Inherit an activated channel alias, preserving explicit stops and blocking silent legacy fallback."""
    identifier(source)
    if not isinstance(definition, dict):
        raise ValueError('Invalid source owner definition')
    try:
        with transaction(repo) as db:
            own = db.execute('SELECT mode FROM ingestion_routes WHERE id=?', ('source:' + source,)).fetchone()
            shared = db.execute("SELECT mode FROM ingestion_routes WHERE id='shared-resources'").fetchone()
            shared_mode = shared['mode'] if shared is not None else 'legacy'
            if own is not None:
                return _existing_owner(db, source, own['mode'], shared_mode)
            if shared_mode == 'legacy':
                db.execute('DELETE FROM ingestion_dispatch_blocks WHERE source_id=?', (source,))
                return 'legacy'
            if shared_mode != 'v2':
                raise RouteChanged('Shared processing route is paused or awaiting activation')
            registry = definition.get('registry_id')
            if not isinstance(registry, str) or not registry:
                raise RouteChanged('Selected source has no registry identity')
            row = db.execute('SELECT payload FROM registry_sources WHERE id=?', (identifier(registry),)).fetchone()
            if row is None:
                raise RouteChanged('Selected source has no current registry identity')
            publisher = json.loads(row['payload'])
            if validate_source(definition)['id'] != qualified_definition(publisher)['id']:
                raise RouteChanged('Selected reader no longer matches the current registry recipe')
            reader = reader_status(db, publisher['id'])
            if reader['channel_id'] is None:
                raise RouteChanged('Source route requires an unambiguous verified channel')
            previous = db.execute('''SELECT alias.source_id FROM ingestion_channel_aliases alias
                JOIN ingestion_routes route ON route.id='source:' || alias.source_id AND route.mode='v2'
                WHERE alias.channel_id=? AND NOT EXISTS (SELECT 1 FROM ingestion_channel_alias_claims claim
                    WHERE claim.source_id=alias.source_id AND claim.channel_id<>alias.channel_id)
                ORDER BY alias.source_id LIMIT 1''', (reader['channel_id'],)).fetchone()
            if previous is None:
                method = publisher.get('authority_evidence', {}).get('method')
                event = qualified_definition(publisher)['config'].get('record_reader', {}).get('mode') == 'auxiliary_event'
                if method == 'archived_gazette_portal_edition' or method == 'archived_institution_concurso_link' and event:
                    return _fresh_portal_owner(db, source, definition, publisher, reader)
                raise RouteChanged('Source route awaits activation of this verified publisher channel')
            return _inherit(db, source, definition, publisher, reader, previous['source_id'])
    except (RouteChanged, ValueError) as error:
        with transaction(repo) as db:
            _blocked(db, source, str(error))
        return 'blocked'


def _existing_owner(db, source, own, shared):
    if own not in ('legacy', 'v2') or own != shared:
        _blocked(db, source, 'Source route is paused or incompatible with the shared processing owner')
        return 'blocked'
    db.execute('DELETE FROM ingestion_dispatch_blocks WHERE source_id=?', (source,))
    return own


def _inherit(db, source, definition, publisher, reader, previous):
    route = 'source:' + source
    parent = 'source:' + previous
    # Lock the whole route set in global order before creating an alias owner.
    # A concurrent operator pause must win over any stale inheritance observation.
    _lock_routes(db, ['shared-resources', parent, route], shared=False)
    fence = capture_routes(db, ['shared-resources', parent], 'v2')
    own = db.execute('SELECT mode FROM ingestion_routes WHERE id=?', (route,)).fetchone()
    if own is not None:
        return _existing_owner(db, source, own['mode'], 'v2')
    current = require_authority(db, publisher['id'])
    if qualified_definition(current) != qualified_definition(publisher):
        raise RouteChanged('Registry reader changed before source route inheritance')
    origin = reader_status(db, previous)
    if origin['channel_id'] != reader['channel_id'] or origin['reader_revision'] != reader['reader_revision']:
        raise RouteChanged('Activated source alias no longer belongs to this reader channel')
    bind_observed_channel(db, source, definition)
    bound = reader_status(db, source)
    if bound['channel_id'] != reader['channel_id'] or bound['reader_revision'] != reader['reader_revision']:
        raise RouteChanged('Selected reader channel changed before source route inheritance')
    receipt = {'method': 'verified_channel_alias', 'registry_id': publisher['id'], 'channel_id': reader['channel_id'],
        'reader_revision': reader['reader_revision'], 'parent_source_id': previous, 'parent_fence': fence}
    db.execute('INSERT INTO ingestion_routes(id,mode,epoch,receipt,updated_at) VALUES (?,\'v2\',1,?,?)',
               (route, encode(receipt), int(time.time())))
    db.execute('DELETE FROM ingestion_dispatch_blocks WHERE source_id=?', (source,))
    return 'v2'


def _fresh_portal_owner(db, source, definition, publisher, reader):
    """Activate a new exact edition channel only under its active v2 parent."""
    proof = publisher['authority_evidence']
    parent = 'source:' + identifier(proof['record_source_id'])
    route = 'source:' + source
    _lock_routes(db, ['shared-resources', parent, route], shared=False)
    fence = capture_routes(db, ['shared-resources', parent], 'v2')
    existing = db.execute('SELECT mode FROM ingestion_routes WHERE id=?', (route,)).fetchone()
    if existing is not None:
        return _existing_owner(db, source, existing['mode'], 'v2')
    if (db.execute('SELECT 1 FROM source_runs WHERE source_id=? LIMIT 1', (source,)).fetchone() is not None
            or db.execute('SELECT 1 FROM worker_jobs WHERE job_key=? LIMIT 1', ('collection:' + source,)).fetchone() is not None):
        raise RouteChanged('Existing legacy source requires explicit migration')
    current = require_authority(db, publisher['id'])
    if qualified_definition(current) != qualified_definition(publisher):
        raise RouteChanged('Portal authority changed before activation')
    bind_observed_channel(db, source, definition)
    bound = reader_status(db, source)
    if bound['channel_id'] != reader['channel_id'] or bound['state'] != 'enumeration_ready':
        raise RouteChanged('Portal reader is not verified for this channel')
    method = ('new_verified_organizer_endpoint' if publisher['kind'] == 'organizer' else 'new_verified_edition_portal')
    receipt = {'method': method, 'registry_id': publisher['id'],
               'parent_fence': fence, 'channel_id': bound['channel_id'], 'reader_revision': bound['reader_revision']}
    db.execute("INSERT INTO ingestion_routes(id,mode,epoch,receipt,updated_at) VALUES (?,'v2',1,?,?)",
               (route, encode(receipt), int(time.time())))
    db.execute('DELETE FROM ingestion_dispatch_blocks WHERE source_id=?', (source,))
    return 'v2'


def _blocked(db, source, reason):
    db.execute('''INSERT INTO ingestion_dispatch_blocks VALUES (?,?,?) ON CONFLICT(source_id)
        DO UPDATE SET reason=excluded.reason,updated_at=excluded.updated_at''', (source, reason, int(time.time())))

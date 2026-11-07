"""Route a configured official-directory job to its verified typed reader."""
import json
from .ingestion_authority import qualified_definition, require_authority
from .ingestion_listing import request_listing
from .ingestion_registry import reader_status
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import identifier, identity, transaction
from .job_queue import verify_lease


def validate_typed_channel(value):
    """Validate the explicit registry and activated reader-channel identities."""
    if not isinstance(value, dict) or set(value) != {'registry_id', 'source_id'}:
        raise ValueError('Invalid typed directory channel')
    return {key: identifier(value[key]) for key in ('registry_id', 'source_id')}


def request_directory_reader(repo, directory, target, lease):
    """Request one typed listing without granting authority or changing route ownership."""
    with transaction(repo) as db:
        context = directory_context(db, directory, target, lease['payload']['target_id'], lease)
        generation = request_listing(repo, context['source_id'], context['definition'], 'current', connection=db)
        verify_lease(db, lease)
    return {'handoff_state': 'requested', 'source_id': context['source_id'], 'registry_id': context['registry_id'],
            'generation': generation, 'complete': False, 'directory_url': directory['url'],
            'publisher_revision': context['publisher_revision'], 'reader_revision': context['reader_revision'],
            'directory_input_hash': identity({'directory': directory, 'target': target}),
            'meaning': 'Typed listing requested; source enumeration and coverage are not yet proven.'}


def directory_context(db, directory, target, target_id, lease):
    """Lock the verified directory, configured channel and their current ownership epochs."""
    channel = validate_typed_channel(directory.get('typed_channel'))
    identifier(target_id)
    registry_id, source_id = channel['registry_id'], channel['source_id']
    fence = capture_routes(db, ['shared-resources', 'source:' + source_id], 'v2')
    publisher = require_authority(db, registry_id)
    scope = ('jurisdiction', 'branch', 'state', 'municipality_id')
    if any(target.get(key) != directory.get(key) for key in scope):
        raise RouteChanged('Directory target scope differs from its configured scope')
    if (publisher['url'] != directory['url'] or publisher['jurisdiction'] != directory['jurisdiction']
            or publisher['branch'] != directory.get('branch')
            or any(publisher['geography'].get(key) != directory.get(key) for key in ('state', 'municipality_id'))):
        raise RouteChanged('Directory publisher identity or scope does not match its configured channel')
    definition = qualified_definition(publisher)
    if definition['config'].get('authority_directory') is not True:
        raise RouteChanged('Directory requires a typed authority reader')
    parent, alias = reader_status(db, registry_id), reader_status(db, source_id)
    if (parent['channel_id'] is None or alias['channel_id'] != parent['channel_id']
            or alias['reader_revision'] != parent['reader_revision']):
        raise RouteChanged('Directory reader channel does not belong to the verified publisher')
    if alias['state'] != 'enumeration_ready':
        raise RouteChanged('Directory requires a verified enumeration reader')
    definition['registry_id'] = registry_id
    revision = db.execute('SELECT revision FROM registry_sources WHERE id=?', (registry_id,)).fetchone()['revision']
    row = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'" +
                     (' FOR SHARE' if hasattr(db, 'raw') else '')).fetchone()
    policies = json.loads(row['payload'])['official_directories'] if row else []
    matches = [item for item in policies if item.get('id') == directory.get('id')]
    if len(matches) != 1 or matches[0] != directory:
        raise RouteChanged('Directory policy changed before handoff')
    verify_lease(db, lease)
    stored = db.execute('SELECT payload FROM discovery_targets WHERE id=?' +
                        (' FOR SHARE' if hasattr(db, 'raw') else ''), (target_id,)).fetchone()
    if stored is None or json.loads(stored['payload']) != target:
        raise RouteChanged('Directory target changed before handoff')
    return {'registry_id': registry_id, 'source_id': source_id, 'definition': definition,
            'reader_revision': alias['reader_revision'], 'publisher_revision': revision, 'fence': fence}

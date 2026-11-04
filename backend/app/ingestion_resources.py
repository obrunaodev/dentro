"""Keep immutable resource versions separate from change-sensitive semantic inputs."""
import json
import re
import time
from contextlib import nullcontext

from .ingestion_routes import capture_routes
from .ingestion_storage import encode, identifier, identity, locked_row, transaction
from .linked_resources import normalized_resource_url


def register_resource(repo, source_id, url, connection=None):
    """Register a public URL without fetching it or granting document ownership."""
    identifier(source_id)
    url = normalized_resource_url(url)
    key = identity({'public_url': url})
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        capture_routes(db, ['shared-resources'], 'v2')
        # The URL may already have a legacy key; preserve that key instead of duplicating it.
        if hasattr(db, 'raw'):
            import hashlib
            db.execute('SELECT pg_advisory_xact_lock(?)',
                (int.from_bytes(hashlib.sha256(url.encode()).digest()[:8], 'big', signed=True),))
        row = db.execute('SELECT resource_key FROM linked_resources WHERE url=? ORDER BY resource_key LIMIT 1', (url,)).fetchone()
        if row is not None:
            key = row['resource_key']
        else:
            db.execute('INSERT INTO linked_resources(resource_key,source_id,url) VALUES (?,?,?)', (key, source_id, url))
        db.execute('INSERT INTO ingestion_resource_state(resource_key) VALUES (?) ON CONFLICT DO NOTHING', (key,))
    return key


def _validate_version(document, projection, policy_version):
    encoded = encode(document)
    if (not isinstance(document.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', document['sha256'])
            or not isinstance(document.get('archive_key'), str)
            or not re.fullmatch('[a-z0-9_]+/' + document['sha256'], document['archive_key'])
            or not isinstance(document.get('media_type'), str) or not document['media_type']):
        raise ValueError('Resource version requires its digest, archive and media type')
    if type(policy_version) is not int or policy_version < 1:
        raise ValueError('Invalid semantic policy revision')
    if projection is not None and (document['media_type'] != 'text/html' or not projection):
        raise ValueError('Semantic projection requires validated nonempty HTML content')
    semantic = {'raw_digest': document['sha256']} if projection is None else projection
    return encoded, encode(semantic), identity(semantic)


def record_version(repo, resource_key, document, projection=None, policy_version=1):
    """Record A→B→A chronologically while coalescing unchanged semantic evidence."""
    identifier(resource_key)
    with transaction(repo) as db:
        capture_routes(db, ['shared-resources'], 'v2')
        return store_version(db, resource_key, document, projection, policy_version)


def store_version(db, resource_key, document, projection=None, policy_version=1):
    """Store an immutable input inside a caller's already-fenced transaction."""
    identifier(resource_key)
    encoded, semantic, fingerprint = _validate_version(document, projection, policy_version)
    state = locked_row(db, 'ingestion_resource_state', 'resource_key', resource_key)
    raw = state['raw_revision']
    previous = db.execute('SELECT digest FROM resource_versions WHERE resource_key=? AND revision=?', (resource_key, raw)).fetchone()
    if previous is None or previous['digest'] != document['sha256']:
        raw += 1
        db.execute('INSERT INTO resource_versions VALUES (?,?,?,?,?,?,?)',
            (resource_key, raw, document['sha256'], document['archive_key'], document['media_type'], encoded, int(time.time())))
    generation = _record_semantics(db, resource_key, raw, state['semantic_generation'], fingerprint, semantic, policy_version)
    db.execute('UPDATE ingestion_resource_state SET raw_revision=?,semantic_generation=? WHERE resource_key=?',
               (raw, generation, resource_key))
    return {'raw_revision': raw, 'semantic_generation': generation}


def _record_semantics(db, resource_key, raw_revision, generation, fingerprint, payload, policy):
    previous = db.execute('SELECT fingerprint,policy_version FROM resource_semantics WHERE resource_key=? AND generation=?',
                          (resource_key, generation)).fetchone()
    if previous is None or previous['fingerprint'] != fingerprint or previous['policy_version'] != policy:
        generation += 1
        db.execute('INSERT INTO resource_semantics VALUES (?,?,?,?,?,?)',
                   (resource_key, generation, raw_revision, fingerprint, policy, payload))
    return generation


def immutable_input(db, resource_key, semantic_generation):
    """Resolve the immutable representative bytes of a previously pinned semantic input."""
    identifier(resource_key)
    if type(semantic_generation) is not int or semantic_generation < 1:
        raise ValueError('Invalid semantic generation')
    row = db.execute('''SELECT v.revision,v.payload FROM resource_semantics s JOIN resource_versions v
        ON v.resource_key=s.resource_key AND v.revision=s.raw_revision
        WHERE s.resource_key=? AND s.generation=?''', (resource_key, semantic_generation)).fetchone()
    if row is None:
        raise ValueError('Missing immutable semantic input')
    return {'raw_revision': row['revision'], 'document': json.loads(row['payload'])}

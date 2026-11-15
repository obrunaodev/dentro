"""Load worker evidence without confusing stored projections with original content."""
import json

from .observation_storage import ObservationReadToken, load_observation, recheck_observation


def observation_input(db, observation_id, source_id=None):
    """Resolve event identity and verified bytes; retain the internal commit token separately."""
    if type(observation_id) is not int or source_id is not None and not isinstance(source_id, str):
        raise ValueError('Invalid observation input identity')
    if not hasattr(db, 'raw'):
        raise ValueError('Worker evidence requires PostgreSQL')
    row = db.execute('''SELECT o.rowid AS id,o.run_id,r.source_id,r.checked_at,r.status
        FROM source_observations o JOIN source_runs r ON r.id=o.run_id WHERE o.rowid=?''',
        (observation_id,)).fetchone()
    if row is None or source_id is not None and row['source_id'] != source_id:
        return None
    loaded = load_observation(db, observation_id, row['source_id'])
    return {**dict(row), 'payload': loaded.raw.decode('utf-8'), 'storage_token': loaded.token}


def recheck_input(db, token, observation_id=None, source_id=None):
    """Fence verified input identity in the caller transaction without granting semantic approval."""
    if (observation_id is not None and type(observation_id) is not int
            or source_id is not None and not isinstance(source_id, str)):
        raise ValueError('Invalid observation input identity')
    if not isinstance(token, ObservationReadToken):
        raise ValueError('A verified observation input is required')
    if (observation_id is not None and token.observation_id != observation_id
            or source_id is not None and token.source_id != source_id):
        raise ValueError('Observation input token belongs to another origin')
    recheck_observation(db, token)


def observation_payload(db, observation_id, source_id=None, fence=False):
    """Read verified original JSON for identity comparisons, never the physical template."""
    if type(fence) is not bool:
        raise ValueError('Invalid observation input fence')
    row = observation_input(db, observation_id, source_id)
    if row is not None and fence:
        recheck_input(db, row['storage_token'], observation_id, row['source_id'])
    return json.loads(row['payload']) if row is not None else None

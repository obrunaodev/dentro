"""Read public evidence without exposing damaged storage or trusting cached acceptance."""
import json
import logging

from .observation_content import StorageCodecError
from .observation_inputs import observation_input

_UNAVAILABLE = {'storage_integrity_error', 'storage_unavailable',
                'storage_budget_exceeded', 'storage_unsupported_format'}
_LOG = logging.getLogger(__name__)


def _withhold(db, error, observation_id):
    # A token recheck can abort the whole transaction. Never continue after its
    # fences have been released, or turn contention/stale input into missing data.
    if error.code not in _UNAVAILABLE or db.raw.info.transaction_status != 2:
        raise error
    _LOG.warning('Observation withheld: id=%s code=%s', observation_id, error.code)


def consumer_observation(db, observation_id, source_id=None):
    """Return verified original JSON and database identity, withholding only unreadable evidence."""
    try:
        row = observation_input(db, observation_id, source_id)
        if row is None:
            return None
        body = json.loads(row['payload'])
    except StorageCodecError as error:
        _withhold(db, error, observation_id)
        return None
    except (json.JSONDecodeError, RecursionError):
        _LOG.warning('Observation withheld: id=%s code=invalid_json', observation_id)
        return None
    if not isinstance(body, dict):
        _LOG.warning('Observation withheld: id=%s code=invalid_object', observation_id)
        return None
    return {key: row[key] for key in ('id', 'run_id', 'source_id', 'checked_at', 'status')} | {'body': body}


def consumer_current(db, opportunity_id, expected=None, revision=None):
    """Recheck canonical publication permission and isolate corrupt dependent content."""
    from .legacy_publication_validation import opportunity_current
    try:
        return opportunity_current(db, opportunity_id, expected, revision)
    except StorageCodecError as error:
        _withhold(db, error, (expected or {}).get('observation_id'))
        return False


def consumer_notice_proof(db, repository, opportunity_id):
    """Distinguish an absent notice proof from unavailable dependent evidence."""
    if not isinstance(opportunity_id, str) or not opportunity_id:
        raise ValueError('Invalid publication identity')
    try:
        return True, repository._stable_notice_proof(db, opportunity_id)
    except StorageCodecError as error:
        _withhold(db, error, opportunity_id)
        return False, None


def history_observation(db, observation_id, identity, source_id=None):
    """Preserve publication links while withholding text whose current permission is lost."""
    from .legacy_publication_validation import observation_current
    row = consumer_observation(db, observation_id, source_id)
    if row is None:
        return None
    body = row['body']
    if not observation_current(db, row['source_id'], body, identity):
        inventory = body.get('documents', [])
        inventory = inventory if isinstance(inventory, list) else []
        documents = [{key: value for key, value in document.items() if key not in ('pages', 'text')}
                     | {'pages': [], '_publication_permission_withheld': True}
                     for document in inventory if isinstance(document, dict)]
        body = {key: value for key, value in body.items() if key not in ('act_text', 'documents')}
        row = {**row, 'body': {**body, 'documents': documents}}
    return row

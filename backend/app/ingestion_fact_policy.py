"""Version fact parsing against the database vocabulary without repeating PDF extraction."""
import json

from .document_quality import POLICY_VERSION
from .ingestion_storage import encode, identity, transaction

PARSER_REVISION = 14


def fact_policy(repo):
    """Retain the exact parser, role vocabulary and territory inputs before domain work is locked."""
    with transaction(repo) as db:
        payload = _reference_inputs(db)
        fingerprint = identity(payload)
        # Allocate outside route/workspace locks; revision 1 denotes unpinned legacy facts.
        if hasattr(db, 'raw'):
            db.execute('SELECT pg_advisory_xact_lock(74201947)')
        existing = db.execute('SELECT version FROM ingestion_fact_policies WHERE fingerprint=?', (fingerprint,)).fetchone()
        if existing is None:
            version = db.execute('SELECT COALESCE(MAX(version),1)+1 FROM ingestion_fact_policies').fetchone()[0]
            db.execute('INSERT INTO ingestion_fact_policies VALUES (?,?,?)', (version, fingerprint, encode(payload)))
        else:
            version = existing['version']
    return {'version': version, 'fingerprint': fingerprint, 'states': payload['states'], 'municipalities': payload['municipalities'],
            'reference': {'role_terms': payload['role_terms'], 'policy': {'generic_role_families': payload['generic_role_families']}}}


def fact_policy_is_current(db, fingerprint):
    """Reject a changed reference snapshot without allocating a revision under domain locks."""
    if not isinstance(fingerprint, str) or len(fingerprint) != 64:
        raise ValueError('Invalid fact reference fingerprint')
    return identity(_reference_inputs(db)) == fingerprint


def _reference_inputs(db):
    row = db.execute("SELECT payload FROM reference_datasets WHERE name='it_research.json'").fetchone()
    if row is None:
        raise ValueError('Fact parsing requires the imported IT reference dataset')
    reference = json.loads(row['payload'])
    if not isinstance(reference, dict) or not isinstance(reference.get('policy'), dict):
        raise ValueError('Invalid fact reference dataset')
    terms, generic = reference.get('role_terms'), reference['policy'].get('generic_role_families')
    if any(not isinstance(values, list) or not values or len(values) > 10000 or any(not isinstance(value, str)
            or not value.strip() or len(value) > 500 for value in values) for values in (terms, generic)):
        raise ValueError('Invalid fact reference vocabulary')
    territories = [json.loads(row['payload']) for row in db.execute(
        "SELECT payload FROM registry_territories WHERE kind='state' ORDER BY state").fetchall()]
    if any(not isinstance(state, dict) or not isinstance(state.get('sigla'), str)
            or not isinstance(state.get('nome'), str) for state in territories):
        raise ValueError('Invalid fact reference territories')
    states = sorted([{'code': state['sigla'], 'name': state['nome']} for state in territories], key=lambda state: state['code'])
    cities = [(row['state'], json.loads(row['payload'])) for row in db.execute(
        "SELECT state,payload FROM registry_territories WHERE kind='municipal' ORDER BY id").fetchall()]
    if any(not isinstance(city, dict) or not isinstance(city.get('name'), str)
           or not city['name'].strip() or len(city['name']) > 500 or not isinstance(state, str) or not state.strip()
           for state, city in cities):
        raise ValueError('Invalid fact reference municipalities')
    municipalities = [{'name': city['name'], 'state': state} for state, city in cities]
    return {'parser_revision': PARSER_REVISION, 'extraction_revision': POLICY_VERSION, 'role_terms': sorted(set(terms)),
            'generic_role_families': sorted(set(generic)), 'states': states, 'municipalities': municipalities}

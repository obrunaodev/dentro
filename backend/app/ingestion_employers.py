"""Resolve an explicit official issuer against current institution evidence, independently of its gazette."""
import json
import re

from collectors.banks import normalized
from .ingestion_storage import encode, identifier, identity


def issuer_name(value):
    """Normalize typography and a trailing acronym without fuzzy institution matching."""
    if not isinstance(value, str) or not value.strip() or len(value) > 1000:
        raise ValueError('Invalid explicit issuer name')
    return normalized(re.sub(r'\s*\([A-Z0-9 .-]{2,25}\)\s*$', '', value))


def issuer_name_key(value):
    """Ignore only punctuation that does not distinguish words in official names."""
    return issuer_name(value).replace(',', '').replace('.', '')


def index_employer(db, entry):
    """Maintain a derived name index; a lookup still requires current official authority."""
    if not isinstance(entry, dict) or not isinstance(entry.get('id'), str):
        raise ValueError('Employer indexing requires a registry entry')
    identifier(entry['id'])
    employer = _employer_identity(db, entry)
    if employer is None:
        db.execute('UPDATE ingestion_employer_names SET active=0 WHERE registry_id=?', (entry['id'],))
        return None
    db.execute('INSERT INTO ingestion_organizations VALUES (?,?) ON CONFLICT DO NOTHING',
        (employer['id'], encode({'name': employer['name'], 'scope': employer['scope'], 'registry_id': entry['id']})))
    db.execute('''INSERT INTO ingestion_employer_names VALUES (?,?,?,1) ON CONFLICT(registry_id)
        DO UPDATE SET organization_id=excluded.organization_id,normalized_name=excluded.normalized_name,active=1''',
        (entry['id'], employer['id'], issuer_name(employer['name'])))
    return employer


def _employer_identity(db, entry):
    if entry.get('kind') != 'institution' or entry.get('authority_status') != 'approved':
        return None
    organization = entry.get('institution_id')
    row = db.execute('SELECT payload FROM ingestion_organizations WHERE id=?', (organization,)).fetchone() if organization is not None else None
    name = json.loads(row['payload']).get('name') if row is not None else entry.get('authority_review', {}).get('verified_institution')
    if not isinstance(name, str) or not name.strip() or len(name) > 1000:
        return None
    from .ingestion_authority import publisher_scope
    organization = organization if organization is not None else 'organization:' + identity({'registry': entry['id'], 'name': normalized(name)})
    return {'id': organization, 'name': name, 'scope': publisher_scope(entry), 'registry_id': entry['id']}


def resolve_employer(db, publisher, record, notice=None, exclude_registry=None):
    """Identify one evidenced institution without assigning the gazette's name, power or headquarters to it."""
    if not isinstance(publisher, dict) or not isinstance(record, dict):
        raise ValueError('Invalid issuer resolution input')
    if exclude_registry is not None:
        identifier(exclude_registry)
    if publisher['kind'] == 'organizer':
        from .ingestion_organizers import organizer_employer
        return organizer_employer(db, publisher, record, notice)
    declared = record.get('institution')
    if not isinstance(declared, str) or not declared.strip() or len(declared) > 1000:
        return None
    if publisher['kind'] == 'institution':
        employer = _indexed_employer(db, publisher)
        proof = publisher.get('authority_evidence', {})
        alias = proof.get('match', {}).get('issuer_alias', {}).get('displayed_name') if proof.get('method') == 'archived_gazette_portal_edition' else None
        matches = employer is not None and (issuer_name(employer['name']) == issuer_name(declared)
            or isinstance(alias, str) and issuer_name(alias) == issuer_name(declared))
        return _evidenced_employer(db, employer) if matches else None
    isolated = record.get('unit_locator') is not None and record.get('boundary_evidence', {}).get('confirmed') is True
    mapped = isinstance(record.get('field_evidence', {}).get('institution'), dict)
    if publisher['kind'] != 'gazette' or not (isolated or mapped):
        return None
    # A mapped gazette hierarchy identifies its leaf issuer, not the parent ministry.
    # Only use the exact, retained field; never guess the expansion of an acronym.
    if mapped and record['field_evidence']['institution'].get('literal') == declared and '/' in declared:
        parts = [part.strip() for part in declared.split('/')]
        if any(not part for part in parts):
            return None
        declared = parts[-1]
    return _gazette_employer(db, publisher, declared, exclude_registry)


def _gazette_employer(db, publisher, declared, exclude_registry=None):
    # A single short label can denote multiple unrelated institutions even when
    # only one has been indexed so far; wait for an explicit full name.
    if len(issuer_name(declared).split()) < 2:
        return None
    rows = db.execute('''SELECT source.payload FROM ingestion_employer_names name JOIN registry_sources source ON source.id=name.registry_id
        WHERE REPLACE(REPLACE(name.normalized_name, ',', ''), '.', '')=? AND name.active=1 AND source.authority_status='approved'
        AND source.jurisdiction=? ORDER BY name.registry_id LIMIT 33''', (issuer_name_key(declared), publisher['jurisdiction'])).fetchall()
    if len(rows) > 32:
        return None
    candidates, portal_candidates = {}, set()
    from .ingestion_routes import RouteChanged
    from .ingestion_authority import require_authority
    for row in rows:
        entry = json.loads(row['payload'])
        is_portal = entry.get('authority_evidence', {}).get('method') == 'archived_gazette_portal_edition'
        if entry['id'] == exclude_registry or exclude_registry is not None and is_portal:
            continue
        if any(publisher['geography'][field] is not None and publisher['geography'][field] != entry['geography'][field]
               for field in ('state', 'municipality_id')):
            continue
        try:
            entry = require_authority(db, entry['id'])
        except RouteChanged:
            continue
        employer = _indexed_employer(db, entry)
        if employer is not None and issuer_name_key(employer['name']) == issuer_name_key(declared):
            if employer['id'] in candidates and candidates[employer['id']]['scope'] != employer['scope']:
                return None
            if employer['id'] in candidates and is_portal and employer['id'] not in portal_candidates:
                continue
            candidates[employer['id']] = _evidenced_employer(db, employer)
            if is_portal:
                portal_candidates.add(employer['id'])
            else:
                portal_candidates.discard(employer['id'])
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def _indexed_employer(db, entry):
    employer = _employer_identity(db, entry)
    if employer is None:
        return None
    row = db.execute('''SELECT 1 FROM ingestion_employer_names WHERE registry_id=? AND organization_id=?
        AND normalized_name=? AND active=1''', (entry['id'], employer['id'], issuer_name(employer['name']))).fetchone()
    return employer if row is not None else None


def _evidenced_employer(db, employer):
    from .ingestion_authority import _authority_chain, _authority_fingerprint, require_authority
    publisher = require_authority(db, employer['registry_id'])
    proof = {'registry_id': publisher['id'], 'organization_id': employer['id'], 'name': employer['name'],
        'scope': employer['scope'], 'authority_fingerprint': _authority_fingerprint(publisher),
        'authority_sources': sorted(_authority_chain(db, publisher['id']))}
    return {**employer, 'evidence': proof}


def employer_evidence_current(db, workspace):
    """Revalidate a confirmed issuer and all its authority ancestors before catalog application."""
    if not isinstance(workspace, dict):
        raise ValueError('Invalid issuer workspace evidence')
    proof = workspace.get('identity_evidence', {}).get('employer')
    if proof is None:
        return True
    if not isinstance(proof, dict) or not {'registry_id', 'organization_id', 'name', 'scope', 'authority_fingerprint', 'authority_sources'} <= proof.keys():
        raise ValueError('Incomplete retained employer evidence')
    from .ingestion_authority import _authority_fingerprint, publisher_scope, require_authority
    from .ingestion_routes import RouteChanged
    try:
        entry = require_authority(db, identifier(proof['registry_id']))
    except RouteChanged:
        return False
    row = db.execute('SELECT organization_id,normalized_name FROM ingestion_employer_names WHERE registry_id=? AND active=1', (entry['id'],)).fetchone()
    valid = (row is not None and row['organization_id'] == proof['organization_id'] == workspace.get('institution_id')
        and row['normalized_name'] == issuer_name(proof['name']) and publisher_scope(entry) == proof['scope']
        and _authority_fingerprint(entry) == proof['authority_fingerprint'])
    if valid and 'organizer_link' in proof:
        from .ingestion_organizers import organizer_evidence_current
        return organizer_evidence_current(db, proof['organizer_link'])
    return valid


def retain_employer_dependencies(db, workspace):
    """Keep ancestor invalidation edges without deleting historical identity evidence."""
    if not isinstance(workspace, dict) or not isinstance(workspace.get('id'), str):
        raise ValueError('Invalid employer dependency workspace')
    proof = workspace.get('identity_evidence', {}).get('employer')
    if proof is not None:
        sources = proof['authority_sources']
        if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
            raise ValueError('Invalid employer authority chain')
        db.executemany('INSERT INTO ingestion_employer_dependencies VALUES (?,?) ON CONFLICT DO NOTHING',
            [(workspace['id'], identifier(source)) for source in sources])

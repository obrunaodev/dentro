"""Unwired parent check; current script/head retention and after-fetch commit fencing are deferred."""
import json
import re

from collectors.auxiliary_api import validate_descriptor
from .ingestion_authority import _authority_fingerprint, require_authority
from .ingestion_organizer_authority import METHOD, organizer_authority_parent
from .ingestion_routes import RouteChanged
from .ingestion_storage import identity


def require_auxiliary_parent(db, descriptor):
    """Require the exact current institution-approved organizer edge for an opt-in event recipe."""
    validate_descriptor(descriptor)
    parent = descriptor['parent']
    if (not isinstance(parent, dict) or set(parent) != {'registry_id', 'authority_fingerprint', 'organizer_link_id', 'organizer_link_fingerprint'}
            or any(not isinstance(value, str) or not value or len(value) > 160 for value in parent.values())
            or any(re.fullmatch('[a-f0-9]{64}', parent[name]) is None
                   for name in ('authority_fingerprint', 'organizer_link_fingerprint'))):
        raise ValueError('Invalid explicit auxiliary parent reference')
    publisher = require_authority(db, parent['registry_id'])
    proof = publisher.get('authority_evidence', {})
    if (publisher['kind'] != 'organizer' or publisher['url'] != descriptor['canonical_page_url']
            or proof.get('method') != METHOD or _authority_fingerprint(publisher) != parent['authority_fingerprint']
            or proof.get('organizer_link_id') != parent['organizer_link_id']
            or proof.get('organizer_link_fingerprint') != parent['organizer_link_fingerprint']
            or organizer_authority_parent(db, publisher, proof) is None):
        raise RouteChanged('Auxiliary event parent is not the current approved institutional organizer edge')
    row = db.execute('SELECT payload FROM ingestion_organizer_links WHERE id=?', (parent['organizer_link_id'],)).fetchone()
    if row is None or identity(json.loads(row['payload'])) != parent['organizer_link_fingerprint']:
        raise RouteChanged('Auxiliary institutional organizer link changed')
    return {'registry_id': publisher['id'], 'authority_fingerprint': parent['authority_fingerprint'],
            'canonical_page_url': publisher['url'], 'organizer_link_id': parent['organizer_link_id'],
            'transport_scope': {'roots': [], 'exact': [descriptor['endpoint_url']]},
            'authority_granted_to_api': False}

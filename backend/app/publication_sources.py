"""Discover institutional channels from isolated official acts before assessing IT eligibility."""
import hashlib
import json
from collectors.authority import source_host
from collectors.banks import public_url

from .notice_details import notice_issuer
from .source_registry import SourceRegistry


def discover_publication_institutions(repo, result, job_lease=None):
    """Retain explicitly linked institutions as unapproved candidates with their official-act evidence."""
    if not isinstance(result, dict) or not isinstance(result.get('observations'), list):
        raise ValueError('Invalid collected publications')
    registry = SourceRegistry(repo)
    for observation in result['observations']:
        definition = observation.get('source_definition', {})
        if definition.get('role') != 'gazette' or definition.get('branch') is None or not definition.get('geography'):
            continue
        for document in observation.get('documents', []):
            if not document.get('act_isolated'):
                continue
            issuer = notice_issuer(document)
            name = issuer['name'] if issuer else observation.get('institution')
            if not isinstance(name, str) or not name.strip():
                continue
            authorities = observation.get('source_authorities', []) + document.get('source_authorities', [])
            for authority in authorities:
                if authority.get('role') != 'institution' or authority.get('discovered_from') != document['url']:
                    continue
                if source_host(authority.get('url')) is None or not public_url(authority.get('url')):
                    continue
                scope = [authority['url'], definition['jurisdiction'], definition['branch'], definition['geography']]
                identity = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()[:24]
                registry.discover({'id': identity, 'label': name.strip()[:160], 'url': authority['url'],
                    'jurisdiction': definition['jurisdiction'], 'branch': definition['branch'], 'kind': 'institution',
                    'geography': definition['geography'], 'provenance_url': document['url'], 'definition': None,
                    'status': 'discovered', 'collection_status': 'unvalidated',
                    'discovery_evidence': {'official_act': {key: document[key] for key in ('url', 'sha256', 'archive_key') if key in document},
                                           'observed_link': authority}}, lease=job_lease)

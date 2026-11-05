"""Pin publication metadata separately from immutable PDF bytes and extraction generations."""
import json

from .ingestion_lifecycle import _instant
from .ingestion_permissions import _current_grant
from .ingestion_storage import identifier, identity


def fact_context(db, association, target):
    """Resolve current exact-file publication evidence, leaving conflicting dates unconfirmed."""
    if (not isinstance(association, dict) or not isinstance(target, dict) or not isinstance(target.get('context'), dict)
            or target['context'].get('ownership') not in ('container', 'isolated_act')):
        raise ValueError('Invalid association fact context')
    for field in ('workspace_id', 'resource_key', 'unit_key'):
        identifier(association.get(field))
    grants = db.execute('''SELECT * FROM ingestion_resource_grants WHERE workspace_id=? AND resource_key=?
        AND unit_key=? AND active=1 ORDER BY id''',
        (association['workspace_id'], association['resource_key'], association['unit_key'])).fetchall()
    current = [grant for grant in grants if _current_grant(db, grant, target['context'])]
    urls = sorted({json.loads(grant['payload'])['url'] for grant in current})
    current_ids = {grant['id'] for grant in current}
    evidence = []
    explicit = set()
    for grant in current:
        proof = json.loads(grant['payload'])
        if 'publications' not in proof:
            continue
        explicit.add(grant['id'])
        for date in proof['publications']:
            if date['published_at'] is not None:
                _instant(date['published_at'])
                evidence.append({'document_url': proof['url'], 'published_at': date['published_at'],
                    'grant_id': grant['id'], 'field_evidence': date['field_evidence']})
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    for url in urls:
        row = db.execute('SELECT metadata FROM workspace_documents WHERE workspace_id=? AND url=?' + suffix,
                         (association['workspace_id'], url)).fetchone()
        unit = json.loads(row['metadata']).get('units', {}).get(association['unit_key']) if row is not None else None
        if unit is None or unit.get('resource_key') != association['resource_key'] or unit.get('published_at') is None:
            continue
        if unit.get('grant_id') in explicit or unit.get('grant_id') not in current_ids:
            continue
        _instant(unit['published_at'])
        evidence.append({'document_url': url, 'published_at': unit['published_at'], 'field_evidence': unit.get('date_evidence')})
    instants = {_instant(item['published_at']).isoformat() for item in evidence}
    value = evidence[0]['published_at'] if len(instants) == 1 else None
    context = {'unit_key': association['unit_key'], 'published_at': value,
        'publication_state': 'confirmed' if len(instants) == 1 else 'conflicting' if instants else 'unconfirmed',
        'publication_evidence': evidence}
    return {**context, 'fingerprint': identity(context)}

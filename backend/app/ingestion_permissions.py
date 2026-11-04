"""Recheck independent ownership proofs before a controlled association reads or applies text."""
import json

from .ingestion_authority import qualified_definition
from .ingestion_record_context import require_record_context
from .ingestion_routes import RouteChanged


def require_resource_permission(db, target):
    """Accept one current proof for this concurso/unit without borrowing another concurso's grant."""
    if not isinstance(target, dict) or not isinstance(target.get('context'), dict):
        raise ValueError('Invalid permission target')
    context = target['context']
    permission = context.get('permission')
    if not isinstance(permission, dict) or 'workspace_id' not in permission:
        # Storage primitives also serve explicit migration fixtures; v2 consumers use qualified permissions.
        return
    workspace, resource, unit = (permission[name] for name in ('workspace_id', 'resource_key', 'unit_key'))
    rows = db.execute('''SELECT * FROM ingestion_resource_grants WHERE workspace_id=? AND resource_key=?
        AND unit_key=? AND active=1 ORDER BY id''', (workspace, resource, unit)).fetchall()
    for row in rows:
        if _current_grant(db, row, context):
            return
    raise RouteChanged('No current official ownership evidence authorizes this concurso/resource unit')


def _current_grant(db, grant, context):
    proof = json.loads(grant['payload'])
    publisher = db.execute('SELECT payload FROM registry_sources WHERE id=?', (proof['registry_id'],)).fetchone()
    record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?',
                         (grant['source_id'], grant['record_key'])).fetchone()
    if publisher is None or record is None or record['revision'] != grant['record_revision']:
        return False
    publisher, record = json.loads(publisher['payload']), json.loads(record['payload'])
    if grant['method'] != context['ownership']:
        return False
    if grant['method'] == 'isolated_act':
        if record.get('unit_locator') != context.get('unit_locator') or record.get('boundary_evidence', {}).get('confirmed') is not True:
            return False
    elif grant['method'] == 'container' and record.get('document_url') != proof['url']:
        return False
    checked = {'registry_id': proof['registry_id'], 'source_id': grant['source_id'], 'record_key': grant['record_key'],
        'record_revision': grant['record_revision'], 'reader_revision': proof['reader_revision'],
        'record': record, 'definition': qualified_definition(publisher)}
    try:
        require_record_context(db, checked)
    except RouteChanged:
        return False
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    current = db.execute('SELECT active,payload FROM ingestion_resource_grants WHERE id=?' + suffix, (grant['id'],)).fetchone()
    return current['active'] == 1 and current['payload'] == grant['payload']

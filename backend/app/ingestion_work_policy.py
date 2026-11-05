"""Keep official legal updates available without deep-processing closed or excluded concursos."""
import json

from collectors.banks import public_url

TERMINAL = {'closed', 'registration_closed', 'finalized', 'homologated', 'cancelled', 'suspended'}


def document_work_scope(db, workspace, url, unit):
    """Allow current files, or only evidenced schedule/lifecycle updates for a closed concurso."""
    if not isinstance(workspace, dict) or not public_url(url) or not isinstance(unit, str) or not unit:
        raise ValueError('Invalid official document work scope')
    closed = workspace.get('status') in TERMINAL
    decision = workspace.get('catalog_decision', {})
    excluded = decision.get('inclusion') == 'excluded'
    if excluded and decision.get('stage') not in TERMINAL:
        return 'none'
    if not closed and not excluded:
        return 'current'
    if not closed:
        return 'none'
    row = db.execute('SELECT metadata FROM workspace_documents WHERE workspace_id=? AND url=?', (workspace['id'], url)).fetchone()
    item = json.loads(row['metadata']).get('units', {}).get(unit) if row is not None else None
    return 'legal_update' if item is not None and item.get('priority_reason') in ('schedule', 'lifecycle') else 'none'


def association_is_legal_update(db, workspace, association):
    """Keep an owned legal-update association runnable when suppressing a closed workspace's deep work."""
    if not isinstance(workspace, dict) or not isinstance(association, dict):
        raise ValueError('Invalid official association work scope')
    proofs = db.execute('''SELECT payload FROM ingestion_resource_grants WHERE workspace_id=? AND resource_key=?
        AND unit_key=? AND active=1 ORDER BY id LIMIT 32''',
        (workspace['id'], association['resource_key'], association['unit_key'])).fetchall()
    return any(document_work_scope(db, workspace, json.loads(proof['payload'])['url'], association['unit_key']) == 'legal_update' for proof in proofs)

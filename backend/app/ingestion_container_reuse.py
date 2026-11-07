"""Reuse qualified link decisions while replacing their current official ownership proof."""
import json
import time

from .ingestion_storage import encode, identity
from .ingestion_authority import _authority_fingerprint
from .ingestion_routes import RouteChanged
from .ingestion_work_policy import TERMINAL


POLICY = 2


def container_signature(context, workspace):
    """Separate raw page changes from changes that require new relationship decisions."""
    signature = {'policy': POLICY, 'source': context['source_id'], 'record': context['record_key'],
        'reader_revision': context['reader_revision'], 'definition': context['definition'],
        'authority': _authority_fingerprint(context['publisher']), 'publisher_kind': context['publisher']['kind'],
        'record_url': context['record']['url'],
        'html_decoding': {key: value for key, value in context.get('inspection', {}).get('encoding_evidence', {}).items()
                          if key != 'sha256'},
        'workspace': {key: workspace.get(key) for key in ('id', 'kind', 'institution_id', 'institution_unconfirmed', 'notice_id')},
        'provisional_institution': workspace.get('institution') if workspace.get('institution_id') is None else None,
        'scope': {'closed': workspace.get('status') in TERMINAL,
                  'excluded': workspace.get('catalog_decision', {}).get('inclusion') == 'excluded',
                  'excluded_stage': workspace.get('catalog_decision', {}).get('stage')
                      if workspace.get('catalog_decision', {}).get('inclusion') == 'excluded' else None},
        'employer': workspace.get('identity_evidence', {}).get('employer')}
    reference = context.get('inspection', {}).get('gazette_reference')
    if reference is not None:
        signature['gazette_reference'] = reference
    recovered = context.get('inspection', {}).get('relationship_recovery_policy')
    if recovered is not None:
        signature['relationship_recovery_policy'] = recovered
    return identity(signature)


def qualified_scan_id(db, scan_id):
    """Preserve unqualified forensic rows instead of adopting their partial decisions."""
    for _ in range(2):
        row = db.execute('''SELECT s.id,c.scan_id AS qualified FROM ingestion_container_scans s
            LEFT JOIN ingestion_container_contexts c ON c.scan_id=s.id WHERE s.id=?''', (scan_id,)).fetchone()
        if row is None or row['qualified'] is not None:
            return scan_id
        scan_id = identity({'unqualified_scan': scan_id, 'qualification_policy': 32})
    raise RouteChanged('Repeated unqualified container scan requires storage repair')


def prepare_link_reuse(db, context, workspace, scan, fingerprint):
    """Refresh at most 512 inspected relationships without locking shared resource rows."""
    marker = db.execute('SELECT prepared FROM ingestion_container_contexts WHERE scan_id=?', (scan['id'],)).fetchone()
    if marker['prepared']:
        return
    previous = db.execute('''SELECT s.id,s.digest FROM ingestion_container_scans s
        JOIN ingestion_container_contexts c ON c.scan_id=s.id
        WHERE c.fingerprint=? AND s.state='complete' AND s.id<>?
        ORDER BY c.generation DESC,s.id DESC LIMIT 1''', (fingerprint, scan['id'])).fetchone()
    if previous is not None:
        decisions = db.execute('SELECT * FROM ingestion_container_links WHERE scan_id=? ORDER BY ordinal LIMIT 512',
                               (previous['id'],)).fetchall()
        by_link = {row['payload']: row for row in decisions}
        matches = [(index, link, by_link[encode(link)]) for index, link in enumerate(context['inspection']['links'])
                   if encode(link) in by_link]
        grants, documents = _current_inventory(db, context, workspace, matches)
        for ordinal, link, decision in matches:
            if decision['state'] == 'owned':
                if not _refresh_owned(db, context, workspace, previous, decision, ordinal, link, grants, documents):
                    continue
            elif decision['state'] != 'ignored' or decision['reason'] == 'not_a_literal_pdf':
                # Unknown relationships and organizer endpoints must be requalified against fresh evidence.
                continue
            db.execute('INSERT INTO ingestion_container_links VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                (scan['id'], ordinal, workspace['id'], link['url'], decision['state'], decision['reason'], encode(link)))
    db.execute('UPDATE ingestion_container_contexts SET prepared=1 WHERE scan_id=?', (scan['id'],))


def _current_inventory(db, context, workspace, matches):
    urls = sorted({link['url'] for _, link, decision in matches if decision['state'] == 'owned'})
    if not urls:
        return {}, {}
    placeholders = ','.join('?' for _ in urls)
    suffix = ' FOR UPDATE OF g' if hasattr(db, 'raw') else ''
    rows = db.execute('''SELECT g.*,r.url FROM ingestion_resource_grants g
        JOIN linked_resources r ON r.resource_key=g.resource_key
        WHERE g.workspace_id=? AND g.source_id=? AND g.record_key=? AND g.method='container'
        AND g.unit_key='whole' AND g.active=1 AND r.url IN (''' + placeholders + ') ORDER BY g.id LIMIT 512' + suffix,
        (workspace['id'], context['source_id'], context['record_key'], *urls)).fetchall()
    from .ingestion_proof_search import lock_proof_sets
    lock_proof_sets(db, [row['resource_key'] for row in rows])
    documents = db.execute('SELECT url,metadata FROM workspace_documents WHERE workspace_id=? AND url IN (' +
                          placeholders + ') LIMIT 512', (workspace['id'], *urls)).fetchall()
    return {row['url']: row for row in rows}, {row['url']: json.loads(row['metadata']) for row in documents}


def _refresh_owned(db, context, workspace, previous, decision, ordinal, link, grants, documents):
    grant, document = grants.get(link['url']), documents.get(link['url'])
    if grant is None or document is None or document.get('units', {}).get('whole', {}).get('grant_id') != grant['id']:
        return False
    proof = json.loads(grant['payload'])
    old = proof.get('evidence', {}).get('inspection', {})
    if (proof.get('registry_id') != context['registry_id'] or proof.get('reader_revision') != context['reader_revision']
            or old.get('sha256') != previous['digest'] or old.get('ordinal') != decision['ordinal']
            or old.get('link') != link or old.get('url') != context['inspection']['url']):
        return False
    from .ingestion_container import attachment_publications
    proof['publications'] = attachment_publications(context, workspace, link['url'])
    proof.update(record_revision=context['record_revision'])
    proof['evidence']['inspection'] = {'sha256': context['inspection']['sha256'], 'url': context['inspection']['url'],
                                     'ordinal': ordinal, 'link': link,
                                     'encoding_evidence': context['inspection']['encoding_evidence']}
    db.execute('UPDATE ingestion_resource_grants SET record_revision=?,payload=?,updated_at=? WHERE id=? AND active=1',
        (context['record_revision'], encode(proof), int(time.time()), grant['id']))
    from .ingestion_proof_search import retain_proof_input
    retain_proof_input(db, 'grant', grant['id'], grant['resource_key'],
        {'workspace': grant['workspace_id'], 'unit': grant['unit_key'], 'method': grant['method'], 'proof': proof})
    from .ingestion_hierarchy_grants import retain_grant_dependencies
    retain_grant_dependencies(db, grant['id'], context)
    return True


def next_unseen_ordinal(db, scan_id, cursor, total):
    """Skip copied decisions without spending a worker's new-relationship budget."""
    rows = db.execute('SELECT ordinal FROM ingestion_container_links WHERE scan_id=? AND ordinal>=? ORDER BY ordinal LIMIT 512',
                      (scan_id, cursor)).fetchall()
    retained = {row['ordinal'] for row in rows}
    while cursor < total and cursor in retained:
        cursor += 1
    return cursor

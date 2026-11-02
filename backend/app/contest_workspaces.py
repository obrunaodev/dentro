"""Persist one discovery workspace and its observed document inventory before full extraction."""
import json
import hashlib
import time

from collectors.banks import document_kind, normalized, public_url
from collectors.documents import permitted_url, eligible_followup
from .workspace_identity import workspace_identity


def document_priority(document):
    """Rank evidence needed for current eligibility ahead of supplementary files."""
    if not isinstance(document, dict):
        raise ValueError('Invalid inventory document')
    text = normalized(document.get('label', document.get('title', '')) + ' ' + document['url'])
    kind = document.get('kind') or document_kind(document['url'], text) or 'document'
    if kind in ('exam', 'answer_key', 'gazette_edition'):
        return 0
    if any(term in text for term in ('homolog', 'cancelamento', 'suspens')):
        return 95
    return {'authorization': 100, 'edital': 90, 'opening': 90, 'amendment': 80, 'later_act': 60}.get(kind, 40)


def record_workspace(db, source_id, observation):
    """Update preliminary identity and inventory in the transaction retaining its source observation."""
    if not isinstance(observation, dict) or type(observation.get('id')) is not int or observation['id'] < 1:
        raise ValueError('Invalid workspace observation')
    identity = workspace_identity(source_id, observation)
    if identity is None:
        return None
    if hasattr(db, 'raw'):
        db.execute('SELECT pg_advisory_xact_lock(?)', (int.from_bytes(hashlib.sha256(identity['identity_key'].encode()).digest()[:8], 'big', signed=True),))
    existing = db.execute('SELECT id,payload FROM contest_workspaces WHERE identity_key=?', (identity['identity_key'],)).fetchone()
    if existing is None:
        candidates = db.execute('''SELECT w.id,w.payload FROM contest_workspaces w JOIN workspace_publications p
            ON p.workspace_id=w.id WHERE p.url=? AND w.canonical_id IS NULL''', (observation['url'],)).fetchall()
        compatible = [row for row in candidates if json.loads(row['payload']).get('notice_id') in (None, identity['notice_id'])]
        if len({row['id'] for row in compatible}) == 1:
            existing = compatible[0]
    if identity['requires_existing'] and existing is None:
        return None
    workspace_id = existing['id'] if existing else identity['id']
    now = int(time.time())
    if existing:
        previous = json.loads(existing['payload'])
        identity = (previous if identity['requires_existing'] else
                    {**previous, **identity, 'id': workspace_id, 'notice_id': identity['notice_id'] or previous.get('notice_id')})
    db.execute('''INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET identity_key=excluded.identity_key,payload=excluded.payload,updated_at=excluded.updated_at''',
        (workspace_id, identity['identity_key'], json.dumps(identity, ensure_ascii=False), now))
    db.execute('''INSERT INTO workspace_publications VALUES (?,?,?,?,?) ON CONFLICT(workspace_id,url,source_id)
        DO UPDATE SET observation_id=excluded.observation_id,published_at=excluded.published_at''',
        (workspace_id, observation['url'], source_id, observation['id'], observation.get('published_at')))
    record_workspace_documents(db, workspace_id, source_id, observation, now)
    merge_workspace_aliases(db, workspace_id, observation['url'], identity['notice_id'])
    return workspace_id


def merge_workspace_aliases(db, canonical, url, notice):
    """Retain earlier URL-based identities as aliases once explicit issuer/notice evidence joins them."""
    if not isinstance(canonical, str) or not isinstance(url, str):
        raise ValueError('Invalid workspace alias')
    rows = db.execute('''SELECT w.id,w.payload FROM contest_workspaces w JOIN workspace_publications p ON p.workspace_id=w.id
        WHERE p.url=? AND w.id<>? AND w.canonical_id IS NULL''', (url, canonical)).fetchall()
    for row in rows:
        previous = json.loads(row['payload'])
        if previous.get('notice_id') not in (None, notice):
            continue
        db.execute('''INSERT INTO workspace_publications SELECT ?,url,source_id,observation_id,published_at
            FROM workspace_publications WHERE workspace_id=? ON CONFLICT(workspace_id,url,source_id) DO NOTHING''', (canonical, row['id']))
        db.execute('''INSERT INTO workspace_documents SELECT ?,url,kind,priority,archive_key,metadata,updated_at
            FROM workspace_documents WHERE workspace_id=? ON CONFLICT(workspace_id,url) DO NOTHING''', (canonical, row['id']))
        db.execute("UPDATE contest_workspaces SET canonical_id=?,processing_state='redirected' WHERE id=?", (canonical, row['id']))


def record_workspace_documents(db, workspace_id, source_id, observation, now):
    """Retain observed files, including deferred analysis material, with their publication provenance."""
    if not isinstance(workspace_id, str) or not isinstance(source_id, str) or not isinstance(observation, dict) or type(now) is not int:
        raise ValueError('Invalid document workspace')
    documents = []
    root = observation.get('document_url', observation['url'])
    if root.lower().split('?', 1)[0].endswith('.pdf'):
        documents.append({'url': root, 'kind': 'edital', 'label': observation['title']})
    documents.extend(observation.get('document_inventory', []))
    documents.extend(observation.get('documents', []))
    for parent in observation.get('documents', []):
        documents.extend(parent.get('linked_documents', []))
        documents.extend(parent.get('observed_files', []))
    if any(not isinstance(document, dict) for document in documents):
        raise ValueError('Invalid observed document inventory')
    for document in documents:
        url = document.get('url')
        if (not public_url(url) or document.get('relationship') == 'unassociated'
                or not permitted_url(source_id, url, context=observation)):
            continue
        if not eligible_followup('history', observation['url'], url, document.get('label', ''), observation):
            continue
        kind = document.get('kind') or document_kind(url, document.get('label', '')) or 'document'
        priority = document_priority({**document, 'kind': kind})
        metadata = {key: document[key] for key in ('label', 'title', 'published_at', 'discovered_from', 'media_type') if key in document}
        db.execute('''INSERT INTO workspace_documents VALUES (?,?,?,?,?,?,?) ON CONFLICT(workspace_id,url) DO UPDATE SET
            kind=excluded.kind,priority=excluded.priority,archive_key=COALESCE(excluded.archive_key,workspace_documents.archive_key),
            metadata=excluded.metadata,updated_at=excluded.updated_at''',
            (workspace_id, url, kind, priority, document.get('archive_key'), json.dumps(metadata, ensure_ascii=False), now))


def workspace_origin(db, source_id, publication_url):
    """Identify an already admitted discovery without scanning stored document bodies."""
    return db.execute('SELECT workspace_id FROM workspace_publications WHERE source_id=? AND url=? LIMIT 1',
                      (source_id, publication_url)).fetchone() is not None

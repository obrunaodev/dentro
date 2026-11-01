"""Read bounded technical diagnostics without returning entire PDF bodies or page texts."""
import json


def processing_documents(repo, state='quarantined'):
    """List retained documents and failed page checks for authenticated engineering inspection."""
    if state not in ('quarantined', 'waiting_vision', 'processing', 'validated'):
        raise ValueError('Invalid document processing state')
    with repo.connection() as db:
        rows = db.execute('''SELECT digest,policy_version,state,total_pages,byte_size,validation,updated_at
            FROM document_processing WHERE state=? ORDER BY updated_at DESC LIMIT 20''', (state,)).fetchall()
        result = []
        for row in rows:
            origins = db.execute('SELECT url,publication_url FROM document_origins WHERE digest=? LIMIT 20', (row['digest'],)).fetchall()
            failures = db.execute('''SELECT page,stage,validation FROM document_page_versions
                WHERE digest=? AND policy_version=? ORDER BY page,stage LIMIT 100''',
                (row['digest'], row['policy_version'])).fetchall()
            result.append({**dict(row), 'validation': json.loads(row['validation']),
                           'origins': [dict(origin) for origin in origins],
                           'page_checks': [{**dict(check), 'validation': json.loads(check['validation'])} for check in failures]})
    return result

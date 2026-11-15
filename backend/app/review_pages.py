"""Page through collected publications without returning full PDF bodies."""
import json


def observation_page(repo, before_id=None, limit=100, run_id=None):
    """Use stable observation IDs so new collection runs cannot shift older pages."""
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('Invalid observation page size')
    if before_id is not None and (type(before_id) is not int or before_id < 1):
        raise ValueError('Invalid observation cursor')
    if run_id is not None and (type(run_id) is not int or run_id < 1):
        raise ValueError('Invalid observation run')
    if hasattr(repo,'review_observation_page'):
        return repo.review_observation_page(before_id,limit,run_id)
    conditions, parameters = [], []
    if before_id is not None:
        conditions.append('rowid < ?')
        parameters.append(before_id)
    if run_id is not None:
        conditions.append('run_id = ?')
        parameters.append(run_id)
    where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    with repo.connection() as db:
        rows = db.execute('SELECT rowid AS id,run_id,payload FROM source_observations' + where +
                          ' ORDER BY rowid DESC LIMIT ?', (*parameters, limit + 1)).fetchall()
    items = []
    for row in rows[:limit]:
        item = {'id': row['id'], 'run_id': row['run_id'], **json.loads(row['payload'])}
        item['documents'] = [{**{key: value for key, value in doc.items() if key != 'pages'},
                              'extracted_pages': len(doc.get('pages', []))} for doc in item.get('documents', [])]
        items.append(item)
    return {'items': items, 'next_cursor': items[-1]['id'] if len(rows) > limit else None}

"""Read bounded pages of one selected directory's retained institution claims."""
import base64
import binascii
import hashlib
import json

from .ingestion_inventory_ledger import (_claim_matches_directory, _directories, _directory_matches,
    _directory_receipt, _direct_inventory, _matches, _observation, _receipt)
from .ingestion_storage import identifier

MAX_PAGE = 200


def directory_inventory_page(repo, preferences, target_id, cursor=None, limit=MAX_PAGE):
    """Return a bounded, scope-checked page and reject cursors after evidence changes."""
    identifier(target_id)
    if not isinstance(preferences, dict) or type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise ValueError('Invalid inventory page request')
    with repo.connection() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY' if hasattr(db, 'raw') else 'BEGIN')
        row = db.execute('SELECT id,payload,status,result,updated_at FROM discovery_targets WHERE id=?', (target_id,)).fetchone()
        if row is None or not preferences.get('configured'):
            raise LookupError('Directory is outside the selected scope')
        target = json.loads(row['payload'])
        policy = _directories(db).get(target.get('directory_id'))
        if target.get('kind') != 'directory' or policy is None or not _directory_matches(target, policy, preferences):
            raise LookupError('Directory is outside the selected scope')
        result = json.loads(row['result']) if row['result'] else {}
        directory = _directory_receipt(db, row, target, result, policy)
        if result.get('handoff_state') != 'requested' or not directory['evidence_current']:
            raise ValueError('Directory evidence is not current')
        mode = 'two_page' if isinstance(result.get('observed_institutions'), list) else 'direct'
        if mode == 'direct' and policy.get('detail_pages') is True:
            raise ValueError('Directory inventory has not been collected by the typed reader')
        snapshot = _snapshot(db, row, policy, result, preferences)
        position = _position(cursor, target_id, snapshot, mode)
        items, more, following, invalid = _page_items(db, directory, result, mode, position, limit)
        observations = []
        for item in items:
            if _matches(item.get('scope', {}), preferences) and _claim_matches_directory(item['scope'], target):
                observations.append(_observation(db, directory, item))
        receipt = _receipt([directory], observations, False)
        next_cursor = _cursor(target_id, snapshot, mode, following) if more else None
        return {'directory': directory, 'institutions': receipt['institutions'], 'next_cursor': next_cursor,
                'unassigned_rows_present': invalid, 'expected_institutions': None,
                'basis': 'Directory claims, not a national total. Deduplicate verified entries across pages and directories using deduplication_key.'}


def _snapshot(db, row, policy, result, preferences):
    listing = db.execute('''SELECT lane,state,cursor,payload,checked_at,desired_generation,applied_generation
        FROM ingestion_listing_requests WHERE source_id=? ORDER BY lane''', (result.get('source_id'),)).fetchall()
    scope = {'scopes': sorted(preferences.get('scopes', [])), 'branches': sorted(preferences.get('branches', [])),
             'states': sorted((state['code'], sorted(city['id'] for city in state.get('cities', [])))
                              for state in preferences.get('states', []))}
    direct_head = None
    if not isinstance(result.get('observed_institutions'), list):
        head = db.execute('''SELECT COUNT(*) AS records,CAST(COALESCE(SUM(revision),0) AS BIGINT) AS revisions,
            MAX(updated_at) AS latest FROM discovery_records WHERE source_id=?''', (result.get('source_id'),)).fetchone()
        direct_head = dict(head)
    value = {'target': row['payload'], 'result': row['result'], 'policy': policy,
             'listing': [dict(item) for item in listing], 'record_head': direct_head, 'scope': scope}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _page_items(db, directory, result, mode, position, limit):
    if mode == 'direct':
        items, more, invalid, following = _direct_inventory(db, directory, limit, position)
        return items, more, following, invalid
    rows = sorted(result['observed_institutions'], key=lambda item: (item['record_key'], item['institution_id'], item.get('detail_url') or ''))
    selected = rows[position:position + limit]
    items = [{**item, 'sha256': directory['sha256'], 'archive_key': directory['archive_key'],
              'source_url': directory['source_url']} for item in selected]
    following = position + len(selected)
    return items, following < len(rows), following, False


def _cursor(target, snapshot, mode, position):
    data = json.dumps({'target': target, 'snapshot': snapshot, 'mode': mode, 'position': position}, separators=(',', ':')).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def _position(cursor, target, snapshot, mode):
    if cursor is None:
        return 0 if mode == 'two_page' else ''
    if not isinstance(cursor, str) or not 1 <= len(cursor) <= 4096:
        raise ValueError('Invalid inventory cursor')
    try:
        value = json.loads(base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True))
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise ValueError('Invalid inventory cursor') from None
    if not isinstance(value, dict) or set(value) != {'target', 'snapshot', 'mode', 'position'}:
        raise ValueError('Invalid inventory cursor')
    if value['target'] != target or value['snapshot'] != snapshot or value['mode'] != mode:
        raise ValueError('Directory inventory changed; restart pagination')
    position = value['position']
    if mode == 'two_page' and (type(position) is not int or position < 0):
        raise ValueError('Invalid inventory cursor')
    if mode == 'direct' and (not isinstance(position, str) or not position or len(position) > 240):
        raise ValueError('Invalid inventory cursor')
    return position

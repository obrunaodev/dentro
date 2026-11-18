"""Dispatch edition checks discovered from a reviewed issuer archive."""

from datetime import date

from rebuild.institutions.source import canonical, digest
from rebuild.listings import date_range
from rebuild.listings.daily_dou_store import selected_checkpoint
from rebuild.listings.range_store import previous


def _edition(connection, gazette, day, tag, originals):
    bounds = (day, day)
    root_id = gazette[0]['id']
    identity = date_range.run_identity([gazette], bounds, tag)
    latest = previous(connection, identity, root_id, day)
    if latest is None:
        return None, sorted(url for url, _ in originals), []
    selected = selected_checkpoint(connection, identity, root_id, day)[3]
    seen = {(a['source']['url'], a['source']['document_digest']) for a in selected.get('official_acts', [])}
    missing = sorted(url for url, checksum in originals if (url, checksum) not in seen)
    candidates = {url for url, _ in originals}
    history = sorted({g['url'] for g in selected['gaps'] if g.get('stage') == 'historical_it'
                      and g.get('url') in candidates})
    return latest, missing, history


def _plan(connection, gazette, day, originals, as_of):
    stamp = digest(canonical(sorted(originals)))
    tag = 'authority-' + stamp
    latest, missing, history = _edition(connection, gazette, day, tag, originals)
    if latest and (missing or history) and (latest[0] >= 2 or latest[3]['state'] not in ('blocked','partial')):
        # Retry an exhausted immutable receipt on a later observation date, with one finite retry per day.
        tag = 'authority-' + digest(canonical([stamp, as_of.isoformat()]))
        latest, missing, history = _edition(connection, gazette, day, tag, originals)
    return tag, latest, missing, history


def follow(connection, root_id, ledger, window, gazette, work, observer, token):
    """Resolve one outstanding edition per claim and preserve original proof after a failed retry."""
    checkpoint = selected_checkpoint(connection, ledger, root_id, window[0])[3]
    if 'gazette_rechecks' not in checkpoint:
        return {'phase':'authority','state':'incomplete','reason':'issuer_index_unavailable'}
    groups = {}
    for row in checkpoint['gazette_rechecks']:
        if not row.get('document_digest'):
            return {'phase':'authority','state':'incomplete','reason':'legacy_index_needs_fresh_originals'}
        day = date.fromisoformat(row['date'])
        groups.setdefault(day, set()).add((row['url'], row['document_digest']))
    result = {'phase':'authority','state':'complete','edition_days':len(groups),'checked':0,
              'missing_originals':[], 'history_pending':[]}
    acquired = False
    for day, originals in sorted(groups.items()):
        tag, latest, missing, history = _plan(connection,gazette,day,originals,window[1])
        retry = latest is not None and latest[0] == 1 and latest[3]['state'] in ('partial','blocked')
        if latest is None or ((missing or history) and retry):
            if acquired:
                return {**result, 'state':'pending'}
            export = 'checkpoints-' + digest(canonical(['authority',token,day.isoformat()]))[:32] + '.jsonl'
            date_range.run(connection,[gazette],(day,day),tag,work,max_tasks=1,seconds=100,observer=observer,
                           retry_gaps=retry,export_name=export)
            acquired = True
            latest, missing, history = _edition(connection,gazette,day,tag,originals)
        result['checked'] += 1
        result['missing_originals'].extend(missing)
        result['history_pending'].extend(history)
        if missing or history:
            if latest[0] == 1 and latest[3]['state'] in ('partial','blocked'):
                return {**result, 'state':'pending'}
            result['state'] = 'incomplete'
    return result

"""Consolidate proven duplicate catalog records without deleting their history."""
import json
from datetime import datetime, timezone

from .assessment import normalized
from .notice_details import canonical_notice_id


def _candidates(repo, db):
    rows = db.execute('''SELECT opportunities.id,opportunities.payload,opportunities.category,
        MIN(opportunity_versions.id) AS first_version FROM opportunities
        LEFT JOIN opportunity_versions ON opportunity_versions.opportunity_id=opportunities.id
        WHERE opportunities.category<>'alias' GROUP BY opportunities.id,opportunities.payload,opportunities.category''').fetchall()
    candidates = []
    for row in rows:
        payload = json.loads(row['payload'])
        if payload.get('observation_id') is None:
            continue
        original = db.execute('''SELECT source_runs.source_id,source_observations.payload
            FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
            WHERE source_observations.rowid=?''', (payload['observation_id'],)).fetchone()
        if original is None:
            continue
        proof = repo._notice_proof(original['source_id'], json.loads(original['payload']))
        if proof:
            candidates.append({**dict(row), 'body': payload, 'proof': proof})
    return sorted(candidates, key=lambda item: (item['first_version'] is None,
                  item['first_version'] if item['first_version'] is not None else 0, item['id']))


def _same_identity(repo, first, second):
    first_id = canonical_notice_id(first.get('notice_id'))
    if first_id is None or first_id != canonical_notice_id(second.get('notice_id')):
        return False
    issuer = normalized(first.get('institution') or '')
    if not issuer or issuer != normalized(second.get('institution') or ''):
        return False
    first = {**first, 'notice_id': first_id, 'institution': issuer}
    second = {**second, 'notice_id': first_id, 'institution': issuer}
    return repo._same_notice(first, second)


def _copy_origins(repo, db, canonical, duplicate):
    repo._link_opportunity_evidence(db, canonical['id'], canonical['body']['observation_id'],
                                   'primary', canonical['proof'])
    repo._link_opportunity_evidence(db, canonical['id'], duplicate['body']['observation_id'],
                                   'exact_notice', duplicate['proof'])
    rows = db.execute('SELECT * FROM opportunity_evidence WHERE opportunity_id=?',
                      (duplicate['id'],)).fetchall()
    for row in rows:
        repo._link_opportunity_evidence(db, canonical['id'], row['observation_id'],
                                       'exact_notice', dict(row))


def _record_alias(repo, db, canonical, duplicate):
    proof = {'method': 'exact_notice_identity', 'prior_category': duplicate['category'],
             'canonical': canonical['proof'], 'duplicate': duplicate['proof']}
    _copy_origins(repo, db, canonical, duplicate)
    db.execute('''INSERT INTO opportunity_aliases(alias_id,canonical_id,proof,created_at)
        VALUES (?,?,?,?)''', (duplicate['id'], canonical['id'], json.dumps(proof, ensure_ascii=False),
                             datetime.now(timezone.utc).isoformat()))
    db.execute("UPDATE opportunities SET category='alias' WHERE id=?", (duplicate['id'],))
    from .catalog_projection import invalidate_catalog
    invalidate_catalog(db, duplicate['id'])
    return {'alias_id': duplicate['id'], 'canonical_id': canonical['id'], 'proof': proof}


def reconcile_exact_notices(repo):
    """Alias automatic duplicates only when the issuer, edital identifier and exact evidence agree."""
    if not callable(getattr(repo, 'connection', None)):
        raise ValueError('Invalid notice repository')
    report = {'aliased': [], 'human_review_conflicts': [], 'unmatched': 0}
    with repo.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        pending = _candidates(repo, db)
        while pending:
            canonical = pending.pop(0)
            group = [item for item in pending if _same_identity(repo, canonical['proof'], item['proof'])]
            pending = [item for item in pending if item not in group]
            if not group:
                report['unmatched'] += 1
                continue
            if any(item['body'].get('verification') != 'automatic_evidence' for item in [canonical, *group]):
                report['human_review_conflicts'].append({'opportunity_ids': [item['id'] for item in [canonical, *group]],
                                                         'reason': 'human_reviewed_record'})
                continue
            for duplicate in group:
                report['aliased'].append(_record_alias(repo, db, canonical, duplicate))
    return report


def undo_exact_notice_alias(repo, alias_id):
    """Restore an aliased record's prior category while preserving every version and evidence link."""
    if not callable(getattr(repo, 'connection', None)) or not isinstance(alias_id, str) or not alias_id:
        raise ValueError('Invalid notice alias')
    with repo.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('''SELECT opportunity_aliases.*,opportunities.category FROM opportunity_aliases
            JOIN opportunities ON opportunities.id=opportunity_aliases.alias_id WHERE alias_id=?''', (alias_id,)).fetchone()
        if row is None:
            return {'restored': False, 'alias_id': alias_id, 'reason': 'alias_not_found'}
        proof = json.loads(row['proof'])
        if row['category'] != 'alias':
            return {'restored': False, 'alias_id': alias_id, 'reason': 'category_changed'}
        previous = proof.get('prior_category')
        if previous not in ('confirmed', 'unconfirmed', 'review', 'excluded'):
            raise ValueError('Invalid original alias category')
        db.execute('UPDATE opportunities SET category=? WHERE id=?', (previous, alias_id))
        db.execute('DELETE FROM opportunity_aliases WHERE alias_id=?', (alias_id,))
        from .catalog_projection import invalidate_catalog
        invalidate_catalog(db, alias_id)
        invalidate_catalog(db, row['canonical_id'])
        return {'restored': True, 'alias_id': alias_id, 'canonical_id': row['canonical_id'], 'category': previous}

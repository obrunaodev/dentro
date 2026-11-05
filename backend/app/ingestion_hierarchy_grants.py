"""Track independent owned proof lineage without granting or extending authority."""
import json

from .ingestion_hierarchy_context import current_page_inputs, hierarchy_references, page_fingerprint
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import transaction


def retain_grant_dependencies(db, grant_id, context):
    """Replace at most four lineage pointers for the exact current immutable grant revision."""
    references = hierarchy_references(context['record'])
    db.execute('DELETE FROM ingestion_hierarchy_grant_dependencies WHERE grant_id=?', (grant_id,))
    for proof in references:
        db.execute('INSERT INTO ingestion_hierarchy_grant_dependencies VALUES (?,?,?,?,?)',
            (grant_id, proof.get('requested_url', proof['url']), context['source_id'],
             page_fingerprint(proof, context['reader_revision']), context['record_revision']))
    db.execute('''INSERT INTO ingestion_hierarchy_grant_checks VALUES (?,?) ON CONFLICT(grant_id)
        DO UPDATE SET record_revision=excluded.record_revision''', (grant_id, context['record_revision']))


def grant_dependency_query():
    """Resolve dependency ownership through the active grant, including completed canonical merges."""
    return '''SELECT grant_row.workspace_id FROM ingestion_hierarchy_grant_dependencies pointer
        JOIN ingestion_resource_grants grant_row ON grant_row.id=pointer.grant_id
        WHERE pointer.source_id=? AND pointer.page_url=? AND pointer.page_fingerprint=?
        AND grant_row.active=1 AND grant_row.record_revision=pointer.record_revision'''


def backfill_grant_dependencies(repo, limit=100):
    """Index old v2 grants in bounded rotating turns and retract already stale lineage."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid grant lineage backfill limit')
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('hierarchy_grants','',0) ON CONFLICT DO NOTHING")
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='hierarchy_grants'").fetchone()[0]
        query = _unchecked_query(db) + ' AND grant_row.id>? ORDER BY grant_row.id LIMIT ?'
        rows = db.execute(query, (cursor, limit)).fetchall()
        if not rows and cursor:
            rows = db.execute(query, ('', limit)).fetchall()
    for row in rows:
        try:
            _backfill_grant(repo, row['id'])
        except RouteChanged:
            continue
    with transaction(repo) as db:
        db.execute("UPDATE ingestion_repair_cursors SET cursor=? WHERE kind='hierarchy_grants'",
                   (rows[-1]['id'] if rows else '',))
    return len(rows)


def grant_backfill_pending(db):
    """Hold publication until existing route-authorized ownership proofs have been indexed."""
    return db.execute(_unchecked_query(db) + ' LIMIT 1').fetchone() is not None


def _unchecked_query(db):
    from .repository import LocalRepository
    lineage = LocalRepository._json_field(db, 'version.payload', 'listing_evidence', 'hierarchy_ancestors')
    section = LocalRepository._json_field(db, 'version.payload', 'listing_evidence', 'section_proof')
    menu = LocalRepository._json_field(db, 'version.payload', 'listing_evidence', 'menu_proof')
    auxiliary = LocalRepository._json_field(db, 'version.payload', 'listing_evidence', 'auxiliary_proof')
    old_menu = LocalRepository._json_field(db, 'version.payload', 'field_evidence', 'menu_row')
    unchecked = '(checked.grant_id IS NULL OR checked.record_revision<>grant_row.record_revision)'
    lineage_present = '(' + lineage + ' IS NOT NULL OR ' + section + ' IS NOT NULL OR ' + menu + ' IS NOT NULL OR ' + auxiliary + ' IS NOT NULL)'
    legacy = '(' + old_menu + ' IS NOT NULL AND ' + menu + ' IS NULL)'
    return '''SELECT grant_row.id FROM ingestion_resource_grants grant_row
        JOIN discovery_record_versions version ON version.source_id=grant_row.source_id
        AND version.record_key=grant_row.record_key AND version.revision=grant_row.record_revision
        JOIN ingestion_routes route ON route.id='source:' || grant_row.source_id AND route.mode='v2'
        LEFT JOIN ingestion_hierarchy_grant_checks checked ON checked.grant_id=grant_row.id
        WHERE grant_row.active=1 AND ((''' + unchecked + ' AND ' + lineage_present + ') OR ' + legacy + ')'


def _backfill_grant(repo, grant_id):
    from .ingestion_hierarchy_context import _invalidate_head
    with repo.connection() as db:
        legacy = db.execute('''SELECT version.payload FROM ingestion_resource_grants grant_row
            JOIN discovery_record_versions version ON version.source_id=grant_row.source_id
            AND version.record_key=grant_row.record_key AND version.revision=grant_row.record_revision
            WHERE grant_row.id=? AND grant_row.active=1''', (grant_id,)).fetchone()
    if legacy is not None and _legacy_menu(json.loads(legacy['payload'])):
        return _retract_legacy_menu(repo, grant_id)
    with transaction(repo) as db:
        grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?', (grant_id,)).fetchone()
        if grant is None or not grant['active']:
            return
        capture_routes(db, ['shared-resources', 'source:' + grant['source_id']], 'v2')
        version = db.execute('SELECT payload FROM discovery_record_versions WHERE source_id=? AND record_key=? AND revision=?',
                             (grant['source_id'], grant['record_key'], grant['record_revision'])).fetchone()
        if version is None:
            raise ValueError('Owned grant lacks its immutable discovery input')
        proof = json.loads(grant['payload'])
        context = {'record': json.loads(version['payload']), 'source_id': grant['source_id'],
                   'reader_revision': proof['reader_revision'], 'record_revision': grant['record_revision']}
        references = sorted(hierarchy_references(context['record']), key=lambda item: item.get('requested_url', item['url']))
        # Admission also locks heads before writing grants. Locking in that order
        # closes the migration/head-write race without introducing a reverse wait.
        heads = []
        shared = ' FOR SHARE' if hasattr(db, 'raw') else ''
        for reference in references:
            url = reference.get('requested_url', reference['url'])
            heads.append(db.execute('SELECT payload,reader_revision,generation FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?' + shared,
                                    (grant['source_id'], url)).fetchone())
        exclusive = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?' + exclusive, (grant_id,)).fetchone()
        if current is None or not current['active'] or current['record_revision'] != grant['record_revision'] or current['payload'] != grant['payload']:
            return
        checked = db.execute('SELECT record_revision FROM ingestion_hierarchy_grant_checks WHERE grant_id=?', (grant_id,)).fetchone()
        if checked is not None and checked['record_revision'] == current['record_revision']:
            return
        retain_grant_dependencies(db, grant_id, context)
        for reference, head in zip(references, heads):
            url = reference.get('requested_url', reference['url'])
            fingerprint = page_fingerprint(reference, context['reader_revision'])
            inputs = set()
            if head is not None:
                retained = json.loads(head['payload'])
                inputs = current_page_inputs(retained, head['reader_revision'])
            if fingerprint not in inputs:
                _invalidate_head(db, grant['source_id'], url, head['generation'] if head is not None else 0, fingerprint)


def _legacy_menu(record):
    return ('menu_row' in record.get('field_evidence', {})
            and 'menu_proof' not in record.get('listing_evidence', {}))


def _retract_legacy_menu(repo, grant_id):
    from .ingestion_storage import canonical_workspace, lock_admission_pool, lock_workspace_plan, workspace_plan
    from .ingestion_hierarchy_invalidation import _dirty_workspace
    with transaction(repo) as db:
        lock_admission_pool(db)
        grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?', (grant_id,)).fetchone()
        if grant is None or not grant['active']:
            return
        lock_workspace_plan(db, workspace_plan(db, [grant['workspace_id']]))
        capture_routes(db, ['shared-resources', 'source:' + grant['source_id']], 'v2')
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?' + suffix, (grant_id,)).fetchone()
        if current is None or not current['active'] or current['payload'] != grant['payload'] or current['record_revision'] != grant['record_revision']:
            return
        version = db.execute('SELECT payload FROM discovery_record_versions WHERE source_id=? AND record_key=? AND revision=?',
            (grant['source_id'], grant['record_key'], grant['record_revision'])).fetchone()
        if version is None or not _legacy_menu(json.loads(version['payload'])):
            return
        _dirty_workspace(db, grant['source_id'], canonical_workspace(db, grant['workspace_id']))
        db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE id=?', (grant_id,))
        db.execute('DELETE FROM ingestion_hierarchy_grant_dependencies WHERE grant_id=?', (grant_id,))
        db.execute('''INSERT INTO ingestion_hierarchy_grant_checks VALUES (?,?) ON CONFLICT(grant_id)
            DO UPDATE SET record_revision=excluded.record_revision''', (grant_id, grant['record_revision']))

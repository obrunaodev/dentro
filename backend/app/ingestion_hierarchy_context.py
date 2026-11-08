"""Fence hierarchical navigation against current retained page snapshots."""
import json
import time

from .ingestion_routes import RouteChanged
from .ingestion_storage import encode, identity


def hierarchy_references(record):
    """Read the bounded ancestor chain and the record's own listing-page receipt."""
    from .ingestion_auxiliary_heads import auxiliary_reference
    auxiliary = auxiliary_reference(record)
    if auxiliary is not None:
        return [auxiliary]
    from .ingestion_menu_heads import menu_reference
    menu = menu_reference(record)
    if menu is not None:
        return [menu]
    from .ingestion_section_heads import section_reference
    section = section_reference(record)
    if section is not None:
        return [section]
    receipt = record.get('listing_evidence', {})
    ancestors = receipt.get('hierarchy_ancestors')
    if ancestors is None:
        return []
    if not isinstance(ancestors, list) or len(ancestors) > 3:
        raise ValueError('Invalid institutional hierarchy provenance')
    return [*ancestors, receipt]


def require_hierarchy_pages(db, source, revision, references, lock=True):
    """Reject removed or changed parent edges before fetching or applying descendant work."""
    if type(lock) is not bool or not isinstance(references, list) or len(references) > 4:
        raise ValueError('Invalid institutional hierarchy page references')
    if any(not isinstance(proof, dict) or not {'url', 'sha256', 'archive_key'} <= proof.keys()
           or any(not isinstance(proof[key], str) or not proof[key] for key in ('url', 'sha256', 'archive_key'))
           for proof in references):
        raise ValueError('Invalid institutional hierarchy page proof')
    suffix = ' FOR SHARE' if lock and hasattr(db, 'raw') else ''
    for proof in sorted(references, key=lambda item: item.get('requested_url', item['url'])):
        row = db.execute('''SELECT reader_revision,sha256,archive_key,payload FROM ingestion_hierarchy_pages
            WHERE source_id=? AND page_url=?''' + suffix, (source, proof.get('requested_url', proof['url']))).fetchone()
        if 'auxiliary_proof' in proof:
            from .ingestion_auxiliary_heads import require_auxiliary_reference
            require_auxiliary_reference(db, source, revision, proof, row)
            continue
        if 'menu_proof' in proof:
            from .ingestion_menu_heads import require_menu_head
            require_menu_head(row, proof, revision)
            continue
        if 'section_proof' in proof:
            from .ingestion_section_heads import require_section_head
            require_section_head(row, proof, revision)
            continue
        retained = json.loads(row['payload']) if row is not None else None
        if (row is None or row['reader_revision'] != revision or row['sha256'] != proof['sha256']
                or row['archive_key'] != proof['archive_key'] or retained['url'] != proof['url']
                or retained.get('encoding_evidence') != proof.get('encoding_evidence')):
            raise RouteChanged('Institutional hierarchy parent page changed')


def pinned_hierarchy_pages(db, row, target):
    """Resolve the next frontier's current parent snapshots under the listing transaction."""
    if target['definition']['config'].get('record_reader', {}).get('mode') != 'institution_hierarchy':
        return []
    cursor = json.loads(row['cursor']) if row['cursor'] is not None else {}
    state = cursor.get('hierarchy')
    if state is None:
        return []
    if not isinstance(state, dict) or not state.get('frontier'):
        raise RouteChanged('Institutional hierarchy traversal has no pending page')
    references = state['frontier'][0]['ancestors']
    require_hierarchy_pages(db, row['source_id'], target['reader_revision'], references)
    return references


def retain_hierarchy_page(db, current, target, result):
    """Publish one current page head atomically with its observations and frontier checkpoint."""
    mode = target['definition']['config'].get('record_reader', {}).get('mode')
    if mode == 'auxiliary_event':
        from .ingestion_auxiliary_heads import retain_auxiliary_head
        pages = result.get('search_batch', {}).get('pages', [])
        if not pages and result['status'] == 'failed':
            return
        if len(pages) != 1:
            raise ValueError('Auxiliary listing requires exactly one observed canonical page')
        return retain_auxiliary_head(db, current['source_id'], target['reader_revision'], current['cycle_generation'], pages[0])
    if mode == 'institution_menu':
        from .ingestion_menu_heads import retain_menu_head
        return retain_menu_head(db, current, target, result)
    if mode == 'institution_sections':
        from .ingestion_section_heads import retain_section_head
        return retain_section_head(db, current, target, result)
    if mode != 'institution_hierarchy':
        return
    pages = result.get('search_batch', {}).get('pages', [])
    if not pages and result.get('search_batch', {}).get('hierarchy_gaps'):
        return
    if len(pages) != 1:
        raise ValueError('Institutional hierarchy turn must contain exactly one page')
    receipt = pages[0]
    require_hierarchy_pages(db, current['source_id'], target['reader_revision'], receipt['hierarchy_ancestors'])
    key = (current['source_id'], receipt['requested_url'])
    db.execute('''INSERT INTO ingestion_hierarchy_pages VALUES (?,?,0,0,'','','{}',0,0) ON CONFLICT DO NOTHING''', key)
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    previous = db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?' + suffix, key).fetchone()
    generation = previous['generation']
    old = current_page_inputs(json.loads(previous['payload']), previous['reader_revision']) if generation else set()
    new = current_page_inputs(receipt, target['reader_revision'])
    for fingerprint in sorted(old ^ new):
        _invalidate_head(db, current['source_id'], receipt['requested_url'], generation, fingerprint)
    db.execute('''UPDATE ingestion_hierarchy_pages SET reader_revision=?,cycle_generation=?,sha256=?,archive_key=?,
        payload=?,updated_at=?,generation=generation+1 WHERE source_id=? AND page_url=?''',
        (target['reader_revision'], current['cycle_generation'], receipt['sha256'], receipt['archive_key'],
         encode(receipt), int(time.time()), *key))


def page_fingerprint(receipt, reader_revision):
    """Identify the exact observed page interpretation that authorizes descendant work."""
    if 'auxiliary_proof' in receipt:
        from .ingestion_auxiliary_heads import auxiliary_fingerprint
        return auxiliary_fingerprint(receipt, reader_revision)
    if 'menu_proof' in receipt:
        from .ingestion_menu_heads import menu_fingerprint
        return menu_fingerprint(receipt, reader_revision)
    if 'section_proof' in receipt:
        from .ingestion_section_heads import section_fingerprint
        return section_fingerprint(receipt, reader_revision)
    return identity({'reader_revision': reader_revision,
        **{key: receipt.get(key) for key in ('url', 'sha256', 'archive_key', 'encoding_evidence')}})


def current_page_inputs(receipt, reader_revision):
    """Expand only the bounded current proof inputs of the page's actual declared protocol."""
    if 'auxiliary_map' in receipt:
        from .ingestion_auxiliary_heads import auxiliary_inputs
        return auxiliary_inputs(receipt, reader_revision)
    if 'menu_map' in receipt:
        from .ingestion_menu_heads import menu_inputs
        return menu_inputs(receipt, reader_revision)
    if 'section_map' in receipt:
        from .ingestion_section_heads import section_inputs
        return section_inputs(receipt, reader_revision)
    return {page_fingerprint(receipt, reader_revision)}


def _invalidate_head(db, source, url, generation, fingerprint):
    affected = db.execute('''SELECT 1 FROM ingestion_hierarchy_dependencies pointer
        JOIN contest_workspaces workspace ON workspace.id=pointer.workspace_id
        WHERE pointer.source_id=? AND pointer.page_url=? AND pointer.page_fingerprint=?
        AND ''' + current_workspace_pointer(db) + ' LIMIT 1', (source, url, fingerprint)).fetchone()
    if affected is None:
        from .ingestion_hierarchy_grants import grant_dependency_query
        affected = db.execute(grant_dependency_query() + ' LIMIT 1', (source, url, fingerprint)).fetchone()
    if affected is None:
        return
    event = identity({'source': source, 'url': url, 'generation': generation, 'input': fingerprint})
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    db.execute('SELECT revision FROM catalog_state WHERE id=1' + suffix).fetchone()
    db.execute('''INSERT INTO ingestion_hierarchy_invalidations VALUES (?,?,?,?,'','pending',?) ON CONFLICT DO NOTHING''',
               (event, source, url, fingerprint, int(time.time())))
    db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
    db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')


def retain_hierarchy_dependencies(db, context, workspace):
    """Bind current admitted identity proof independently of newer, still-uninspected cards."""
    references = hierarchy_references(context['record'])
    db.execute('DELETE FROM ingestion_hierarchy_dependencies WHERE workspace_id=?', (workspace['id'],))
    if not references:
        return
    for proof in references:
        db.execute('''INSERT INTO ingestion_hierarchy_dependencies VALUES (?,?,?,?,?,?)''',
            (workspace['id'], context['source_id'], proof.get('requested_url', proof['url']),
             context['record_key'], context['record_revision'], page_fingerprint(proof, context['reader_revision'])))


def current_workspace_pointer(db):
    """Match the currently admitted identity revision rather than a newer pending discovery card."""
    from .repository import LocalRepository
    field = LocalRepository._json_field
    return (field(db, 'workspace.payload', 'identity_evidence', 'source_id') + '=pointer.source_id AND '
            + field(db, 'workspace.payload', 'identity_evidence', 'record_key') + '=pointer.record_key AND '
            + field(db, 'workspace.payload', 'identity_evidence', 'record_revision') + '=CAST(pointer.record_revision AS TEXT)')

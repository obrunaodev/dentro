"""Integrate bounded PDF relationship evidence with the fenced gazette index."""
import json

from .ingestion_annex_relationship import relate_annex
from .ingestion_storage import identity


def attach_internal_links(document, pages, boundary, metadata):
    """Attach only metadata produced by the admitted worker or its immutable cache."""
    if not isinstance(document,dict) or not isinstance(pages,list) or len(pages)>8 or not isinstance(boundary,dict) or not isinstance(metadata,dict):
        raise ValueError('Invalid annex metadata batch')
    if 'annex_start_pattern' not in boundary:
        return
    for page in pages:
        if page['page'] not in metadata:
            raise ValueError('Missing supervised PDF link metadata')
        page['_pdf_internal_links']=metadata[page['page']]


def resolve_batch_annexes(repo, index, edition, acts):
    """Relate completed annexes without treating the preceding publication as their owner."""
    if not isinstance(index, dict) or not isinstance(edition, dict) or not isinstance(acts, list):
        raise ValueError('Invalid indexed annex batch')
    if not any(act.get('is_annex') for act in acts):
        return acts
    with repo.connection() as db:
        generation = repo._json_field(db, 'payload', 'index_generation')
        references = repo._json_field(db, 'payload', 'annex_references')
        rows = db.execute("SELECT payload FROM gazette_index_acts WHERE index_id=? AND state='confirmed' AND "
            + generation + '=? AND '+references+' IS NOT NULL LIMIT 129', (index['id'],str(edition['generation']))).fetchall()
    parents = [json.loads(row['payload']) for row in rows]
    parents = [act for act in parents if act.get('index_generation') == edition['generation'] and not act.get('is_annex')]
    parents += [act for act in acts if not act.get('is_annex') and act.get('annex_references')]
    if len(rows) > 128 or len(parents) > 128:
        return [{**act, 'boundary_confirmed':False, 'reason':'annex_parent_limit'} if act.get('is_annex') else act for act in acts]
    return [relate_annex(act, parents, edition['document']['sha256']) if act.get('is_annex') else act for act in acts]


def annex_parent_current(db, index, edition, act):
    """Fence an annex relationship against its current parent and selected page decisions."""
    from .ingestion_gazette_validation import require_act_pages
    from .ingestion_routes import RouteChanged
    proof = act['annex_relationship']
    row = db.execute('SELECT payload FROM gazette_index_acts WHERE index_id=? AND unit_key=? AND state=\'confirmed\'',
                     (index['id'], proof['parent_unit_key'])).fetchone()
    parent = json.loads(row['payload']) if row else None
    if (parent is None or parent.get('index_generation') != edition['generation']
            or relate_annex(act, [parent], edition['document']['sha256']) != act):
        raise RouteChanged('Annex parent evidence changed')
    from .ingestion_gazette_validation import require_act_closing
    for unit in (parent,act):
        if 'closing_evidence' in unit:
            require_act_closing(db,edition['document']['sha256'],unit['closing_evidence'])
    require_act_pages(db, edition['document']['sha256'], parent.get('page_evidence', {}))
    require_act_pages(db, edition['document']['sha256'], act.get('page_evidence', {}))
    return identity({'resource':index['resource_key'], 'unit':parent['unit_key']})

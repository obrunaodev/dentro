"""Integrate bounded PDF relationship evidence with the fenced gazette index."""
import json
import sys

from .ingestion_annex_relationship import relate_annex
from .ingestion_pdf import archived_pdf_path
from .ingestion_storage import identity
from .pdf_text import ExtractionError, _bounded_output


def attach_internal_links(document, pages, boundary):
    """Read original link metadata only for explicitly configured annex readers."""
    if not isinstance(document, dict) or not isinstance(pages, list) or len(pages) > 8 or not isinstance(boundary, dict):
        raise ValueError('Invalid annex metadata batch')
    if not pages or 'annex_start_pattern' not in boundary:
        return
    try:
        raw = _bounded_output([sys.executable, '-m', 'app.pdf_internal_links', archived_pdf_path(document),
            document['sha256'], json.dumps([page['page'] for page in pages])], timeout=30)
        links = json.loads(raw)
        if not isinstance(links, list) or len(links) > 1024:
            raise ValueError('Invalid PDF link metadata receipt')
    except (OSError, ValueError, ExtractionError) as error:
        links = [{'state':'metadata_unavailable', 'error':type(error).__name__}]
    for page in pages:
        page['_pdf_internal_links'] = [link for link in links if link.get('source_page') == page['page'] or link['state'] == 'metadata_unavailable']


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
    require_act_pages(db, edition['document']['sha256'], parent.get('page_evidence', {}))
    require_act_pages(db, edition['document']['sha256'], act.get('page_evidence', {}))
    return identity({'resource':index['resource_key'], 'unit':parent['unit_key']})

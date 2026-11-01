"""Connect separately located diary acts to their observed public concurso documents."""

from .banks import bank_link
from .documents import discovered_links, enrich_observation, unresolved_links
from .gazette_acts import extract_gazette_leads


def _origin(source, lead):
    document = lead['documents'][0]
    origin = {key: lead[key] for key in ('parent_url', 'edition_url', 'published_at', 'page',
                                        'notice_identifiers', 'institution') if key in lead}
    origin.update(source=source, act_url=lead['url'], act_isolated=document['act_isolated'])
    origin.update({key: document[key] for key in ('url', 'source_url', 'sha256', 'archive_key',
                                                  'original_sha256', 'original_archive_key',
                                                  'act_sha256', 'boundary_evidence', 'download_url',
                                                  'edition_sha256') if key in document})
    return origin


def enrich_gazette_leads(source, result, document_limit, retries=None, offsets=None, cursors=None):
    """Retain every discovered act, processing a bounded child batch with resumable queues."""
    if not isinstance(source, str) or not source or not isinstance(result, dict) or type(document_limit) is not int:
        raise ValueError('Invalid diary lead batch')
    offsets = {} if offsets is None else offsets
    cursors = {} if cursors is None else cursors
    children, processed, completed, tails = [], 0, 0, 0
    seen = {item['url'] for item in result['observations']}
    for parent in result['observations']:
        documents = []
        for document in parent.get('documents', []):
            edition_pages = document.pop('_edition_pages', None)
            documents.append({**document, 'pages': edition_pages} if edition_pages is not None else document)
        for child in extract_gazette_leads(source, {**parent, 'documents': documents}):
            if child['url'] in seen:
                continue
            seen.add(child['url'])
            if child['url'] in offsets and child['url'] not in cursors:
                completed += offsets[child['url']] == 0
                tails += offsets[child['url']] != 0
                continue
            document = child['documents'][0]
            document.update(act_url=child['url'], edition_sha256=document['sha256'])
            child['diary_origin'] = _origin(source, child)
            links = [(item['url'], item.get('evidence', item['literal'])) for item in child['literal_links']]
            document['discovery_gaps'] = unresolved_links(source, child['url'], links, act_context=True)
            inventory, banks, related = discovered_links(source, child['url'], links, context=child)
            cursor = cursors.get(child['url'])
            if cursor is None and (inventory or related):
                related.sort(key=lambda item: bank_link(item['url']) is None)
                cursor = {'pending': [item['url'] for item in related], 'visited': [child['url']],
                          'inventory': inventory, 'banks': banks,
                          'source_authorities': child.get('source_authorities', []),
                          'origins': {item['url']: item['discovered_from'] for item in related}}
            child.update(document_inventory=inventory, bank_discoveries=banks,
                         discovery_cursor=cursor, document_errors=[])
            if cursor is not None and processed < document_limit:
                enriched = enrich_observation(source, child, document_retry_after=retries,
                                               linked_document_offset=offsets.get(child['url'], 0),
                                               discovery_cursor=cursor)
                child = {**enriched, 'documents': [document] + enriched['documents']}
                processed += 1
            children.append(child)
    result['observations'].extend(children)
    pending = sum(bool(item.get('discovery_cursor') or item.get('linked_document_batch', {}).get('next_offset', 0))
                  for item in children)
    result['lead_batch'] = {'discovered': len(children) + completed + tails, 'processed': processed,
                            'pending': pending, 'skipped_completed': completed, 'retained_pdf_tails': tails}
    if pending:
        result['sweep_complete'] = False

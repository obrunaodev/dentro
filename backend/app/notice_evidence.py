"""Reconcile literal facts only across identity-bound official contest documents."""
from urllib.parse import urlsplit

from .evidence_text import opening_document
from .notice_details import canonical_notice_id, governed_notice_ids, notice_identifier, notice_issuer
from .official_context import official_documents
from .document_quality import validated_publication_evidence


def supporting_notice_documents(observation, primary, normalize):
    """Require the opening identity and issuer, or its direct link, before admitting support."""
    if not isinstance(observation, dict) or not isinstance(primary, dict) or not callable(normalize):
        raise ValueError('Invalid notice evidence input')
    identity = canonical_notice_id(notice_identifier(primary))
    issuer = notice_issuer(primary)
    if identity is None or issuer is None or primary.get('kind') == 'amendment' or not opening_document(primary, normalize):
        return []
    result = []
    related = observation.get('related_publications', [])
    if not isinstance(related, list) or any(not isinstance(entry, dict) for entry in related):
        raise ValueError('Invalid related official publications')
    for candidate in official_documents([*related, observation]):
        document = validated_publication_evidence(candidate)
        if document is None:
            continue
        if (document['url'] == primary['url']
                or document.get('publication_coverage') and not any(page['page'] == 1 for page in document['pages'])
                or document.get('kind') in ('exam', 'answer_key', 'gazette_edition', 'gazette_page')
                or document.get('relationship') in ('similar', 'unassociated')
                or opening_document(document, normalize) and document.get('kind') not in ('annex', 'amendment')):
            continue
        actual = canonical_notice_id(notice_identifier(document))
        governed = governed_notice_ids(document)
        if not (actual == identity or governed == {identity}):
            continue
        other = notice_issuer(document)
        header = normalize(' '.join(page['text'] for page in document.get('pages', [])[:2]))[:2500]
        same_issuer = (normalize(other['name']) == normalize(issuer['name']) if other is not None
                       else normalize(issuer['name']) in header)
        direct = (other is None and document.get('discovered_from') == primary['url']
                  and urlsplit(document['url']).hostname == urlsplit(primary['url']).hostname)
        if same_issuer or direct:
            result.append(document)
    return result


def reconcile_notice_fields(fields, evidence, supporting):
    """Combine cited facts while reporting incompatible regimes or selection types explicitly."""
    if not isinstance(fields, dict) or not isinstance(evidence, dict) or not isinstance(supporting, list):
        raise ValueError('Invalid notice facts')
    combined, citations, conflicts = dict(fields), {key: list(value) for key, value in evidence.items()}, []
    all_fields = [fields, *(entry[0] for entry in supporting)]
    for _, proofs in supporting:
        for key, values in proofs.items():
            citations.setdefault(key, []).extend(values)
    if any(entry['role_status'] == 'confirmed_it' for entry in all_fields):
        combined['role_status'] = 'confirmed_it'
    places = dict.fromkeys(place for entry in all_fields for place in (entry['workplace'] or '').split('/') if place)
    combined['workplace'] = '/'.join(places) if places else None
    for key in ('regime', 'selection_kind'):
        values = {entry[key] for entry in all_fields if entry[key] != 'unknown'}
        if len(values) > 1:
            conflicts.append(key + '_conflict')
            combined[key] = 'unknown'
        elif values:
            combined[key] = next(iter(values))
    return combined, citations, conflicts

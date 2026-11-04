"""Expose collected official evidence without exposing private study documents."""
import hashlib
import re
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .notice_details import document_notice_matches, canonical_notice_id, notice_identifier, governed_notice_ids
from collectors.authority import configured_publisher_roots, legacy_evidence_role, publisher_role, source_host
from collectors.catalog_scope import CATALOG_YEARS


def _authorized_document(observation, document):
    authorities = observation.get('source_authorities', []) + document.get('source_authorities', [])
    definition = observation.get('source_definition')
    if isinstance(definition, dict) and {'role', 'allowed_hosts', 'path_prefix', 'config'} <= definition.keys():
        return publisher_role(document['url'], configured_publisher_roots(definition), authorities) is not None
    if 'record_type' in observation or observation.get('ingestion_version') == 2:
        return False
    # Keep previously stored libraries readable until their missing grants are requalified.
    # This compatibility policy is never used by the crawler's permitted_url boundary.
    origin = observation.get('diary_origin', {})
    roots = [(observation['url'], 'institution')]
    roots.extend((origin[key], 'gazette') for key in ('act_url', 'source_url') if isinstance(origin.get(key), str))
    return legacy_evidence_role(document['url'], roots, authorities) is not None


def _belongs_to_contest(observation, document):
    if document.get('relationship') == 'unassociated':
        return False
    if (observation.get('relationship') in ('same_contest', 'similar')
            or document.get('relationship') in ('same_contest', 'similar')):
        return True
    return document_notice_matches(observation, document) is not False


def _belongs_to_focus(observation, document, focus):
    if focus is None:
        return True
    if document.get('relationship') in ('same_contest', 'similar') or observation.get('relationship') in ('same_contest', 'similar'):
        return True
    details = focus.get('details') or {}
    expected = canonical_notice_id(details.get('notice_id'))
    if document['url'] in (focus.get('source_url'), details.get('notice_url')):
        return True
    if expected is None:
        return True
    actual = canonical_notice_id(notice_identifier(document))
    if actual is None:
        actual = canonical_notice_id(notice_identifier({'pages': [{'text': document.get('title', document.get('label', ''))}]}))
    if expected in governed_notice_ids(document):
        return True
    if actual is not None:
        return actual == expected
    years = [int(year) for year in re.findall(r'/((?:19|20)\d{2})/', urlsplit(document['url']).path)]
    cutoff_year = datetime.now(ZoneInfo('America/Sao_Paulo')).year - CATALOG_YEARS
    return not years or max(years) >= cutoff_year


def official_documents(observations: list[dict], focus=None) -> list[dict]:
    """Merge collected versions by URL, retaining the latest successfully extracted pages."""
    if not isinstance(observations, list) or focus is not None and not isinstance(focus, dict):
        raise ValueError('Invalid official document context')
    documents = {}
    for observation in observations:
        for document in observation.get('documents', []):
            if (not _authorized_document(observation, document) or not _belongs_to_contest(observation, document)
                    or not _belongs_to_focus(observation, document, focus)):
                documents.pop(document['url'], None)
                continue
            url = document['url']
            previous = documents.get(url)
            if (previous and previous.get('pages') and not document.get('pages')
                    and previous.get('sha256') == document.get('sha256')):
                continue
            documents[url] = {**document, 'id': 'official-' + hashlib.sha256(url.encode()).hexdigest()[:24],
                              'is_primary_notice': bool(focus and url in (focus.get('source_url'), (focus.get('details') or {}).get('notice_url'))),
                              'title': document.get('title') or document.get('label') or observation['title'],
                              'relationship': document.get('relationship') or observation.get('relationship'),
                              'observation_url': observation['url'],
                              'published_at': _publication_date(document.get('published_at') or observation.get('published_at'))}
        if observation.get('excerpt') and not observation.get('documents'):
            url = observation.get('workbook_url') or observation['url']
            if source_host(url) is None:
                continue
            if url in documents and documents[url].get('pages'):
                continue
            location = observation.get('page') or 'trecho'
            if observation.get('sheet') and observation.get('row'):
                location = f"{observation['sheet']}, linha {observation['row']}"
            excerpt = {'url': url, 'title': observation['title'],
                       'pages': [{'page': location, 'text': observation['excerpt']}]}
            if not _belongs_to_focus(observation, excerpt, focus):
                continue
            documents[url] = {**excerpt, 'id': 'official-' + hashlib.sha256(url.encode()).hexdigest()[:24],
                              'url': url, 'title': observation['title'], 'kind': 'publication',
                              'status': 'excerpt_only',
                              'observation_url': observation['url'], 'published_at': _publication_date(observation.get('published_at'))}
    return sorted(documents.values(), key=lambda document: (not bool(document.get('published_at')),
                  document.get('published_at') or '', document['url']))


def document_metadata(documents: list[dict]) -> list[dict]:
    """Return source links and extraction status while keeping full text server-side."""
    keys = ('id', 'url', 'title', 'kind', 'status', 'sha256', 'observation_url', 'relationship', 'text_normalization', 'published_at')
    result = []
    for document in documents:
        item = {**{key: document[key] for key in keys if key in document},
                'extracted_pages': len(document.get('pages', []))}
        validation = document.get('validation', {})
        if type(validation.get('total_pages')) is int:
            item['processing_coverage'] = {'status': 'complete' if not validation.get('unresolved_pages') else
                'quarantined' if document.get('status') == 'quarantined' else 'partial',
                'accepted_pages': len(document.get('pages', [])), 'total_pages': validation['total_pages']}
        result.append(item)
    return result


def _publication_date(value):
    if not isinstance(value, str):
        return None
    for pattern in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(value[:10], pattern).date().isoformat()
        except ValueError:
            continue
    return None

"""Expose collected official evidence without exposing private study documents."""
import hashlib
from datetime import datetime

from .notice_details import document_notice_matches
from collectors.authority import publisher_role, source_host


def _authorized_document(observation, document):
    origin = observation.get('diary_origin', {})
    roots = [(observation['url'], 'institution')]
    roots.extend((origin[key], 'gazette') for key in ('act_url', 'source_url') if isinstance(origin.get(key), str))
    authorities = observation.get('source_authorities', []) + document.get('source_authorities', [])
    return publisher_role(document['url'], roots, authorities) is not None


def _belongs_to_contest(observation, document):
    if document.get('relationship') == 'unassociated':
        return False
    if (observation.get('relationship') in ('same_contest', 'similar')
            or document.get('relationship') in ('same_contest', 'similar')):
        return True
    return document_notice_matches(observation, document) is not False


def official_documents(observations: list[dict]) -> list[dict]:
    """Merge collected versions by URL, retaining the latest successfully extracted pages."""
    documents = {}
    for observation in observations:
        for document in observation.get('documents', []):
            if not _authorized_document(observation, document) or not _belongs_to_contest(observation, document):
                documents.pop(document['url'], None)
                continue
            url = document['url']
            previous = documents.get(url)
            if (previous and previous.get('pages') and not document.get('pages')
                    and previous.get('sha256') == document.get('sha256')):
                continue
            documents[url] = {**document, 'id': 'official-' + hashlib.sha256(url.encode()).hexdigest()[:24],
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
            documents[url] = {'id': 'official-' + hashlib.sha256(url.encode()).hexdigest()[:24],
                              'url': url, 'title': observation['title'], 'kind': 'publication',
                              'status': 'excerpt_only', 'pages': [{'page': location,
                                                                   'text': observation['excerpt']}],
                              'observation_url': observation['url'], 'published_at': _publication_date(observation.get('published_at'))}
    return sorted(documents.values(), key=lambda document: (not bool(document.get('published_at')),
                  document.get('published_at') or '', document['url']))


def document_metadata(documents: list[dict]) -> list[dict]:
    """Return source links and extraction status while keeping full text server-side."""
    keys = ('id', 'url', 'title', 'kind', 'status', 'sha256', 'observation_url', 'relationship', 'text_normalization', 'published_at')
    return [{**{key: document[key] for key in keys if key in document},
             'extracted_pages': len(document.get('pages', []))} for document in documents]


def _publication_date(value):
    if not isinstance(value, str):
        return None
    for pattern in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(value[:10], pattern).date().isoformat()
        except ValueError:
            continue
    return None

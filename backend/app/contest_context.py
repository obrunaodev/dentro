"""Expose the selected contest's recorded facts and publication index to grounded chat."""
import json


def contest_context(opportunity, documents):
    """Build a citable index so metadata remains available even when a PDF needs extraction."""
    if not isinstance(opportunity, dict) or not isinstance(documents, list):
        raise ValueError('Invalid contest context')
    fields = ('title', 'institution', 'jurisdiction', 'status', 'role_status', 'workplace', 'regime',
              'selection_kind', 'registration_deadline', 'source_url', 'lifecycle', 'details')
    facts = {key: opportunity[key] for key in fields if key in opportunity}
    pages = [{'page': 'dados oficiais', 'text': json.dumps(facts, ensure_ascii=False)}]
    for document in documents:
        metadata = {key: document.get(key) for key in ('title', 'url', 'kind', 'published_at', 'status')}
        pages.append({'page': document['id'], 'text': json.dumps(metadata, ensure_ascii=False)})
    return {'id': 'contest-' + opportunity['id'], 'title': 'Dados registrados do concurso e índice das publicações', 'pages': pages}

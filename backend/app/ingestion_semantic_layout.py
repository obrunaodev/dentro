"""Request bounded layout evidence when readable native vacancy tables yield no role facts."""
import json
import re

from collectors.banks import normalized
from .document_quality import POLICY_VERSION
from .ingestion_work import request_association


def semantic_pages(context):
    """Validate the bounded semantic-layout request carried by an owned association."""
    if not isinstance(context, dict):
        raise ValueError('Invalid semantic layout context')
    request = context.get('semantic_layout')
    if request is None:
        return []
    if (not isinstance(request, dict) or set(request) != {'policy', 'pages'} or type(request['policy']) is not int or request['policy'] != 1
            or not isinstance(request['pages'], list) or not 1 <= len(request['pages']) <= 8
            or any(type(page) is not int or page < 1 for page in request['pages'])
            or sorted(set(request['pages'])) != request['pages']):
        raise ValueError('Invalid bounded semantic layout request')
    return request['pages']


def request_vacancy_layout(db, repo, association, document, pages, facts):
    """Advance owned work once for an explicit unparsed vacancy header and its adjacent page."""
    if association['unit_key'] != 'whole' or document['media_type'] != 'application/pdf':
        return
    target = json.loads(association['desired_input'])
    selected = set(semantic_pages(target['context']))
    metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                          (document['sha256'], POLICY_VERSION)).fetchone()
    if metadata is None:
        return
    total = metadata[0]
    for page, fact in zip(pages, facts, strict=True):
        text = normalized(page['text'])
        lines = text.splitlines()
        header = any(re.match(r'^\s*(?:area de conhecimento|cargo|emprego)\b', line)
            and re.search(r'\s{2,}(?:escolaridade|requisitos|habilitacao)\b', line)
            and re.search(r'\bvagas\b', ' '.join(lines[index:index+3]))
            for index, line in enumerate(lines))
        # Some vacancy grids use a specialty/code column under a shared cargo.
        header = header or any(re.match(r'^\s*especialidade\s*/\s*area de', line)
            and re.search(r'\bqualificacao(?: exigida)?\b', ' '.join(lines[index:index+4]))
            and re.search(r'\bvagas\b', ' '.join(lines[index:index+4]))
            for index, line in enumerate(lines))
        # Split grouped headers need their next page even when other role facts
        # were already extracted from the same page.
        grouped = (re.search(r'\bcargo\s*/\s*especialidade\b', text) is not None
                   and re.search(r'\bvagas imediatas\b', text) is not None
                   and re.search(r'\blimite de aprovados\b', text) is not None)
        attempted = db.execute("SELECT 1 FROM document_page_versions WHERE digest=? AND page=? AND stage='layout' AND policy_version=?",
                               (document['sha256'], page['page'], POLICY_VERSION)).fetchone()
        if page['_stage'] == 'native' and (grouped or (header and not fact['roles'])) and attempted is None:
            selected.update(range(page['page'], min(total, page['page'] + 1) + 1))
    if not selected or selected == set(semantic_pages(target['context'])) or len(selected) > 8:
        return
    context = {**target['context'], 'semantic_layout': {'policy': 1, 'pages': sorted(selected)}}
    request_association(repo, association['workspace_id'], association['resource_key'], association['unit_key'],
        context, {'method': 'unparsed_native_vacancy_table', 'pages': sorted(selected), 'policy': 1},
        target['source_id'], connection=db)

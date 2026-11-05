"""Separate a concurso's document sections from page-wide explanatory references."""
import re

from collectors.banks import normalized

_REFERENCE = re.compile(r'^(?:legislacao|constituicao|leis?|decretos?|estatutos?|(?:quadro.{0,8})?estrutura de vencimentos)\b')
_FAQ = re.compile(r'\b(?:perguntas? frequentes?|duvidas? frequentes?|faq)\b')
_DOCUMENT_SECTION = re.compile(
    r'^(?:publicacao|publicacoes|documentos?|anexos?|arquivos?|editais?|edital|retificacoes?|retificacao|'
    r'comunicados?|avisos?|convocacoes?|convocacao|resultados?|homologacoes?|homologacao|'
    r'provas?|gabaritos?|recursos?|inscricoes?|inscricao|cronograma|'
    r'diario (?:oficial|do legislativo|da justica))\b')


def document_section_relationship(link):
    """Require a narrower document heading when a page-wide edition has a subordinate section."""
    if (not isinstance(link, dict) or not isinstance(link.get('title'), str)
            or not isinstance(link.get('headings'), list) or any(not isinstance(value, str) for value in link['headings'])):
        raise ValueError('Invalid document section link context')
    headings = [normalized(value).strip() for value in link['headings'] if value.strip()]
    label = normalized(link['title'])
    immediate = headings[-1] if headings else ''
    if '?' in immediate or _FAQ.search(immediate) or _REFERENCE.search(immediate) or _REFERENCE.search(label):
        return False
    if len(headings) <= 1:
        return True
    return _DOCUMENT_SECTION.search(immediate) is not None


def whole_gazette_reference(link):
    """Identify daily-journal links that require isolated-act evidence instead of a whole-file grant."""
    if not isinstance(link, dict) or not isinstance(link.get('title'), str) or not isinstance(link.get('headings'), list):
        raise ValueError('Invalid gazette reference context')
    text = [normalized(link['title']).strip()]
    if link['headings']:
        text.append(normalized(link['headings'][-1]).strip())
    return any(re.match(r'^diario\b', value) for value in text)


def revoke_unqualified_inspected_grants(db, context, workspace, url):
    """Retract only this record's obsolete inspected ownership and request a fresh catalog decision."""
    if not isinstance(context, dict) or not isinstance(workspace, dict) or not isinstance(url, str):
        raise ValueError('Invalid inspected relationship retraction')
    import json
    import time
    from .ingestion_container import link_relationship
    if any(link['url'] == url and link_relationship(link, workspace.get('notice_id'))[0] == 'owned'
           for link in context['inspection']['links']):
        return
    rows = db.execute("""SELECT grant_row.id,grant_row.payload FROM ingestion_resource_grants grant_row
        JOIN linked_resources resource ON resource.resource_key=grant_row.resource_key
        WHERE grant_row.workspace_id=? AND grant_row.source_id=? AND grant_row.record_key=?
        AND grant_row.method='container' AND grant_row.unit_key='whole' AND grant_row.active=1 AND resource.url=?""",
        (workspace['id'], context['source_id'], context['record_key'], url)).fetchall()
    revoked = False
    for row in rows:
        if json.loads(row['payload'])['evidence'].get('inspection') is not None:
            db.execute('UPDATE ingestion_resource_grants SET active=0,updated_at=? WHERE id=?', (int(time.time()), row['id']))
            revoked = True
    if revoked:
        db.execute("""INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1""",
            (workspace['id'],))

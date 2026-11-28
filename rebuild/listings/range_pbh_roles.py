"""Qualify the IT status of a closed PBH vacancy inventory."""
import re

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import normalized
from rebuild.core.encoding import digest
from rebuild.listings.faculty_specialties import _POSITIVE
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MIB
from rebuild.listings.range_pbh_recruitment import PORTAL_PDF


VACANCY_COLUMNS = ('cargo', 'disciplina especialidade', 'habilitacao exigida', 'area de atuacao',
                   'numero de vagas', 'vagas ampla concorrencia', 'vagas candidatos negros',
                   'vagas candidatos com deficiencia', 'jornada de trabalho')
TEACHING = {'1 e 2 ciclos', 'educacao fisica', 'geografia', 'lingua estrangeira moderna ingles', 'matematica',
            'pedagogia', 'historia', 'lingua portuguesa', 'biologia', 'quimica', 'fisica'}
TITLE = 'professor municipal'
OPEN_ROLES = re.compile(r'\bprovimento dos cargos publicos efetivos de (.{1,420}?), nos termos\b')
PRINT_IDENTITY = re.compile(r'\bedital: edital (\d{1,6}/20\d\d)\b.{0,140}?publicada em: (\d{2}/\d{2}/20\d\d)\b')


def _words(value):
    return ' '.join(re.findall(r'[^\W_]+', normalized(value).replace('º', ' ')))


def _table_roles(html):
    reader = ListingHTML(html)
    matched = []
    for table in (node for node in reader.nodes if node['tag'] == 'table'):
        rows = [node for node in reader.nodes if node['tag'] == 'tr'
                and any(parent is table for parent in node['parents'])]
        columns = {id(row): [] for row in rows}
        for cell in reader.nodes:
            if cell['tag'] in ('th', 'td') and cell['parents'] and id(cell['parents'][-1]) in columns:
                columns[id(cell['parents'][-1])].append(cell)
        cells = list(columns.values())
        if cells and tuple(_words(''.join(node['text'])) for node in cells[0][:9]) == VACANCY_COLUMNS:
            matched.append(cells)
    if len(matched) != 1 or not 2 <= len(matched[0]) <= 41:
        return []
    roles = []
    for row in matched[0][1:]:
        if len(row) != 10 or any(cell['attrs'].get(key, '1') != '1' for cell in row for key in ('rowspan', 'colspan')):
            return []
        text = [' '.join(''.join(cell['text']).split()) for cell in row]
        totals = [re.fullmatch(r'(\d{1,4})(?: \([^)]+\))?', value) for value in text[4:8]]
        if not all(totals):
            return []
        total, general, black, disabled = (int(value[1]) for value in totals)
        if not text[0] or not text[1] or not total or general + black + disabled != total:
            return []
        roles.append({'title': text[0], 'specialty': text[1], 'vacancies': total})
    return roles


def _print_roles(pages):
    source = '\n'.join(pages)
    annex = re.findall(r'(?ims)^[ \t]*ANEXO II[ \t]*$\s*(.*?)^[ \t]*ANEXO III[ \t]*$', source)
    if len(annex) != 1:
        return set()
    lines = [line.strip() for line in annex[0].splitlines() if line.strip()]
    if not lines or not re.fullmatch(r'cargo efetivo a ser provido (?:na|no) [a-z0-9 ]{2,60} '
                                     r'licenciatura equivalente da pnd', _words(lines[0])):
        return set()
    roles = []
    for line in lines[1:]:
        columns = re.split(r'\s{2,}', line)
        if len(columns) != 2 or not columns[1]:
            return set()
        roles.append(_words(columns[0]))
    return set(roles) if len(set(roles)) == len(roles) else set()


def _revision(fetch, item, original, expected, deadline):
    amendments = [row for row in item['attachments'] if 'retific' in normalized(row['title'])]
    if not amendments:
        return {}
    last = max(row['date'] for row in amendments)
    consolidated = [row for row in amendments if row['date'] == last
                    and normalized(row['title']) == 'edital retificado']
    if len(consolidated) != 1:
        return None
    urls = consolidated[0]['attachment_urls']
    if len(urls) != 1 or not PORTAL_PDF.fullmatch(urls[0]):
        return None
    response = fetch(urls[0], parent=item['url'], limit=8 * MIB)
    if response.url != urls[0] or response.status != 200 or response.headers.get('content-type', '').partition(';')[0] != 'application/pdf':
        return None
    revised = _pdf_text(response.raw, deadline)
    original_heading, revised_heading = normalized(original[0]), normalized(revised[0])
    identity = PRINT_IDENTITY.findall(original_heading)
    if len(identity) != 1 or PRINT_IDENTITY.findall(revised_heading) != identity:
        return None
    before = OPEN_ROLES.search(original_heading)
    after = OPEN_ROLES.search(revised_heading)
    if not before or not after or before[1] != after[1] or _print_roles(revised) != expected:
        return None
    return {'revision_url': response.url, 'revision_digest': digest(response.raw)}


def offered_roles(fetch, item, pages, original_html, deadline):
    """Classify only when the entire vacancy table and its current official print agree."""
    roles = _table_roles(original_html)
    expected = {_words(row['title']) + ' de ' + _words(row['specialty']) for row in roles}
    if not roles or len(expected) != len(roles) or expected != _print_roles(pages):
        return {}
    if any(_POSITIVE.search(normalized(row['title'] + ' ' + row['specialty'])) for row in roles):
        state = 'eligible'
    elif all(_words(row['title']) == TITLE and _words(row['specialty']) in TEACHING for row in roles):
        state = 'ineligible'
    else:
        return {}
    try:
        revision = _revision(fetch, item, pages, expected, deadline)
    except (OSError, ValueError):
        return {}
    if revision is None:
        return {}
    return {'it_status': state, 'it_role_inventory': {'rows': roles, 'dom_html_digest': digest(original_html.encode()),
                                                       **revision}}

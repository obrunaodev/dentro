"""Retain Receita's comparable historical general-role evidence without inferring IT eligibility."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_court_dspace import _RetainedCourtFetch, _link, _text
from rebuild.listings.range_http import MIB, SourceFailure

STAFF = 'https://www.gov.br/receitafederal/pt-br/acesso-a-informacao/servidores'
HOST = 'www.gov.br'


def _links(fetch, url, parent):
    page = fetch(url, parent=parent, limit=3 * MIB)
    if page.url != url or page.status != 200:
        raise SourceFailure('rfb_history_archive_source_unverified')
    return page, [(normalized(_text(node)), _link(node, url)) for node in read_archive_html(page).links
                  if node['attrs'].get('href') and 'concurso-publico-' in node['attrs']['href']]


def _prior_archive(fetch, authorization):
    latest = int(authorization['published_on'][:4])
    page, links = _links(fetch, STAFF, authorization['source']['url'])
    older = {}
    for caption, url in links:
        year = re.fullmatch(r'concurso publico (20\d\d)', caption)
        if year is None or url != f'{STAFF}/concurso-publico-{year[1]}' or int(year[1]) >= latest:
            continue
        older[int(year[1])] = url
    if not older:
        raise SourceFailure('rfb_history_prior_recruitment_unlisted')
    year = max(older)
    prior, links = _links(fetch, older[year], STAFF)
    urls = {url for label, url in links if label == 'aqui' and url.startswith(prior.url + '/')
            and not urlsplit(url).query and re.search(r'edital-.*consolidado\.pdf$', urlsplit(url).path)}
    if len(urls) != 1:
        raise SourceFailure('rfb_history_consolidated_opening_unverified')
    return year, prior.url, urls.pop(), (digest(page.raw), digest(prior.raw))


def _general_roles(pages, year, roles):
    heading = normalized(pages[0][:4800])
    if ('concurso publico para provimento de vagas nos quadros da carreira tributaria e aduaneira da receita federal'
            not in heading or f'de {year}' not in heading):
        raise SourceFailure('rfb_history_original_opening_unverified')
    body = ' '.join(pages[:3]).replace('\u00a0', ' ')
    match = re.search(r'3\.1[.]?\s+(A remuneração inicial.+?)\s+3\.2[.]?\s+As atribu', body, re.I | re.S)
    if match is None:
        raise SourceFailure('rfb_history_role_table_unverified')
    text = normalized(match[1])
    def clean(value):
        return normalized(value).replace('-', ' ')

    lines = match[1].splitlines()
    printed = []
    for index, line in enumerate(lines[1:-1], 1):
        central = re.search(r'Nível Superior', line, re.I)
        if central is not None:
            cells = [re.split(r'\s{2,}', candidate.strip(), maxsplit=1)[0]
                     for candidate in (lines[index - 1], line[:central.start()], lines[index + 1])]
            printed.append(clean(' '.join(cells)))
    expected = ['analista tributario da receita federal do brasil', 'auditor fiscal da receita federal do brasil']
    if sorted({clean(role) for role in roles}) != expected or sorted(printed) != expected:
        raise SourceFailure('rfb_history_comparable_role_scope_unverified')
    if text.count('diploma de conclusao de') != 2 or text.count('curso superior, em nivel de') != 2:
        raise SourceFailure('rfb_history_general_requirements_unverified')
    return ' '.join(match[1].split())


def classify_rfb_history(fetch, authorization, roles, deadline):
    """Return an archive finding that leaves IT eligibility unresolved."""
    if authorization['lifecycle'] != 'authorized':
        return None
    year, parent, url, index_digests = _prior_archive(fetch, authorization)
    response = fetch(url, parent=parent, limit=5 * MIB)
    if response.url != url or response.headers.get('content-type', '').partition(';')[0] != 'application/pdf':
        raise SourceFailure('rfb_history_original_media_unverified')
    literal = _general_roles(_pdf_text(response.raw, deadline), year, roles)
    document = digest(response.raw)
    return {'state': 'general_roles_observed', 'exam_year': year, 'source_url': url,
            'document_digest': document, 'literal': literal, 'proof_id': digest(canonical(
                [authorization['source']['document_digest'], *index_digests, url, document, literal]))}


def replay_rfb_history(requests, bodies, authorization, roles, deadline):
    """Recompute Receita's historical finding from the retained request chain."""
    fetch = _RetainedCourtFetch(requests, bodies, bodies, (HOST,))
    return classify_rfb_history(fetch, authorization, roles, deadline)

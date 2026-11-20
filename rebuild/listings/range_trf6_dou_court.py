"""Resolve a DOU progress notice through the court's own competition archive."""
from datetime import date
import re

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_trf6_notices import HOME, _day, _follow, _label
from rebuild.listings.range_trf6_staff import (
    DOCUMENTS, ISSUER_NAME, MENU, STAFF, _act_signature, _content, _document_link, _staff_identity,
)
from rebuild.publishers.publisher import portuguese_date


MAGISTRATES = MENU + 'concursos-magistrados/'
ISSUER_ID = 'institution:2fd06473c298fc49ec83e2c51c3a6cd8bad2853352a0598e863792bc6dd0f136'
ISSUER = 'Poder Judiciário/' + ISSUER_NAME
BENEFICIARY = {'institution_id': ISSUER_ID, 'name': ISSUER_NAME + ' (TRF6)',
               'level': 'federal', 'power': 'judiciary', 'jurisdiction_uf': '31', 'jurisdiction_city': None}
COURT_PDF = re.compile(re.escape(HOME) + r'wp-content/uploads/[0-9]{4}/[0-9]{2}/[\w.%()-]+[.]pdf', re.I)
JUDGE_OPENING = re.compile(r'edital de abertura n[ºo.]\s*([1-9][0-9]{0,5}), de ([0-9]{2}/[0-9]{2}/[0-9]{2})')
STAFF_OPENING = re.compile(r'\bedital n[ºo.]\s*[1-9][0-9]{0,5} [-–—] trf da 6[ªa] regiao, de '
                           r'[0-9]{1,2} de [a-z]+ de [0-9]{4}\b')
STAFF_ROLE = r'tecnico judiciario\s*[-–—]\s*area administrativa'
STAFF_RESULT = r'resultado (?:preliminar|final) das opcoes por localidades?'
JUDGE_STAGE = (r'(?:alteracao da data de realizacao da prova oral|convocacao para sessao publica de divulgacao '
               r'dos resultados da prova oral e da avaliacao de titulos)')
MAX_COPIES = 8


def identity(identifier, signed_on, *, kind='edital'):
    """Return the court's printed act identity in the catalog namespace."""
    return {'issuer_id': ISSUER_ID, 'kind': kind, 'identifier': identifier, 'signed_on': signed_on}


def _archive(fetch, parent, family):
    # The reviewed court root provides independent corroboration of the DOU entry.
    home = fetch(HOME, parent=parent, timeout=6)
    if home.url != HOME:
        raise ValueError('TRF6 competition root redirected')
    menu = _follow(home, 'concursos', MENU, fetch)
    if family == 'magistrates':
        return _follow(menu, 'magistrados', MAGISTRATES, fetch), None
    staff = _follow(menu, 'servidores', STAFF, fetch)
    return _follow(staff, 'editais e demais documentos do concurso', DOCUMENTS, fetch), _staff_identity(staff)


def _pdf(response, deadline):
    if response.headers.get('content-type', '').partition(';')[0].strip().lower() != 'application/pdf':
        raise ValueError('TRF6 competition entry did not return a PDF')
    return _pdf_text(response.raw, deadline)[0]


def _owned_copy(text, day, publication):
    edition, page = (publication['locator'][field] for field in ('edition_number', 'page'))
    stamp = f'Publicado em: {day:%d/%m/%Y} | Edição: {edition} | Seção: 3 | Página: {page}'
    header = normalized(f'DIÁRIO OFICIAL DA UNIÃO {stamp} Órgão: {ISSUER}')
    clean = normalized(text)
    if clean.count(header) != 1 or clean.count(publication['url'].lower()) != 1:
        return None
    start, closure, _ = clean.partition(header)[2].partition(
        'este conteudo nao substitui o publicado na versao certificada.')
    title = normalized(publication['title'])
    if not closure or not start.strip().startswith(title + ' ') or publication['url'].lower() in start:
        return None
    # Browser print headers sometimes carry the original URL before the article.
    return start.strip()


def _judge_opening(reader, content, candidate):
    parent = next((node for node in reversed(candidate['parents']) if node['tag'] == 'ul'), None)
    if parent is None:
        raise ValueError('TRF6 magistracy notice lacks an exact archive section')
    openings = []
    for node in _nodes(reader, _selector('a[href]'), content):
        match = JUDGE_OPENING.fullmatch(normalized(_label(node)))
        if match is None:
            continue
        group = next((ancestor for ancestor in reversed(node['parents']) if ancestor['tag'] == 'ul'), None)
        if group is parent:
            openings.append((match, _url(node, MAGISTRATES)))
    if len(openings) != 1:
        raise ValueError('TRF6 magistracy archive section lacks a unique opening')
    (opening, url), = openings
    signed = date.fromisoformat('20' + '-'.join(reversed(opening[2].split('/'))))
    stamp = normalized(portuguese_date(signed)).replace(' ', '-')
    if re.fullmatch(r'https://www[.]in[.]gov[.]br/web/dou/-/edital-de-abertura-n-' + opening[1] +
                    r'-de-' + stamp + r'-[0-9]{1,20}', url) is None:
        raise ValueError('TRF6 magistracy opening lacks its exact DOU link')
    return identity('EDITAL DE ABERTURA Nº ' + opening[1], signed.isoformat())


def _judge_copies(reader, content, day):
    month = f'{day:%Y/%m}/'
    # The index sometimes shows the update date. Match the PDF's own DOU
    # locator and URL rather than treating the index caption date as authoritative.
    for node in _nodes(reader, _selector('a[href]'), content):
        if re.fullmatch('edital de ' + JUDGE_STAGE + r'\s*[-–—]\s*[0-9/-]+', normalized(_label(node))):
            url = _url(node, MAGISTRATES)
            if COURT_PDF.fullmatch(url) and url.startswith(HOME + 'wp-content/uploads/' + month):
                yield node, url


def _staff_row(reader, content, serial, topic):
    pattern = re.compile(r'^([0-9]{2}/[0-9]{2}/[0-9]{4}): edital ' + serial + r' ' + topic + r'\b')
    rows = [(node, match) for node in _nodes(reader, _selector('li'), content)
            if (match := pattern.match(normalized(_label(node))))]
    if len(rows) != 1:
        raise ValueError('TRF6 staff archive lacks one exact notice row')
    (node, match), = rows
    links = [_url(link, DOCUMENTS) for link in _nodes(reader, _selector('a[href]'), node)
             if normalized(_label(link)) == 'pdf']
    if len(links) != 1 or not COURT_PDF.fullmatch(links[0]):
        raise ValueError('TRF6 staff notice lacks an exact archive PDF')
    return _day(match[1]), links[0]


def _staff_opening(archive, reader, content, fetch, reference, day, staff):
    prior_day, prior_url = _staff_row(reader, content, reference, r'de convocacao [-–—] cargo de tecnico judiciario')
    prior = fetch(prior_url, parent=archive.url, timeout=6)
    if prior.url != prior_url or prior_day >= day.isoformat():
        raise ValueError('TRF6 staff call-up is not an earlier exact PDF')
    text = normalized(_pdf(prior, fetch.deadline))
    serial = rf'orgao: {re.escape(normalized(ISSUER))} edital n[ºo.]\s*{reference}(?:/[0-9]{{4}})?\b'
    matches = set(STAFF_OPENING.findall(text))
    prior_stamp = date.fromisoformat(prior_day).strftime('%d/%m/%Y')
    if (not re.search(serial, text) or f'publicado em: {prior_stamp} |' not in text
            or not re.search(STAFF_ROLE, text) or len(matches) != 1):
        raise ValueError('TRF6 staff call-up does not establish its original opening')
    number, signed = _act_signature(matches.pop(), issuer_printed=True)
    _, opening_day = _document_link(archive, (number, signed), staff[0])
    if not signed <= opening_day < prior_day:
        raise ValueError('TRF6 staff opening chronology is unverified')
    return identity(f'EDITAL Nº {number} - TRF DA 6ª REGIÃO', signed)


def resolve_copy(fetch, listing, publication, day, family, heading):
    """Return the unique competition-index PDF, progress text and explicit opening identity."""
    archive, staff = _archive(fetch, listing, family)
    reader, content = _content(archive)
    if family == 'staff':
        stamp, url = _staff_row(reader, content, heading[1], 'do ' + STAFF_RESULT)
        if stamp != day.isoformat():
            raise ValueError('TRF6 staff notice publication date disagrees with DOU')
        candidates = [(None, url)]
    else:
        candidates = list(_judge_copies(reader, content, day))
    if not 1 <= len(candidates) <= MAX_COPIES or len({url for _, url in candidates}) != len(candidates):
        raise ValueError('TRF6 competition archive copy selection is incomplete or ambiguous')
    matches = []
    for node, url in candidates:
        response = fetch(url, parent=archive.url, timeout=6)
        if response.url != url:
            raise ValueError('TRF6 recruitment copy redirected')
        owned = _owned_copy(_pdf(response, fetch.deadline), day, publication)
        if owned is not None:
            matches.append((node, url, digest(response.raw), owned))
    if len(matches) != 1:
        raise ValueError('TRF6 archive lacks one copy of the exact DOU notice')
    (node, url, checksum, owned), = matches
    if family == 'magistrates':
        opening = _judge_opening(reader, content, node)
    else:
        ref = re.search(r'\bitem [0-9]+ do edital ([1-9][0-9]{5,9}) de convocacao para a realizacao de opcao\b', owned)
        if ref is None or not re.search(STAFF_ROLE, owned):
            raise ValueError('TRF6 staff result lacks its exact call-up and role')
        opening = _staff_opening(archive, reader, content, fetch, ref[1], day, staff)
    return url, checksum, owned, opening

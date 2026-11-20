"""Resolve exact staff contest references through the court archive and certified DOU pages."""
from datetime import date
import re
from urllib.parse import urlencode

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_dou import SECTION_BYTES, SECTION_TIMEOUTS, _Page, _read_section, _reader
from rebuild.listings.range_dou_pages import MAX_PDF, VIEWER
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_trf5_acts import ISSUER_NAME, NUMBER, DAY, LONG_DAY, identity, long_day, printed_day
from rebuild.listings.range_trf5_form import HOME, _label, _unique
from rebuild.publishers.publisher import portuguese_date


STAFF = HOME + 'index.php/servidores-e-nomeacoes'
DOU_READERS = ('https://www.in.gov.br/leiturajornal', 'https://www.in.gov.br/web/guest/leiturajornal')
CITATION_HOSTS = frozenset({'www.in.gov.br', 'pesquisa.in.gov.br'})
ISSUER = r'poder judiciario/tribunal regional federal da 5[ªa] regiao'
OPENING_CAPTION = re.compile(r'edital de abertura de inscricoes \(dou de (' + DAY + r'), secao 3\)')
OPENING_TITLE = re.compile(r'edital n[ºo.]\s*(' + NUMBER + r'), de ' + LONG_DAY)
HOMOLOGATION_REF = re.compile(r'\bedital n[ºo.]\s*(' + NUMBER + r')/(20\d{2}), de abertura de '
                              r'inscricoes do concurso publico, publicado no diario oficial da uniao de ('
                              + DAY + r'), secao 3\b')
LOCATOR = re.compile(r'[1-9][0-9]{0,3}')
JOURNAL = {'DO1': 515, 'DO3': 530}
RETRYABLE = SECTION_TIMEOUTS | {'scope_budget_exhausted', 'http_502', 'http_503', 'http_504'}


def _staff_opening_day(home, signed, fetch):
    links = {_url(node, HOME) for node in read_archive_html(home).links
             if normalized(_label(node)) == 'servidores' and 'href' not in node['ambiguous_attrs']}
    if STAFF not in links:
        raise SourceFailure('trf5_citations_staff_archive_unverified')
    response = fetch(STAFF, parent=HOME)
    if response.url != STAFF:
        raise SourceFailure('trf5_citations_staff_archive_redirected')
    reader = read_archive_html(response)
    table = _unique([node for node in _nodes(reader, _selector('table'))
                     if node['attrs'].get('id') == f'tabela_1{signed.year}'
                     and not any('d-none' in ancestor['attrs'].get('class', '').split()
                                 for ancestor in node['parents'])])
    matches = [(match[1], node) for node in _nodes(reader, _selector('a[onclick]'), table)
               if (match := OPENING_CAPTION.fullmatch(normalized(_label(node))))]
    if len(matches) != 1:
        raise SourceFailure('trf5_citations_staff_opening_date_unverified')
    stamp, link = matches[0]
    row = next((ancestor for ancestor in reversed(link['parents']) if ancestor['tag'] == 'tr'), None)
    if row is None or stamp not in [_label(cell) for cell in _nodes(reader, _selector('td'), row)]:
        raise SourceFailure('trf5_citations_staff_opening_row_unverified')
    published = printed_day(stamp)
    if not 0 <= (published - signed).days <= 14:
        raise SourceFailure('trf5_citations_staff_opening_chronology_unverified')
    return published, {'url': response.url, 'sha256': digest(response.raw)}


def _section(fetch, day, section):
    transient = None
    for base in DOU_READERS:
        url = base + '?' + urlencode({'data': day.strftime('%d-%m-%Y'), 'secao': section.lower()})
        try:
            response = fetch(url, parent=HOME, limit=SECTION_BYTES, timeout=12 if section == 'DO3' else 7)
            if response.url != url:
                raise SourceFailure('trf5_dou_listing_redirected')
            reader = _reader(_Page(response.raw), base, ())
            if reader is None or base not in (reader.listing, DOU_READERS[1]):
                raise SourceFailure('trf5_dou_listing_reader_unverified')
            _, _, rows = _read_section(reader, day, section, url, HOME, lambda *_args, **_options: response)
            return rows, {'url': url, 'sha256': digest(response.raw)}
        except (OSError, ValueError) as error:
            if str(error) in RETRYABLE:
                transient = error
    if transient is not None:
        # Keep the existing member scheduler's bounded retry signal.
        raise transient
    raise SourceFailure('trf5_dou_section_unavailable')


def _certified_text(response, day, section, number, page, deadline):
    if (response.headers.get('content-type', '').partition(';')[0].strip().lower() != 'application/pdf'
            or not response.raw.startswith(b'%PDF-') or b'%%EOF' not in response.raw[-1024:]):
        raise SourceFailure('trf5_dou_certified_response_unverified')
    # DOU content stream order separates columns and keeps the act under its own heading.
    pages = _pdf_text(response.raw, deadline, raw_order=True)
    if len(pages) != 1:
        raise SourceFailure('trf5_dou_certified_page_count_unverified')
    line = normalized(pages[0])
    code = f'{JOURNAL[section]:04}{day:%Y%m%d}{int(page):05}'
    masthead = line[:700]
    date_label = re.escape(normalized(portuguese_date(day)))
    if (not re.search(rf'\bsecao\s+{section[-1]}\b', masthead)
            or not re.search(rf'\bn[ºo°]\s*{number},[^,]{{1,35}},\s*0?{date_label}', masthead)
            or not re.search(rf'\bautenticidade[.]html, pelo codigo {code}\b', line)):
        raise SourceFailure('trf5_dou_certified_locator_unverified')
    return line


def _article(fetch, day, section, kind, number, *, signed=None):
    rows, listing = _section(fetch, day, section)
    pattern = re.compile(kind + r' n[ºo.]\s*' + number + r', de ' + LONG_DAY)
    matches = []
    for row in rows:
        match = pattern.fullmatch(normalized(row['title']))
        if row['section'] != section or not re.fullmatch(ISSUER, normalized(row.get('issuer', ''))) or match is None:
            continue
        when = long_day(*match.groups())
        if (signed is None or when == signed) and when <= day:
            matches.append((row, when))
    if len(matches) != 1:
        raise SourceFailure('trf5_dou_exact_act_unverified')
    row, when = matches[0]
    issue = row['locator']['edition_number']
    page = row['locator'].get('page', '')
    if not LOCATOR.fullmatch(issue) or not LOCATOR.fullmatch(page):
        raise SourceFailure('trf5_dou_listing_locator_unverified')
    url = VIEWER + '?' + urlencode({'captchafield': 'firstAccess', 'data': day.strftime('%d/%m/%Y'),
                                   'jornal': JOURNAL[section], 'pagina': page})
    response = fetch(url, parent=listing['url'], limit=MAX_PDF, timeout=8)
    if response.url != url:
        raise SourceFailure('trf5_dou_certified_page_redirected')
    text = _certified_text(response, day, section, issue, page, fetch.deadline)
    heading = normalized(ISSUER_NAME + ' ' + row['title'])
    if text.count(heading) != 1:
        raise SourceFailure('trf5_dou_certified_heading_unverified')
    owned = text.partition(heading)[2]
    # Resolve only against the text immediately following the court's printed heading.
    return identity(kind, ' '.join(row['title'].upper().split()), when), owned[:3000], {
        'listing': listing, 'article_url': row['url'], 'edition': issue, 'page': int(page),
        'pdf_url': url, 'pdf_sha256': digest(response.raw)}


def resolve_opening(lead, home, fetch):
    """Verify an exact opening from a direct citation or a corroborated homologation bridge."""
    if 'opening_signed' in lead:
        signed = date.fromisoformat(lead['opening_signed'])
        published, index = _staff_opening_day(home, signed, fetch)
        number, source = lead['opening_number'], {'staff_index': index}
    else:
        signed = None
        homologated = date.fromisoformat(lead['homologation_published'])
        _, text, proof = _article(fetch, homologated, 'DO1', 'ato', lead['homologation_number'],
                                  signed=date.fromisoformat(lead['homologation_signed']))
        cites = HOMOLOGATION_REF.findall(text)
        if len(cites) != 1 or 'ibfc' not in text or 'homologar o resultado final do concurso publico' not in text:
            raise SourceFailure('trf5_homologation_opening_citation_unverified')
        number, year, stamp = cites[0]
        published = printed_day(stamp)
        if published.isoformat() != lead['opening_published'] or published >= homologated or published.year != int(year):
            raise SourceFailure('trf5_homologation_opening_citation_disagrees')
        source = {'homologation': proof}
    opening, text, proof = _article(fetch, published, 'DO3', 'edital', number, signed=signed)
    if ('torna publica a realizacao de concurso publico para formacao de cadastro reserva de pessoal' not in text
            or 'instituto brasileiro de formacao e capacitacao - ibfc' not in text
            or opening['signed_on'] >= lead['identity']['signed_on']):
        raise SourceFailure('trf5_dou_staff_opening_scope_unverified')
    return opening, {**source, 'opening': proof}

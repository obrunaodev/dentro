"""Cross-check TRF6 staff opening leads against the court's own staff documents."""
from io import BytesIO
import re

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_http import MIB, Response, SourceFailure
from rebuild.listings.range_trf6_notices import HOME, LIBRARY, NOTICES, _day, _follow, _label


MENU = HOME + 'concursos-2/'
STAFF = MENU + 'concursos-servidores/'
DOCUMENTS = STAFF + 'editaisedocumentos/'
KIND = 'trf6_staff_opening_document'
PDF_LIMIT = 16 * MIB
ISSUER_NAME = 'Tribunal Regional Federal da 6ª Região'
_ACT = re.compile(
    r'edital n(?:[.º°o])?\s+([1-9][0-9]{0,10})(?:\s+[-–—]\s+trf da 6[ªa] regiao)?'
    r', de ([0-9]{1,2} de [a-z]+ de [0-9]{4})'
)
_COMPETITION = r'concurso publico para (?:a )?formacao de cadastro (?:de )?reserva (?:em|nos) cargos de '
_SCOPE = r'(?:dos? )?quadros? de pessoal da justica federal de 1[ºo] e 2[ºo] graus'
_ROLES = r'([a-z ]{2,60}?) e (?:de )?([a-z ]{2,60}?) '
_ROMAN_ORDINALS = ('i', 'ii', 'iii', 'iv', 'v', 'vi', 'vii', 'viii', 'ix', 'x')


def _act_signature(title, *, issuer_printed):
    title = normalized(title)
    match = _ACT.fullmatch(title)
    if match is None or (issuer_printed and re.search(r'trf da 6[ªa] regiao', title) is None):
        return None
    day, = dates(match[2])
    return int(match[1]), day


def _competition_identity(text, prefix='', suffix=''):
    match = re.fullmatch(
        prefix + r'([1-9][0-9]?[ºo]|[ivx]{1,4}) ' + _COMPETITION + _ROLES + _SCOPE + suffix,
        normalized(text),
    )
    if match is None:
        return None
    ordinal = match[1]
    if ordinal[0].isdigit():
        number = int(ordinal[:-1])
    elif ordinal in _ROMAN_ORDINALS:
        number = _ROMAN_ORDINALS.index(ordinal) + 1
    else:
        return None
    return number, match[2], match[3]


def _content(response):
    reader = read_archive_html(response)
    containers = _nodes(reader, _selector('div.ct-inner-content'))
    if len(containers) != 1:
        raise SourceFailure('trf6_staff_content_unverified')
    return reader, containers[0]


def _staff_identity(response):
    reader, content = _content(response)
    identities = {_competition_identity(_label(node), suffix=r' da 6[ªa] regiao')
                  for node in _nodes(reader, _selector('p'), content)}
    identities.discard(None)
    if len(identities) != 1:
        raise SourceFailure('trf6_staff_competition_unverified')
    return identities.pop()


def _document_link(response, signature, ordinal):
    reader, content = _content(response)
    titles = {normalized(_label(node)) for node in _nodes(reader, _selector('title'))
              if node['parents'] and node['parents'][-1]['tag'] == 'head'}
    if len(titles) != 1 or not re.fullmatch(
        rf'editais e demais documentos do {ordinal}[ºo] concurso publico trf6 - justica federal', titles.pop()
    ):
        raise SourceFailure('trf6_staff_document_index_unverified')
    rows = [node for node in _nodes(reader, _selector('li'), content)
            if not any(parent['tag'] == 'li' for parent in node['parents'])]
    matches = []
    for row in rows:
        entry = re.match(r'^([0-9]{2}/[0-9]{2}/[0-9]{4}):\s*(.*?)(?= Formato PDF\b)', _label(row))
        if entry is None or _act_signature(entry[2], issuer_printed=True) != signature:
            continue
        links = [_url(link, response.url) for link in _nodes(reader, _selector('a[href]'), row)
                 if normalized(_label(link)) == 'formato pdf'
                 and sum(parent['tag'] == 'li' for parent in link['parents']) == 2]
        if len(links) != 1 or not re.fullmatch(re.escape(HOME) + r'wp-content/uploads/[\w./%()-]+[.]pdf', links[0], re.I):
            raise SourceFailure('trf6_staff_document_link_unverified')
        matches.append((links[0], _day(entry[1])))
    if len(matches) != 1:
        raise SourceFailure('trf6_staff_document_identity_unverified')
    return matches[0]


def _pdf_identity(raw, signature, identity):
    if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:]:
        raise SourceFailure('trf6_staff_pdf_envelope_unverified')
    with BytesIO(raw) as source:
        pdf = PdfReader(source)
        if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 250:
            raise SourceFailure('trf6_staff_pdf_page_limit')
        pages = len(pdf.pages)
        first = pdf.pages[0].extract_text()
    lines = [normalized(line) for line in first.splitlines() if line.strip()]
    issuer = 'orgao: poder judiciario/' + normalized(ISSUER_NAME)
    signs = [_act_signature(line, issuer_printed=True) for line in lines if line.startswith('edital ')]
    stamped = [match[1] for line in lines if (match := re.fullmatch(
        r'publicado em: ([0-9]{2}/[0-9]{2}/[0-9]{4}) \| edicao: .+', line))]
    if lines.count('diario oficial da uniao') != 1 or lines.count(issuer) != 1 or signs != [signature] or len(stamped) != 1:
        raise SourceFailure('trf6_staff_pdf_act_identity_unverified')
    opening = re.search(
        rf'([1-9][0-9]?[ºo] {_COMPETITION}{_ROLES.rstrip()}) o presidente do tribunal regional federal da 6[ªa] regiao,'
        rf'.{{1,2200}}?torna publica a realizacao de {_COMPETITION}{_ROLES}{_SCOPE} da 6[ªa] regiao\b',
        ' '.join(lines)[:6500],
    )
    if opening is None or (int(opening[1].split()[0][:-1]), *opening.groups()[1:3]) != identity or (
            opening.groups()[3:5] != identity[1:]
    ):
        raise SourceFailure('trf6_staff_pdf_opening_identity_unverified')
    return pages, digest(first.encode()), _day(stamped[0])


def _dspace_get(url, parent, fetch, limit):
    try:
        response = fetch(url, parent=parent, timeout=8, limit=limit)
    except SourceFailure as error:
        # The original URL itself must have rejected the request, even when redirects are followed.
        blocked = re.fullmatch(r'http_([45][0-9]{2})', str(error))
        if blocked and any(
            row['url'] == url and row['parent'] == parent and row['method'] == 'GET'
            and row['status'] == int(blocked[1])
            for row in getattr(fetch, 'receipts', ())
        ):
            return Response(url, b'', int(blocked[1]), {})
        raise
    if response.url != url:
        raise SourceFailure('trf6_dspace_route_redirected')
    return response


def _original_route(url, fetch, result):
    evidence = {'item_url': url, 'item_status': None}
    target = url
    try:
        item = _dspace_get(url, NOTICES, fetch, 3 * MIB)
        evidence['item_status'] = item.status
        if item.status != 200:
            return evidence
        evidence['item_sha256'] = digest(item.raw)
        reader = read_archive_html(item)
        links = {_url(link, item.url) for link in reader.links if normalized(_label(link)) == 'visualizar/abrir'}
        bitstream = url.replace('/handle/', '/bitstream/') + '/'
        if len(links) != 1 or not re.fullmatch(re.escape(bitstream) + r'[1-9][0-9]*/[\w.%()-]+[.]pdf', next(iter(links)), re.I):
            raise SourceFailure('trf6_dspace_bitstream_unverified')
        target = links.pop()
        evidence.update(bitstream_url=target, bitstream_status=None)
        response = _dspace_get(target, url, fetch, PDF_LIMIT)
        evidence['bitstream_status'] = response.status
        if response.status == 200:
            evidence['bitstream_sha256'] = digest(response.raw)
    except (ValueError, OSError) as error:
        result['gaps'].append({'kind': KIND, 'url': target, 'reason': str(error)[:240]})
    return evidence


def attach_staff_opening(home, lead, title, description, fetch, result):
    """Attach supplemental original PDF evidence to a matching TRF6 opening lead."""
    identity = _competition_identity(description, prefix=r'edital do ', suffix=r'\.')
    if identity is None:
        return
    target = lead['url']
    try:
        signature = _act_signature(title, issuer_printed=False)
        if signature is None or LIBRARY.fullmatch(target) is None:
            raise SourceFailure('trf6_staff_lead_identity_unverified')
        original = _original_route(target, fetch, result)
        target = MENU
        menu = _follow(home, 'concursos', MENU, fetch)
        target = STAFF
        staff = _follow(menu, 'servidores', STAFF, fetch)
        if _staff_identity(staff) != identity:
            raise SourceFailure('trf6_staff_lead_competition_mismatch')
        target = DOCUMENTS
        listing = _follow(staff, 'editais e demais documentos do concurso', DOCUMENTS, fetch)
        target, publication_day = _document_link(listing, signature, identity[0])
        pdf = fetch(target, parent=listing.url, limit=PDF_LIMIT)
        content_type = pdf.headers.get('content-type')
        if pdf.url != target or content_type and content_type.partition(';')[0].lower() != 'application/pdf':
            raise SourceFailure('trf6_staff_document_response_unverified')
        pages, first_page_sha256, pdf_day = _pdf_identity(pdf.raw, signature, identity)
    except (ValueError, OSError, PdfReadError) as error:
        result['gaps'].append({'kind': KIND, 'url': target, 'reason': str(error)[:240]})
        return
    lead['alternative_document'] = {
        'kind': KIND, 'url': pdf.url, 'sha256': digest(pdf.raw), 'bytes': len(pdf.raw), 'pages': pages,
        'first_page_text_sha256': first_page_sha256, 'original_route': original,
        'original_status': original.get('bitstream_status', original['item_status']),
        'listing_url': listing.url, 'staff_publication_date': publication_day, 'pdf_publication_date': pdf_day,
        'issuer': ISSUER_NAME, 'act_number': signature[0], 'act_date': signature[1], 'competition_number': identity[0],
    }

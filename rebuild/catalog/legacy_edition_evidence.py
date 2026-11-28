"""Cross-check a retained native DOU opening with its exact public organizer records."""

from datetime import date, datetime
from io import BytesIO
import re
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from rebuild.core.text import dates, normalized
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.listings.daily_dou_article import read_article_evidence
from rebuild.listings.daily_dou_page_scope import printed_tokens, tokens, windows
from rebuild.native.adapter import open_document
from rebuild.catalog.edition_authorization_link import derive
from rebuild.catalog.edition_full_allocation import career_label


_EVENT = re.compile(r'https?://www\.cebraspe\.org\.br/concursos/([A-Za-z0-9_]{1,80})/?\b', re.I)
_RANGE = re.compile(r'de (\d{2}/\d{2}/\d{4}) ate (\d{2}/\d{2}/\d{4}) as (\d{2}:\d{2}), horario oficial de brasilia/df')
_HEADING = re.compile(r'\bedital(?: [a-z0-9-]{1,18}){0,3} n\s*[.º°o]*\s*(\d{1,4})\b')
_CDN = 'https://cdn.cebraspe.org.br/concursos/'
_API = 'https://apis.cebraspe.org.br/cebraspe/eventos/'


def _event_url(text):
    found = {event.upper() for event in _EVENT.findall(text)}
    if len(found) != 1 or 'executado pelo centro brasileiro de pesquisa' not in normalized(text[:20_000]):
        raise ValueError('The exact opening does not designate one qualified organizer event')
    return _API + next(iter(found))


def _stage(event, checked, published_on):
    matches = _RANGE.fullmatch(normalized(event.get('periodoInscricao', '')))
    if event.get('eventoStatus') != 'Abertura' or matches is None or type(event.get('isInscricaoAberta')) is not bool:
        raise ValueError('Organizer registration window remains unverified')
    zone = ZoneInfo('America/Sao_Paulo')
    first = datetime.strptime(matches[1], '%d/%m/%Y').date()
    closes = datetime.strptime(matches[2] + ' ' + matches[3], '%d/%m/%Y %H:%M').replace(tzinfo=zone)
    local = checked.astimezone(zone)
    if date.fromisoformat(published_on) > first or first > closes.date() or local.date() < first:
        raise ValueError('Organizer dates differ from the reviewed opening')
    if local >= closes and not event['isInscricaoAberta']:
        return 'registration_closed'
    # The event supplies the last hour. It cannot establish the first hour.
    if local.date() > first and local < closes and event['isInscricaoAberta']:
        return 'registration_open'
    raise ValueError('Organizer registration status conflicts with its dated window')


def _original_url(event, number, url):
    slug = event.get('eventoURL')
    if type(slug) is not str or slug.upper() != url.rsplit('/', 1)[1]:
        raise ValueError('Organizer response does not bind its exact event URL')
    records = event.get('arquivosEdital')
    if type(records) is not list or not 1 <= len(records) <= 100 or any(type(row) is not dict for row in records):
        raise ValueError('Bounded organizer notices required')
    label = re.compile(rf'edital n\s*[.º°o]*\s*{number} - abertura')
    files = [row['nomeArquivo'] for row in records if isinstance(row.get('descricaoArquivo'), str)
             and label.fullmatch(normalized(row['descricaoArquivo'])) and isinstance(row.get('nomeArquivo'), str)
             and re.fullmatch(r'[A-F0-9]{64}\.pdf', row['nomeArquivo'])]
    if len(files) != 1:
        raise ValueError('One original organizer opening PDF required')
    return f'{_CDN}{slug}/arquivos/{files[0]}'


def _original_matches(raw, reference, link):
    document = PdfReader(BytesIO(raw))
    if not 1 <= len(document.pages) <= 400:
        raise ValueError('Organizer opening exceeds its original PDF bounds')
    first = normalized(document.pages[0].extract_text()[:6500])
    serial = _HEADING.search(first[:250])
    signed = reference['opening']['signed_on']
    if (serial is None or int(serial[1]) != reference['opening']['number']
            or signed not in dates(first[:250]) or link['literal'] not in first
            or career_label(reference['offering']['title']) not in first):
        raise ValueError('Organizer PDF does not repeat the exact original opening and authorization')


def _exact_receipt(receipt, url, medium):
    raw = receipt.get('raw')
    if (receipt.get('requested_url') != url or receipt.get('url') != url
            or receipt.get('hops') != [{'url': url, 'status': 200}]
            or receipt.get('content_type') != medium or not isinstance(raw, bytes)
            or digest(raw) != receipt.get('sha256')):
        raise ValueError('Exact direct official response required')
    checked = datetime.fromisoformat(receipt['retrieved_at'])
    if checked.utcoffset() is None:
        raise ValueError('Dated official response required')
    return raw, checked


def _native_locator(raw, reference, deadline):
    proof = reference['opening']['proof']
    with open_document(raw, deadline=deadline) as document:
        words = document.extract(1, deadline=deadline)['words'][proof['start']:proof['stop']]
    printed, positions = printed_tokens(words)

    def prove(literal, page, *, role):
        wanted = tokens(literal)
        matches = [offset for offset, words in windows(printed, len(wanted)) if words == wanted]
        if role or page != 1 or len(matches) != 1:
            raise ValueError('The authorization is outside the exact retained opening proof')
        offset, = matches
        return {'start': proof['start'] + positions[offset][0],
                'stop': proof['start'] + positions[offset + len(wanted) - 1][1],
                'page': 1, 'page_digest': digest(raw)}

    return prove


def capture_legacy_evidence(publication, reference, first_page, fetch, deadline):
    """Acquire the exact DOU original, official status and organizer copy without changing the reference."""
    source, role = (reference[key] for key in ('source', 'offering'))
    if digest(first_page) != source['document_digest']:
        raise ValueError('Reviewed native starting page differs from its original bytes')
    article = fetch(publication['url'], [publication['url']], deadline, max_bytes=1_000_000, accept='*/*')
    text = read_article_evidence(publication, date.fromisoformat(publication['date']), article)['text']
    link = derive(text, _native_locator(first_page, reference, deadline), reviewed_role=role)
    if not link or link['status'] != 'verified' or 'allocation' not in link:
        raise ValueError('Full reviewed opening allocation or exact authorization is unverified')
    url = _event_url(text)
    event_receipt = fetch(url, [url], deadline)
    raw, checked = _exact_receipt(event_receipt, url, 'application/json')
    event = decode(raw)
    if type(event) is not dict or event.get('eventoTipo') != 'concursos':
        raise ValueError('Organizer event type differs from the DOU opening')
    count = event.get('eventoTotalVagas')
    if type(count) is str and re.fullmatch(r'[1-9][0-9]{0,6}', count):
        count = int(count)
    if type(count) is not int or count != link['allocation']['vacancies']:
        raise ValueError('Organizer total differs from the DOU opening')
    roles = event.get('eventoCargos')
    if type(roles) is not list or not 1 <= len(roles) <= 100 or any(type(row) is not dict for row in roles):
        raise ValueError('Organizer role list is not bounded')
    matches = [row for row in roles if row.get('idArea') == f"{role['code']:02}"]
    expected = normalized(role['specialty']).replace('–', '-') if role['specialty'] else None
    if len(matches) != 1 or expected is None or normalized(matches[0].get('area', '')).replace('–', '-').partition(
            'especialidade: ')[2] != expected:
        raise ValueError('Organizer does not corroborate the exact reviewed offering')
    pdf_url = _original_url(event, reference['opening']['number'], url)
    pdf_receipt = fetch(pdf_url, [pdf_url], deadline)
    pdf, _ = _exact_receipt(pdf_receipt, pdf_url, 'application/pdf')
    _original_matches(pdf, reference, link)
    status = _stage(event, checked, publication['date'])
    receipts = [{key: value for key, value in row.items() if key != 'raw'}
                for row in (article, event_receipt, pdf_receipt)]
    evidence = {'authorization_link': link, 'registration_stage': status,
                'registration_source': url, 'receipts': receipts,
                'document_digest': digest(canonical([source['document_digest'], receipts[0]['sha256']]))}
    bodies = {row['sha256']: row['raw'] for row in (article, event_receipt, pdf_receipt)}
    return evidence, bodies

"""Read a court-linked Cebraspe event and its explicitly listed public attachments."""
from datetime import datetime
from html.parser import HTMLParser
import re
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings.range_http import SourceFailure


EVENT_HOST = 'www.cebraspe.org.br'
API = 'https://apis.cebraspe.org.br/cebraspe/eventos'
CDN = 'https://cdn.cebraspe.org.br/'
EVENT = re.compile(r'/concursos/([A-Za-z0-9_]{1,60})/?')
NOTICE = re.compile(r'edital n[.º°o]*\s*([1-9]\d{0,3})(?:/(\d{4}))?\s*[-–—]?\s*(.*)')
WINDOW = re.compile(r'de (\d{2}/\d{2}/\d{4}) ate (\d{2}/\d{2}/\d{4}) as (\d{2}:\d{2}), horario oficial de brasilia/df')
SCRIPT_MARKERS = (
    'eventoURL:"' + API + '"',
    'cdnLink:"' + CDN + '"',
    '.concat(b.eventoURL,"/").concat(this.props.match.params.identificador)',
    '.concat(this.props.tipoEvento,"/").concat(this.props.identificador,"/arquivos/").concat(e.nomeArquivo)',
)


class _EntryScript(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            for name, value in attrs:
                if name == 'src' and value and re.fullmatch(r'/concursos/static/js/main\.[a-f0-9]{8,32}\.chunk\.js', value):
                    self.paths.add(value)


def _official(fetch, url, parent, *media):
    response = fetch(url, parent=parent)
    if (response.url != url or response.status != 200
            or response.headers.get('content-type', '').partition(';')[0].lower() not in media):
        raise SourceFailure('trt10_organizer_response_unverified')
    return response


def _event_json(fetch, url, parent, *, allow_alias=False):
    route = urlsplit(url)
    slug = EVENT.fullmatch(route.path)
    if route.hostname != EVENT_HOST or slug is None or route.query:
        raise SourceFailure('trt10_organizer_event_link_unverified')
    fetch.hosts = fetch.hosts | {EVENT_HOST}
    page = fetch(url, parent=parent) if allow_alias else _official(fetch, url, parent, 'text/html')
    final = urlsplit(page.url)
    final_slug = EVENT.fullmatch(final.path)
    if (page.status != 200 or page.headers.get('content-type', '').partition(';')[0].lower() != 'text/html'
            or final.hostname != EVENT_HOST or final.query or final_slug is None
            or final_slug[1].casefold() != slug[1].casefold()):
        raise SourceFailure('trt10_organizer_event_redirect_unverified')
    scripts = _EntryScript()
    scripts.feed(page.raw.decode('utf-8'))
    scripts.close()
    if len(scripts.paths) != 1:
        raise SourceFailure('trt10_organizer_main_script_unverified')
    script_url = canonical_url(scripts.paths.pop(), page.url)
    script = _official(fetch, script_url, page.url, 'application/javascript', 'text/javascript')
    source = script.raw.decode('utf-8')
    if any(marker not in source for marker in SCRIPT_MARKERS):
        raise SourceFailure('trt10_organizer_public_protocol_unverified')
    endpoint = API + '/' + final_slug[1]
    fetch.hosts = fetch.hosts | {urlsplit(API).hostname, urlsplit(CDN).hostname}
    response = _official(fetch, endpoint, script.url, 'application/json')
    event = decode(response.raw)
    if (not isinstance(event, dict) or not isinstance(event.get('eventoURL'), str)
            or (event['eventoURL'].casefold() != slug[1].casefold() if allow_alias else event['eventoURL'] != slug[1])
            or event.get('eventoTipo') != 'concursos'
            or not isinstance(event.get('eventoNomeCompleto'), str)):
        raise SourceFailure('trt10_organizer_event_identity_unverified')
    pages = [{'url': item.url, 'sha256': digest(item.raw)} for item in (page, script, response)]
    return event, pages


def _registration(event):
    period = event.get('periodoInscricao')
    interval = WINDOW.fullmatch(normalized(period)) if isinstance(period, str) else None
    active = event.get('isInscricaoAberta')
    if interval is None or type(active) is not bool:
        raise SourceFailure('trt10_organizer_registration_unverified')
    starts = datetime.strptime(interval[1], '%d/%m/%Y').date()
    closes = datetime.strptime(interval[2] + ' ' + interval[3], '%d/%m/%Y %H:%M')
    if starts > closes.date():
        raise SourceFailure('trt10_organizer_registration_unverified')
    zone = ZoneInfo('America/Sao_Paulo')
    observed = datetime.now(zone).replace(tzinfo=None)
    status = 'unverified'
    if event.get('eventoStatus') == 'Encerrado' and not active:
        status = 'registration_closed'
    elif event.get('eventoStatus') == 'Abertura' and active and starts <= observed.date() and observed < closes:
        status = 'registration_listed_open'
    return {'status': status, 'starts_on': starts.isoformat(), 'closes_at': closes.isoformat(timespec='minutes'),
            'timezone': zone.key, 'basis': 'current_organizer_event'}


def _notices(event):
    records = event.get('arquivosEdital')
    if not isinstance(records, list) or not 1 <= len(records) <= 100 or any(not isinstance(item, dict) for item in records):
        raise SourceFailure('trt10_organizer_document_listing_unverified')
    for item in records:
        title = item.get('descricaoArquivo')
        match = NOTICE.fullmatch(normalized(title)) if isinstance(title, str) and 0 < len(title) <= 500 else None
        if match is None:
            continue
        filename, listed = item.get('nomeArquivo'), item.get('dataArquivo')
        if (not isinstance(filename, str) or not re.fullmatch(r'[^/\\?#\x00-\x1f]{1,180}[.]pdf', filename, re.I)
                or item.get('isGuid') is not False or item.get('isDataValid') is not True
                or not isinstance(listed, str) or not re.fullmatch(r'\d{2}/\d{2}/\d{4} \d{2}:\d{2}', listed)):
            raise SourceFailure('trt10_organizer_document_row_unverified')
        target = f'{CDN}concursos/{event["eventoURL"]}/arquivos/{quote(filename)}'
        yield {'number': int(match[1]), 'label': match[3], 'title': title, 'url': target,
               'organizer_file_date': datetime.strptime(listed, '%d/%m/%Y %H:%M').date().isoformat()}


def organizer_event(fetch, url, parent, institution):
    """Bind the court-named organizer page, public event feed and original notice candidates."""
    event, pages = _event_json(fetch, url, parent)
    if normalized(event['eventoNomeCompleto']) != normalized(institution):
        raise SourceFailure('trt10_organizer_event_issuer_unverified')
    registration = _registration(event)
    registration['url'] = pages[-1]['url']
    return pages, registration, list(_notices(event))

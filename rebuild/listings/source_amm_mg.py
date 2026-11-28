"""Read the AMM-MG calendar and bind printed original acts to exact issuers."""

from datetime import date
import json
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.listings.range_archive import ArchiveHTML
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.publisher_rules import AMM_MG_CALENDAR as CALENDAR, AMM_MG_HOME as ROOT
from rebuild.transport.http import MAX_RESPONSE, MIB, SourceFailure
from rebuild.transport.bodies import retain


STORAGE = 'https://www-storage.voxtecnologia.com.br/?m=sigpub.publicacao&f=182&i='
PROFILE = {'adapter': 'portal', 'protocol': 'amm-mg-gazette',
           'hosts': ['www.diariomunicipal.com.br', 'www-storage.voxtecnologia.com.br']}
ROOT_ID = {'id': 'amm-mg-gazette', 'scope': 'amm-mg', 'branch': 'shared', 'kind': 'publication_discovery_service'}
PROOF = 'amm_mg_dated_printed_issuer'
_NUMBER = r'[1-9][0-9]{0,7}[a-z]?'
_FILE = r'publicado_([1-9][0-9]*)_(20[0-9]{2}-[0-9]{2}-[0-9]{2})_[a-f0-9]{32}'
_NAME = re.compile(r'(?:prefeitura(?: municipal)?|municipio|camara(?: municipal)?) [a-z][a-z0-9 /-]*')
_HEADER = re.compile(r'minas gerais ?, ([^•]+) • diario oficial dos municipios mineiros • ano [ivxlcdm]+ \| n[º°o.]? *('
                     + _NUMBER + r')( - edicao extraordinaria)?')
_FOOTER = re.compile(r'https?://www[.]diariomunicipal[.]com[.]br/amm-mg [1-9][0-9]*')
_ARTICLE = re.compile(r'codigo identificador:\s*([a-z0-9]{8,32})')
SESSION_COOKIE = re.compile(r'PHPSESSID=[a-zA-Z0-9,-]{16,128}')
CALENDAR_TOKEN = re.compile(r'[A-Za-z0-9._-]{24,512}')


def calendar(fetch, *, extra=None, body=None, cookie=None):
    """Submit the publisher calendar within its fresh anonymous session."""
    if fetch.root != ROOT or urlsplit(ROOT).hostname not in fetch.hosts:
        raise SourceFailure('unverified_amm_mg_calendar_root')
    url, parent, method, headers = ROOT, None, 'GET', {}
    if extra is not None:
        form = (rb'calendar%5Bday%5D=(?:[1-9]|[12][0-9]|3[01])&calendar%5Bmonth%5D=(?:[1-9]|1[0-2])'
                rb'&calendar%5Byear%5D=20[0-9]{2}&calendar%5B_token%5D=([A-Za-z0-9._-]{24,512})')
        token = re.fullmatch(form, body) if type(body) is bytes else None
        if (type(extra) is not bool or ROOT not in fetch.seen
                or not token or not CALENDAR_TOKEN.fullmatch(token[1].decode('ascii'))
                or not SESSION_COOKIE.fullmatch(cookie or '')):
            raise SourceFailure('unverified_amm_mg_calendar_form')
        url, parent, method = CALENDAR + ('/extra' if extra else ''), ROOT, 'POST'
        headers = {'content-type': 'application/x-www-form-urlencoded', 'cookie': cookie,
                   'x-requested-with': 'XMLHttpRequest', 'referer': ROOT, 'accept': 'application/json'}
    elif body is not None or cookie is not None:
        raise SourceFailure('unverified_amm_mg_calendar_landing')
    response = fetch.session_request(url, parent, method, body, headers, MIB, 12)
    if response.status != 200 or response.url != url:
        raise SourceFailure(f'amm_mg_calendar_http_{response.status}')
    fetch.seen.add(url)
    return response


def _session(landing):
    page = ArchiveHTML(landing.raw.decode('utf-8'))
    forms = [node for node in page.nodes if node['tag'] == 'form' and node['attrs'].get('id') == 'formCalendario']
    if (len(forms) != 1 or forms[0]['attrs'].get('method', '').lower() != 'post'
            or forms[0]['attrs'].get('action') != '/amm-mg/materia/calendario'):
        raise ValueError('AMM-MG calendar form changed')
    keys = {'calendar[day]', 'calendar[month]', 'calendar[year]', 'calendar[_token]'}
    fields = [node['attrs'] for node in page.nodes if any(parent is forms[0] for parent in node['parents'])
              and node['attrs'].get('name') in keys and node['tag'] in ('select', 'input')]
    token = [attrs.get('value', '') for attrs in fields if attrs['name'] == 'calendar[_token]']
    cookie = landing.headers.get('set-cookie', '').partition(';')[0]
    if (len(fields) != len(keys) or {attrs['name'] for attrs in fields} != keys
            or len(token) != 1 or not CALENDAR_TOKEN.fullmatch(token[0]) or not SESSION_COOKIE.fullmatch(cookie)):
        raise ValueError('AMM-MG public calendar session missing')
    return token[0], cookie


def originals(raw, day, extra):
    """Return PDF links only from the publisher's requested date and edition type."""
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get('data_controle') != day.isoformat():
        raise ValueError('AMM-MG calendar did not confirm the requested date')
    rows = payload.get('edicao')
    if (payload.get('url_arquivos') != STORAGE or not isinstance(rows, list) or not 1 <= len(rows) <= 12):
        raise ValueError('AMM-MG calendar edition list changed')
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('AMM-MG calendar edition is malformed')
        number, file, identity = row.get('numero_edicao'), row.get('link_diario'), row.get('id')
        match = re.fullmatch(_FILE, file) if isinstance(file, str) else None
        if (row.get('data_circulacao') != day.isoformat() or row.get('url_arquivo') != STORAGE
                or not isinstance(number, str) or not re.fullmatch(_NUMBER, number) or number[-1].isalpha() != extra
                or not match or type(identity) is not int or str(identity) != match[1]
                or date.fromisoformat(match[2]) > day):
            raise ValueError('AMM-MG calendar edition identity differs')
        url = STORAGE + file + '.pdf'
        if number in result and result[number] != url:
            raise ValueError('AMM-MG calendar lists conflicting edition originals')
        result[number] = url
    return result


def issuer_labels(branch, city):
    """Return exact printed label forms for one independently inventoried authority."""
    prefixes = {'executive': ('prefeitura', 'prefeitura municipal', 'municipio'),
                'legislative': ('camara', 'camara municipal')}
    return {prefix + ' ' + article + normalized(city) + suffix
            for prefix in prefixes.get(branch, ()) for article in ('de ', 'da ', 'do ', 'das ', 'dos ', '')
            for suffix in ('', ' - mg', '-mg', '/mg', ' / mg')}


def _print_lines(pages, day, number):
    for page, text in enumerate(pages, 1):
        lines = [(line.strip(), normalized(line)) for line in text.splitlines() if line.strip()]
        headers = {match.groups() for _, label in lines if (match := _HEADER.fullmatch(label))}
        if len(headers) != 1:
            raise ValueError('AMM-MG PDF page does not identify one printed edition')
        (stamp, issue, extra), = headers
        if dates(stamp) != {day.isoformat()} or issue != number or bool(extra) != number[-1].isalpha():
            raise ValueError('AMM-MG PDF page does not match its printed date and edition')
        for printed, label in lines:
            if not _HEADER.fullmatch(label) and not _FOOTER.fullmatch(label):
                yield page, printed, label


def printed_issuers(pages, day, number):
    """Find exact publisher section headings completed by a printed act identifier."""
    if not pages:
        raise ValueError('AMM-MG original PDF has no pages')
    heading, awaiting_label, published = None, False, 0
    issuers = {}
    for page, printed, label in _print_lines(pages, day, number):
        if label == 'estado de minas gerais' and printed == printed.upper():
            heading, awaiting_label, published = None, True, 0
        elif awaiting_label:
            awaiting_label = False
            if printed == printed.upper() and _NAME.fullmatch(label):
                heading = label, page
        elif heading and label == 'publicado por:':
            published = 4
        elif published:
            # The byline can wrap. An identifier in ordinary act prose is not a publisher's byline.
            if match := _ARTICLE.fullmatch(label):
                issuer, start = heading
                issuers.setdefault(issuer, {'page': start, 'article_code': match[1].upper()})
                heading, published = None, 0
            else:
                published -= 1
    return issuers


def _edition(listing, number, url, day, fetch, deadline):
    response = fetch(url, parent=listing.url, limit=MAX_RESPONSE, timeout=35)
    if response.url != url or response.headers.get('content-type', '').partition(';')[0] != 'application/pdf':
        raise ValueError('AMM-MG original PDF differs from its calendar listing')
    pages = _pdf_text(response.raw, deadline, raw_order=True)
    return {'date': day.isoformat(), 'number': number, 'url': url, 'kind': 'official_gazette',
            'listing_url': listing.url, 'listing_sha256': retain(fetch.directory, listing.raw),
            'document_sha256': retain(fetch.directory, response.raw),
            'page_text_sha256': retain(fetch.directory, '\f'.join(pages).encode()),
            'pages': len(pages), 'issuers': printed_issuers(pages, day, number)}


def scan(root, day, fetch, deadline):
    """Acquire regular and extra AMM-MG issues and retain exact printed issuer evidence."""
    if root != ROOT:
        raise ValueError('Unexpected AMM-MG source root')
    token, cookie = _session(calendar(fetch))
    form = urlencode({'calendar[day]': day.day, 'calendar[month]': day.month,
                      'calendar[year]': day.year, 'calendar[_token]': token}).encode()
    result = {'editions': [], 'publications': [], 'gaps': [], 'original_documents': [], 'archive_coverage': []}
    for extra in (False, True):
        listing_url = CALENDAR + ('/extra' if extra else '')
        try:
            listing = calendar(fetch, extra=extra, body=form, cookie=cookie)
            rows = originals(listing.raw, day, extra)
            result['archive_coverage'].append({'url': listing.url, 'date': day.isoformat(),
                                               'sha256': retain(fetch.directory, listing.raw)})
            for number, url in rows.items():
                try:
                    document = _edition(listing, number, url, day, fetch, deadline)
                    if any(doc['number'] == number for doc in result['original_documents']):
                        raise ValueError('AMM-MG edition appeared in conflicting calendar sections')
                    result['original_documents'].append(document)
                except (OSError, ValueError) as error:
                    result['gaps'].append({'reason': str(error)[:240], 'date': day.isoformat(), 'url': url})
        except (OSError, ValueError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'date': day.isoformat(), 'url': listing_url})
    return result

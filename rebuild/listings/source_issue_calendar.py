"""Read a publisher's advertised, same-origin, date-to-edition calendar without executing JavaScript."""
from datetime import date
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_http import retain


INDEX = '/apifront/portal/edicoes/edicoes_from_data/'
ORIGINAL = '/portal/edicoes/download/'


class _Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.scripts = set(), set()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if len(values) != len(attrs):
            return
        if tag in ('input', 'a'):
            self.ids.add(values.get('id'))
        if tag == 'script' and values.get('src'):
            self.scripts.add(values['src'])


def advertised_script(html, base):
    """Return only a same-origin calendar script whose two controls are on this official page."""
    if not isinstance(html, str) or len(html) > 3 * 1024 ** 2:
        raise ValueError('issue_calendar_unbounded_html')
    if 'dataEdicaoPortal' not in html or 'downloadPdf' not in html:
        return None
    controls = _Controls()
    controls.feed(html)
    if not {'dataEdicaoPortal', 'downloadPdf'} <= controls.ids:
        return None
    scripts = set()
    for path in controls.scripts:
        if urlsplit(path).path.endswith('/home.js'):
            url = canonical_url(path, base)
            if urlsplit(url).netloc == urlsplit(base).netloc:
                scripts.add(url)
    if len(scripts) != 1:
        raise ValueError('issue_calendar_script_identity_unverified')
    return scripts.pop()


def _members(payload, day, base):
    if not isinstance(payload, dict) or payload.get('data') != day.isoformat():
        raise ValueError('issue_calendar_requested_date_unverified')
    items = payload.get('itens')
    if payload.get('erro') is True and items == [] and payload.get('msg') == 'Edição não existente!':
        return {}
    if payload.get('erro') is not False or not isinstance(items, list) or not 1 <= len(items) <= 12:
        raise ValueError('issue_calendar_incomplete_or_ambiguous')
    members = {}
    for row in items:
        if (not isinstance(row, dict) or row.get('data') != day.strftime('%d/%m/%Y')
                or any(type(row.get(key)) is not int or not 1 <= row[key] <= limit
                       for key, limit in (('id', 10**9), ('numero', 10**9), ('paginas', 4096)))
                or type(row.get('suplemento')) is not int or row['suplemento'] not in (0,1)):
            raise ValueError('issue_calendar_invalid_edition')
        url = canonical_url(ORIGINAL + str(row['id']), base)
        receipt = (row['numero'], row['paginas'], row['suplemento'])
        if url in members and members[url] != receipt:
            raise ValueError('issue_calendar_conflicting_edition_id')
        members[url] = receipt
    return members


def listed(script_url, base, day, get, directory):
    """Bind the requested day and its full set of originals to the publisher's script and JSON."""
    if type(day) is not date:
        raise ValueError('An exact calendar day is required')
    script = get(script_url, base)
    if (script.url != script_url or script.status != 200 or len(script.raw) > 512 * 1024
            or any(path.encode() not in script.raw for path in (INDEX, ORIGINAL))):
        raise ValueError('issue_calendar_protocol_unverified')
    index_url = canonical_url(INDEX + day.isoformat() + '.json', base)
    index = get(index_url, script_url)
    if index.url != index_url or index.status != 200 or len(index.raw) > 256 * 1024:
        raise ValueError('issue_calendar_index_unavailable')
    members = _members(json.loads(index.raw), day, base)
    return members, {'calendar_script_url': script_url, 'calendar_script_sha256': retain(directory, script.raw),
                     'calendar_index_url': index_url, 'calendar_index_sha256': retain(directory, index.raw)}


def verify_original(pages, member):
    """Check the edition number, supplement marker and page count independently of its download URL."""
    number, total, supplement = member
    lines = [normalized(line) for line in pages[0].splitlines()[:11]]
    heading = ' '.join(lines).split('atos do poder', 1)[0]
    # A two-column first page can begin a law citation alongside the first government section.
    # Only the printed masthead or a separate edition-number line identifies the issue.
    printed = r'\bn[º°o]\.?\s*(\d+(?:\.\d{3})*)\b'
    ids = set()
    for line in lines:
        if 'atos do poder' in line:
            break
        matched = (re.search(printed, line) if 'diario oficial' in line
                   else re.fullmatch(r'(?:edicao\s+)?' + printed, line))
        if matched:
            ids.add(int(matched[1].replace('.', '')))
    if ids != {number} or len(pages) != total or bool(re.search(r'\bsuplemento\b', heading)) != bool(supplement):
        raise ValueError('issue_calendar_original_identity_mismatch')

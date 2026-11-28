"""Reconstruct a dated CIGA publication from its official open-data ZIP and issuer listing."""
from datetime import date, datetime
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from rebuild.core.text import normalized
from rebuild.institutions.source import unique_object
from rebuild.core.encoding import canonical, digest

ORIGIN = 'https://dados.ciga.sc.gov.br'
DOM = 'https://diariomunicipal.sc.gov.br'
DOM_ROOTS = (DOM, 'https://www.diariomunicipal.sc.gov.br')
RESOURCE = re.compile(r'Publicações de (\d\d/\d\d/\d{4}) entre (\d\d:\d\d) e (\d\d:\d\d) \(([0-9]+)\)')
MAX_ZIP = 32 * 1024 * 1024
MAX_JSON = 256 * 1024 * 1024


def resources(package, first, last):
    """Return the dated resources advertised by the publisher's public CKAN package."""
    if (not isinstance(package, dict) or package.get('organization', {}).get('name') != 'ciga'
            or not any(g['name'] == 'diario-oficial-dos-municipios-ciga-diario' for g in package['groups'])
            or package.get('url', '').rstrip('/') not in DOM_ROOTS or not isinstance(first, date) or not first <= last):
        raise ValueError('Expected the official CIGA Diário package and date window')
    for r in package['resources']:
        match = RESOURCE.fullmatch(r['name'])
        if not match:
            raise ValueError('Unrecognized CIGA resource interval')
        day = datetime.strptime(match[1], '%d/%m/%Y').date()
        if first <= day <= last:
            prefix = f"{ORIGIN}/dataset/{package['id']}/resource/{r['id']}/download/"
            name = f"cigadados_publicacoes_{day:%Y_%m_%d}_{match[2].replace(':','')}_{match[3].replace(':','')}.zip"
            if r['url'] != prefix + name or r['format'] != 'ZIP' or not 0 < r['size'] <= MAX_ZIP:
                raise ValueError('CIGA resource identity or byte limit mismatch')
            yield dict(day=day.isoformat(), size=r['size'], name=r['name'], count=int(match[4]), url=r['url'], id=r['id'])


def _editions(data, day):
    allowed = {'autopublicacoes', 'edicao_ordinaria', 'edicoes_ordinarias_exclusivas'}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError('Unknown CIGA archive section')
    for kind, group in data.items():
        if kind == 'autopublicacoes':
            yield kind, None, group
            continue
        if kind == 'edicao_ordinaria' and group == []:
            continue
        issues = (group,) if kind == 'edicao_ordinaria' else group
        for issue in issues:
            # Empty exclusive slots are emitted as null. The resource total below
            # still prevents a missing edition from concealing published rows.
            if issue is None and kind == 'edicoes_ordinarias_exclusivas':
                continue
            if datetime.strptime(issue['data'], '%d/%m/%Y').date().isoformat() != day:
                raise ValueError('Wrong publication day printed inside the edition')
            u = urlsplit(issue['url'])
            if (u.scheme not in ('http', 'https') or u.netloc != 'edicao.dom.sc.gov.br' or u.query
                    or not re.fullmatch(r'/[0-9]{4}/[0-9]{2}/[0-9]+_edicao_(?:EXTRA_)?(?:[0-9]+_)+assinada\.pdf', u.path)):
                raise ValueError('Invalid CIGA signed edition URL')
            # A CKAN edition-level fragment is shared by many acts and cannot prove an individual page.
            yield kind, u._replace(scheme='https', fragment='').geturl(), issue['atos']


def archive_rows(resource, raw):
    """Verify the retained resource bytes and expand ordinary, exclusive and self-published acts."""
    if (not isinstance(raw, bytes) or len(raw) != resource['size'] or len(raw) > MAX_ZIP
            or digest(raw) != resource['sha256'] or not resource['url'].startswith(ORIGIN + '/dataset/')):
        raise ValueError('CIGA archive digest or size mismatch')
    filename = PurePosixPath(urlsplit(resource['url']).path).stem
    expected = filename.replace('cigadados_publicacoes_', 'publicacoes_de_', 1) + '.json'
    try:
        with ZipFile(BytesIO(raw)) as z:
            entries = z.infolist()
            if (len(entries) != 1 or entries[0].filename != expected
                    or not 0 < entries[0].file_size <= MAX_JSON or entries[0].flag_bits & 1):
                raise ValueError('Unexpected member in CIGA open-data resource')
            with z.open(entries[0]) as f:
                data = json.load(f, object_pairs_hook=unique_object)
    except BadZipFile as error:
        raise ValueError('Invalid CIGA ZIP') from error
    groups = list(_editions(data, resource['day']))
    if (any(not isinstance(items, list) for _, _, items in groups)
            or sum(len(items) for _, _, items in groups) != resource['count']):
        raise ValueError('CIGA archive count disagrees with its official resource')
    for kind, issue, items in groups:
        for row in items:
            yield kind, issue, row


class _BodyText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.body = self.complete = False
        self.hidden = 0
        self.lines = []

    def handle_starttag(self, tag, attrs):
        if tag == 'body':
            self.body = True
        if not self.body:
            return
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag in ('p', 'div', 'tr', 'li', 'br', 'h1', 'h2', 'h3', 'table', 'section'):
            self.lines.append('\n')
        if tag in ('th', 'td'):
            self.lines.append('\t')

    def handle_endtag(self, tag):
        if tag == 'body' and self.body:
            self.body = False
            self.complete = True
        if self.body and tag in ('script', 'style') and self.hidden:
            self.hidden -= 1
        if self.body and tag in ('p', 'tr', 'div', 'li'):
            self.lines.append('\n')

    def handle_data(self, data):
        if self.body and not self.hidden:
            self.lines.append(data)


def original_text(xhtml):
    """Extract the line-preserving act text from one publisher XHTML document."""
    if not isinstance(xhtml, str) or not 0 < len(xhtml) <= MAX_JSON:
        raise ValueError('Expected bounded publisher XHTML')
    parser = _BodyText()
    parser.feed(xhtml)
    parser.close()
    if not parser.complete:
        raise ValueError('CIGA structured text has no complete document body')
    return '\n'.join(' '.join(line.split()) for line in ''.join(parser.lines).splitlines() if line.strip())


def row_proof(listing, resource, kind, issue, row):
    """Bind a publisher row to a separately verified dated listing before exposing its text."""
    act = str(row['codigo'])
    day = resource['day']
    if (not re.fullmatch(r'[1-9][0-9]{0,12}', act) or listing['id'] != act or day != listing['date']
            or listing['url'] != f'{DOM}/atos/{act}' or row['link'] not in {f'{root}/?q=id:{act}' for root in DOM_ROOTS}
            or normalized(unescape(row['entidade'])) != normalized(unescape(listing['issuer']))
            or normalized(unescape(row['titulo'])) != normalized(unescape(listing['title']))
            or not re.fullmatch('[0-9a-f]{64}', listing['listing_sha256'])):
        raise ValueError('CIGA open-data act disagrees with its verified issuer/date/title listing')
    original = None
    if kind == 'autopublicacoes':
        time = datetime.fromisoformat(row['data'])
        interval = RESOURCE.fullmatch(resource['name'])
        original = row['url']
        u = urlsplit(original)
        if (time.date().isoformat() != day or not interval or not interval[2] <= time.strftime('%H:%M') <= interval[3]
                or f'{u.scheme}://{u.netloc}' not in DOM_ROOTS or u.query or u.fragment
                or not re.fullmatch(r'/arquivosbd/atos/[0-9]{4}/[0-9]{2}/[^/]+\.(?i:pdf|zip)', u.path)):
            raise ValueError('CIGA self-publication original or interval mismatch')
    text = original_text(row['texto'])
    return dict(act_id=act, date=day, issuer=listing['issuer'], title=listing['title'], group=kind,
                resource_url=resource['url'], resource_sha256=resource['sha256'], source_row_sha256=digest(canonical(row)),
                listing_sha256=listing['listing_sha256'], text=text, text_sha256=digest(text.encode()),
                original_xhtml_sha256=digest(row['texto'].encode('utf-8')), original_url=original, edition_url=issue)


def verify_act(listing, resource, archive_raw):
    """Recompute one act from the exact archived ZIP and reject conflicting duplicate records."""
    matches = [row_proof(listing, resource, kind, issue, row)
               for kind, issue, row in archive_rows(resource, archive_raw) if str(row['codigo']) == listing['id']]
    if not matches or len({(m['original_url'], m['group'], m['source_row_sha256']) for m in matches}) != 1:
        raise ValueError('CIGA archive lacks one unambiguous original act')
    return matches[0]

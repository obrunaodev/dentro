"""Replay TJMG administrative HTML consultation evidence independently of acquisition."""
from datetime import date
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin


PORTAL = 'https://www.tjmg.jus.br/portal-tjmg/'
JOURNAL = PORTAL + 'diarios-de-justica-eletronicos-djen/'
INDEX = 'https://www8.tjmg.jus.br/juridico/diario/index.jsp'
DAY = 'https://dje.tjmg.jus.br/diarioJudiciarioData.do'
ADMIN = '2inst|adm'


class _PublisherPage(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.links, self.forms, self.fields, self.paragraphs, self.inputs = [], [], [], [], []
        self.form = self.field = self.text = None
        self.bodies = self.div_depth = 0
        self.feed(raw.decode('iso-8859-1'))
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'input':
            self.inputs.append(attrs.get('name'))
        if tag == 'form' and attrs.get('name') == 'pesquisa':
            self.forms.append(attrs)
            self.form = attrs
        if tag == 'select' and self.form is not None:
            self.field = (attrs.get('name'), [])
            self.fields.append(self.field)
        if tag == 'option' and self.field is not None:
            self.text = []
            self.field[1].append((attrs.get('value'), 'selected' in attrs, self.text))
        if tag == 'div' and (self.div_depth or (attrs.get('class'), attrs.get('align')) == ('corpo', 'justify')):
            self.bodies += self.div_depth == 0
            self.div_depth += 1
        if tag == 'p' and self.div_depth == 1:
            self.text = []
            self.paragraphs.append(self.text)

    def handle_endtag(self, tag):
        if tag == 'form':
            self.form = None
        if tag == 'select':
            self.field = None
        if tag in ('p', 'option'):
            self.text = None
        if tag == 'div' and self.div_depth:
            self.div_depth -= 1

    def handle_data(self, data):
        if self.text is not None:
            self.text.append(data)


def _text(parts):
    return ' '.join(''.join(parts).split())


def _options(raw):
    page = _PublisherPage(raw)
    if (not raw.rstrip().lower().endswith(b'</html>') or len(page.forms) != 1
            or page.forms[0].get('method', '').lower() != 'get'
            or urljoin(INDEX, page.forms[0].get('action', '')) != INDEX
            or {name for name, _ in page.fields} != {'dia', 'completa'} or len(page.fields) != 2):
        raise ValueError('TJMG consultation form differs from its public archive')
    return page, dict(page.fields)


def _contains_date(options, day, *, selected=False):
    stamp, value = day.strftime('%d/%m/%Y'), day.strftime('%d%m')
    return sum(code == value and _text(label).partition(' - ')[0] == stamp
               and (not selected or picked) for code, picked, label in options['dia']) == 1


def _verify_page(row, receipts, bodies, available):
    day, source = date.fromisoformat(row['date']), row['url']
    endpoint, _, query = source.partition('?')
    if (endpoint != INDEX or row['date'] != day.isoformat()
            or parse_qs(query, strict_parsing=True, keep_blank_values=True) != {'dia': [day.strftime('%d%m')], 'completa': [ADMIN]}
            or receipts.get(source) != (INDEX, row['sha256']) or not _contains_date(available, day)):
        raise ValueError('TJMG consultation page is unrelated to its listed administrative edition')
    page, options = _options(bodies.read(row['sha256']))
    header = [_text(paragraph) for paragraph in page.paragraphs[:4]]
    if (not _contains_date(options, day, selected=True)
            or sum(picked for _, picked, _ in options['dia']) != 1
            or [code for code, picked, _ in options['completa'] if picked] != [ADMIN]
            or page.bodies != 1 or len(header) != 4 or header[0].casefold() != 'presidência'
            or header[2] != day.strftime('%d/%m/%Y') or not header[3]):
        raise ValueError('TJMG consultation HTML does not contain the selected administrative edition')


def _verify_authority(receipts, bodies, result):
    if (JOURNAL not in receipts or receipts[JOURNAL][0] != PORTAL or INDEX not in receipts
            or receipts[INDEX][0] != JOURNAL):
        raise ValueError('TJMG consultation archive is unrooted')
    journal = _PublisherPage(bodies.read(receipts[JOURNAL][1]))
    targets = {urljoin(JOURNAL, link).replace('http://', 'https://', 1) for link in journal.links}
    if INDEX not in targets or DAY not in targets or DAY not in receipts or receipts[DAY][0] != JOURNAL:
        raise ValueError('TJMG publisher does not link the retained consultation and signed edition routes')
    signed = _PublisherPage(bodies.read(receipts[DAY][1]))
    reason = 'tjmg_signed_pdf_captcha' if 'captcha_text' in signed.inputs else 'tjmg_signed_pdf_access_unqualified'
    if {'reason': reason, 'url': DAY, 'kind': 'edition_body'} not in result['gaps']:
        raise ValueError('TJMG consultation evidence omits the signed PDF gap')


def verify_tjmg_consultation(coverage, result, receipts, bodies):
    """Verify the first-party HTML copy, exact date, retained bytes and signed edition gap."""
    if (result['root']['id'] != 'mg-judiciary' or coverage['caderno'] != 'administrativo' or coverage['url'] != INDEX
            or coverage['listing_urls'] != [INDEX] or coverage['window'] != result['window']
            or coverage['date_basis'] != 'edition_date' or not isinstance(coverage['pages'], list)):
        raise ValueError('TJMG consultation claim exceeds the publisher archive scope')
    _verify_authority(receipts, bodies, result)
    _, options = _options(bodies.read(receipts[INDEX][1]))
    if [_text(label) for code, _, label in options['completa'] if code == ADMIN] != ['Administrativo']:
        raise ValueError('TJMG consultation form has no verified administrative selection')
    expected = {stamp for calendar in result['archive_coverage'] if calendar.get('kind') == 'official_gazette_edition_calendar'
                and calendar['caderno'] == 'administrativo' for stamp in calendar['edition_dates']}
    days = [row['date'] for row in coverage['pages']]
    missing = [gap['date'] for gap in result['gaps'] if gap.get('kind') == 'html_consultation'
               and gap.get('caderno') == 'administrativo']
    if (not expected or days != sorted(set(days)) or days != coverage['edition_dates']
            or len(missing) != len(set(missing)) or set(days) & set(missing) or set(days + missing) != expected
            or coverage['status'] != ('partial' if missing else 'available')):
        raise ValueError('TJMG consultation dates differ from their administrative calendars and observed gaps')
    for row in coverage['pages']:
        _verify_page(row, receipts, bodies, options)

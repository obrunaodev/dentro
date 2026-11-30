"""One-off checks A-E of docs/specs/dentro-rebuild/dou-inlabs-reader.md, run on iaia in the worker image.

Reads: INLABS with the account in /run/secrets/inlabs, one DOU page-viewer request, the DOU listing and the
captured editais exported to /work by inlabs_checks.sh, and the captured article bodies in /artifacts.
Writes only under /work (downloads and the report). Never prints the credentials.
"""
from collections import Counter
from datetime import date
from functools import partial
from html.parser import HTMLParser
import http.cookiejar
import io
import json
from pathlib import Path
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from pypdf import PdfReader
from rebuild.core.text import normalized
from rebuild.events.transport import fetch
from rebuild.listings.daily_dou_article import read_article
from rebuild.listings.daily_dou_page_scope import ANCHOR, tokens, windows
from rebuild.listings.range_content import _text_from_pdf
from rebuild.listings.range_dou_pages import _verify_page, capture_page

WORK = Path('/work')
BASE = 'https://inlabs.in.gov.br/'
ORIGIN = {'origem': '736372697074'}  # what the official INLABS scripts send ("script" in hex)
DAY, EDITION, VIEWER_PAGE = date(2026, 11, 25), 221, 21
report = {}


class Inlabs:
    def __init__(self):
        email, password = Path('/run/secrets/inlabs').read_text().splitlines()[:2]
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        form = urllib.parse.urlencode({'email': email, 'password': password}).encode()
        self.opener.open(urllib.request.Request(BASE + 'logar.php', form, {
            **ORIGIN, 'Content-Type': 'application/x-www-form-urlencoded'}), timeout=60).read()
        if not any(cookie.name == 'inlabs_session_cookie' for cookie in self.jar):
            raise SystemExit('INLABS login failed (no session cookie)')

    def get(self, query, timeout=300):
        return self.opener.open(urllib.request.Request(BASE + 'index.php?' + query, headers=ORIGIN),
                                timeout=timeout).read()

    def file(self, day, name):
        path = WORK / day.isoformat() / name
        if not path.exists():
            raw = self.get(f'p={day.isoformat()}&dl={name}')
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(raw)
            time.sleep(1)
        return path.read_bytes()


class Text(HTMLParser):
    """Plain text of the HTML inside an XML Texto element, one space per tag."""
    def __init__(self, markup):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.feed(markup)
        self.close()

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        self.parts.append(' ')

    def text(self):
        return ' '.join(''.join(self.parts).split())


def acts(raw):
    result = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for name in archive.namelist():
            if name.endswith('.xml'):
                article = ET.fromstring(archive.read(name)).find('.//article')
                if article is not None:
                    body = article.find('body')
                    field = lambda tag: (body.findtext(tag) or '') if body is not None else ''
                    result.append({**article.attrib, 'file': name, 'Identifica': field('Identifica'),
                                   'Texto': Text(field('Texto')).text()})
    return result


def check_e(inlabs):
    days = sorted(set(re.findall(rb'[?&]p=(\d{4}-\d{2}-\d{2})', inlabs.get('p='))), reverse=True)
    report['E'] = {'newest_days': [d.decode() for d in days[:6]]}
    print('E. newest INLABS days:', report['E']['newest_days'])


def check_a():
    try:
        receipt, text = capture_page(DAY, EDITION, VIEWER_PAGE, time.monotonic() + 60, partial(fetch, accept='*/*'))
        report['A'] = {'reachable': True, 'bytes': len(receipt['raw']), 'page_verified': True}
    except Exception as error:  # noqa: BLE001 - the outcome is the finding
        report['A'] = {'reachable': False, 'error': f'{type(error).__name__}: {error}'[:300]}
    print('A. page viewer:', report['A'])


def check_b(inlabs):
    listing = json.loads((WORK / f'listing-{DAY}.json').read_text() or '{}')
    rows = listing.get('publications', [])
    xml, missing = [], []
    for section in ('DO1', 'DO2', 'DO3', 'DO1E', 'DO2E', 'DO3E'):
        raw = inlabs.file(DAY, f'{DAY}-{section}.zip')
        try:
            xml += acts(raw)
        except zipfile.BadZipFile:
            # INLABS answers a section it does not have with a page, not a ZIP (2026-11-25 has no DO1E).
            missing.append(f'{section} ({len(raw)} bytes, starts {raw[:12]!r})')
    report['B_missing_sections'] = missing
    print('   sections INLABS does not have for this day:', missing)
    report['B_extra_keys'] = sorted({(a.get('pubName'), a.get('editionNumber')) for a in xml})
    print('   XML section/edition values:', report['B_extra_keys'])
    by_page = {}
    for act in xml:
        # Listing sections look like DO1 or DO1_EXTRA_A; compare the family (DO1) and the edition, which differs
        # for extras (221-A), rather than guessing how INLABS names the extra section.
        by_page.setdefault((act.get('pubName', '')[:3], act.get('editionNumber'), act.get('numberPage')), []).append(act)
    outcome, examples = Counter(), {}
    for row in rows:
        key = ((row.get('section') or '')[:3], row.get('locator', {}).get('edition_number'),
               row.get('locator', {}).get('page'))
        same_page = by_page.get(key, [])
        title = normalized(row.get('title', ''))
        exact = [a for a in same_page if normalized(a['Identifica']) == title]
        typed = [a for a in same_page if a.get('artType') == row.get('publication_type')
                 and normalized(a.get('artCategory', '')) == normalized(row.get('issuer', ''))]
        lead = tokens(row.get('excerpt', ''))[:20]
        texted = [a for a in (exact or same_page) if lead and tokens(a['Texto'])[:len(lead)] == lead]
        kind = ('linked_by_heading' if len(exact) == 1 else 'linked_by_type_and_issuer' if len(typed) == 1
                else 'linked_by_excerpt' if len(texted) == 1 else 'no_act_on_page' if not same_page else 'ambiguous')
        outcome[kind] += 1
        if kind in ('no_act_on_page', 'ambiguous') and len(examples.setdefault(kind, [])) < 4:
            examples[kind].append({'listing_title': row.get('title', '')[:90], 'key': key,
                                   'acts_on_page': [a['Identifica'][:60] for a in same_page[:4]]})
    report['B'] = {'listing_rows': len(rows), 'xml_acts': len(xml), 'outcome': dict(outcome), 'examples': examples}
    print('B. links for', DAY, ':', report['B']['listing_rows'], 'listing rows,', len(xml), 'XML acts,', dict(outcome))
    for kind, items in examples.items():
        for item in items:
            print('   ', kind, item)


def check_c(inlabs):
    results = []
    for line in (WORK / 'captured.jsonl').read_text().splitlines():
        manifest = json.loads(line)['manifest']['capture']
        listing, receipt = manifest['listing'], manifest['article']
        day = date.fromisoformat(listing['date'])
        if day < date(2026, 7, 29):
            results.append({'publication': listing['publication_id'], 'outcome': 'outside INLABS window'})
            continue
        raw = (Path('/artifacts') / receipt['sha256']).read_bytes()
        article = tokens(read_article(listing, day, {**receipt, 'raw': raw}))
        page = listing['locator']['page']
        day_acts = acts(inlabs.file(day, f'{day}-DO3.zip'))
        candidates = [a for a in day_acts
                      if a.get('numberPage') == page and normalized(a['Identifica']) == normalized(listing['title'])]
        if len(candidates) != 1:
            results.append({'publication': listing['publication_id'], 'outcome': f'{len(candidates)} XML matches'})
            continue
        first = candidates[0]
        parts = [a for a in day_acts if a.get('idMateria') == first.get('idMateria')] or [first]
        parts.sort(key=lambda a: (int(a.get('numberPage') or 0), a['file']))
        xml = tokens(' '.join(a['Texto'] for a in parts))
        xml_windows = {w for _, w in windows(xml, ANCHOR)}
        article_windows = [w for _, w in windows(article, ANCHOR)]
        shared = sum(w in xml_windows for w in article_windows)
        results.append({'publication': listing['publication_id'], 'outcome': 'compared', 'xml_parts': len(parts),
                        'part_pages': [a.get('numberPage') for a in parts], 'identical': article == xml,
                        'article_words': len(article), 'xml_words': len(xml),
                        'article_anchors_in_xml': f'{shared}/{len(article_windows)}'})
        if article != xml:
            # How INLABS splits a long act is not documented: show the acts on its page and the next three.
            near = [a for a in day_acts if a.get('numberPage', '').isdigit()
                    and int(page) <= int(a['numberPage']) <= int(page) + 3]
            results[-1]['neighbours'] = [{k: a.get(k) for k in ('numberPage', 'idMateria', 'id', 'idOficio', 'name',
                                                                'artType', 'artClass')}
                                         | {'Identifica': a['Identifica'][:40], 'words': len(tokens(a['Texto'])),
                                            'starts': ' '.join(a['Texto'].split()[:6])}
                                         for a in sorted(near, key=lambda a: (int(a['numberPage']), a['file']))][:12]
    report['C'] = results
    print('C. article text vs XML Texto:')
    for item in results:
        print('   ', item)


def check_d(inlabs):
    name = f'{DAY:%Y_%m_%d}_ASSINADO_do3.pdf'
    inlabs.file(DAY, name)
    path = WORK / DAY.isoformat() / name
    count = len(PdfReader(str(path)).pages)
    outcome, examples = Counter(), []
    for index in range(1, count + 1):
        text = _text_from_pdf(path, time.monotonic() + 30, page=index)[0]
        try:
            _verify_page(text, DAY, EDITION, index)
            outcome['verified_as_same_page'] += 1
        except ValueError:
            code = re.search(r'c[oó]digo\s+0530\d{8}(\d{5})', text)
            outcome['other_page' if code else 'no_code'] += 1
            if len(examples) < 5:
                examples.append({'pdf_page': index, 'printed_page_in_code': int(code[1]) if code else None,
                                 'masthead': ' '.join(text.split())[:120]})
    report['D'] = {'pdf': name, 'pages': count, 'outcome': dict(outcome), 'examples': examples}
    print('D. signed PDF', name, ':', count, 'pages,', dict(outcome))
    for item in examples:
        print('   ', item)


def main():
    inlabs = Inlabs()
    print('INLABS login: ok')
    chosen = sys.argv[1:] or ['E', 'A', 'B', 'C', 'D']
    checks = {'E': lambda: check_e(inlabs), 'A': check_a, 'B': lambda: check_b(inlabs),
              'C': lambda: check_c(inlabs), 'D': lambda: check_d(inlabs)}
    for check in (checks[name] for name in chosen):
        try:
            check()
        except Exception as error:  # noqa: BLE001 - one failing check must not hide the others
            print('check failed:', type(error).__name__, str(error)[:300])
        sys.stdout.flush()
    out = WORK / f'inlabs-checks-{time.strftime("%Y%m%dT%H%M%S")}.json'
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    print('report:', out.name)


if __name__ == '__main__':
    main()

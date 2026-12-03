"""Acquire bounded Section 3 PDF pages for listed DOU publications."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import time
from urllib.parse import urlencode

from rebuild.core.text import normalized
from rebuild.events.transport import fetch
from rebuild.core.encoding import canonical, digest
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_dou import SECTION_BYTES, _Page, _reader, _read_section
from rebuild.listings.range_handoff import _body
from rebuild.transport.http import MIB, Response
from rebuild.transport.bodies import retain
from rebuild.listings.range_store import previous
from rebuild.institutions.sync import connect
from rebuild.publishers.publisher import portuguese_date


VIEWER = 'https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer'
JOURNAL = 530
MAX_PAGES = 8
MAX_PDF = 3 * MIB
PUBLICATION_ID = re.compile(r'[0-9]{1,20}')
POSITIVE_NUMBER = re.compile(r'[1-9][0-9]{0,3}')


def _listing_rows(payload, day, url, bodies):
    matches = {receipt['sha256'] for receipt in payload['requests']
               if receipt['url'] == url and receipt['method'] == 'GET'
               and receipt['status'] == 200 and receipt.get('sha256')}
    if len(matches) != 1:
        raise ValueError('DOU listing does not have one successful body digest')
    checksum = matches.pop()
    raw = _body(bodies, checksum, SECTION_BYTES)
    reader = _reader(_Page(raw), url, ())
    if reader is None:
        raise ValueError('Retained DOU section no longer establishes its reader')

    def retained(request, **_options):
        if request != url:
            raise ValueError('DOU replay requested a different listing')
        return Response(url, raw, 200, {'content-type': 'text/html'})

    _, _, publications = _read_section(reader, day, 'DO3', url, None, retained)
    return checksum, {value['publication_id']: value for value in publications}


def _locator(row):
    citation = row['locator']
    edition, page = citation['edition_number'], citation.get('page', '')
    if (row['section'] != 'DO3' or not POSITIVE_NUMBER.fullmatch(edition)
            or not POSITIVE_NUMBER.fullmatch(page)):
        raise ValueError('A regular DOU Section 3 edition and printed page are required')
    return int(edition), int(page)


def _plan(payload, day, ids, bodies):
    listed, listings, groups, gaps = {}, {}, {}, []
    for row in payload['publications']:
        if row.get('publication_id') in ids:
            listed.setdefault(row['publication_id'], []).append(row)
    for identity in ids:
        try:
            rows = listed.get(identity, ())
            if len(rows) != 1:
                raise ValueError('Publication has no unique current DOU listing row')
            row = rows[0]
            if len(row['title']) > 500:
                raise ValueError('DOU publication title exceeds the comparison boundary')
            edition_page, url = _locator(row), row['listing_url']
            if url not in listings:
                listings[url] = _listing_rows(payload, day, url, bodies)
            checksum, reparsed = listings[url]
            if reparsed.get(identity) != row:
                raise ValueError('DOU publication differs from the retained listing')
        except (ValueError, OSError) as error:
            gaps.append({'publication_id': identity, 'reason': str(error)[:240]})
            continue
        groups.setdefault(edition_page, []).append((row, checksum))
    return groups, gaps


def _verify_page(text, day, edition, page):
    stamp = normalized(portuguese_date(day))
    masthead = normalized('\n'.join([line for line in text.splitlines() if line.strip()][:4]))
    issue = re.search(rf'\bn[º°o]\s*{edition}\s*,[^,]{{1,35}},\s*0?{stamp}\b', masthead)
    # The section's first page is its cover, which prints the section as a figure and the issue after the year
    # and the city (Ano CLXIV Nº 220 Brasília - DF, terça-feira, 24 de novembro de 2026); the authenticity code
    # below still names the section's journal, the date and the page.
    cover = page == 1 and re.search(rf'\bimprensa nacional\b.*\bano [ivxlcdm]+ n[º°o]\s*{edition}\s+brasilia\s*-\s*df'
                                    rf'\s*,[^,]{{1,35}},\s*0?{stamp}\b', masthead)
    code = f'{JOURNAL:04}{day:%Y%m%d}{page:05}'
    if (not cover and (not re.search(r'\bsecao\s+3\b', masthead) or not issue)
            or not re.search(rf'\bautenticidade\.html,\s+pelo\s+c[oó]digo\s+{code}\b', text, re.I)):
        raise ValueError('DOU PDF does not confirm the exact issue, date, section and page')


def capture_page(day, edition, page, deadline, fetcher):
    """Verify an exact official PDF response and its physical printed locator."""
    url = VIEWER + '?' + urlencode({'captchafield': 'firstAccess', 'data': day.strftime('%d/%m/%Y'),
                                   'jornal': JOURNAL, 'pagina': page})
    receipt = fetcher(url, [url], deadline, max_bytes=MAX_PDF)
    raw = receipt['raw']
    if (receipt['requested_url'] != url or receipt['url'] != url
            or receipt['hops'] != [{'url': url, 'status': 200}]
            or receipt['content_type'] != 'application/pdf' or not 0 < len(raw) <= MAX_PDF
            or digest(raw) != receipt['sha256']):
        raise ValueError('An exact direct DOU PDF response is required')
    pages = _pdf_text(raw, deadline)
    if len(pages) != 1:
        raise ValueError('DOU viewer did not return exactly one PDF page')
    text = pages[0]
    _verify_page(text, day, edition, page)
    return receipt, text


def _acquire(day, edition, page, output, deadline, fetcher):
    receipt, text = capture_page(day, edition, page, deadline, fetcher)
    attachment = {'edition_number': edition, 'printed_page': page, 'section': 'DO3',
                  'receipt': {key: value for key, value in receipt.items() if key != 'raw'},
                  'body_sha256': retain(output, receipt['raw']), 'text_sha256': retain(output, text.encode())}
    return attachment, normalized(text)


def acquire(connection, run_id, root, day, bodies, output, ids, *, seconds=60, fetcher=fetch):
    """Reparse listed IDs from the current PostgreSQL receipt and archive exact PDF pages."""
    if (not isinstance(run_id, str) or not re.fullmatch(r'[0-9a-f]{64}', run_id)
            or not isinstance(root, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', root)
            or type(day) is not date or not isinstance(bodies, Path) or not isinstance(output, Path)
            or not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= MAX_PAGES
            or any(not isinstance(value, str) or not PUBLICATION_ID.fullmatch(value) for value in ids)
            or len(set(ids)) != len(ids) or type(seconds) is not int or not 1 <= seconds <= 90
            or not callable(fetcher)):
        raise ValueError('A bounded DOU checkpoint, unique listed publication IDs and output are required')
    current = previous(connection, run_id, root, day)
    if current is None or current[3]['adapter'] != 'dou':
        raise ValueError('Current official DOU checkpoint is required')
    attempt, input_digest, receipt_digest, payload = current
    groups, gaps = _plan(payload, day, ids, bodies.resolve())
    output.mkdir(mode=0o700)
    body_path = output / 'bodies'
    body_path.mkdir(mode=0o700)
    deadline = time.monotonic() + seconds
    attachments = []
    for (edition, page), rows in groups.items():
        try:
            attachment, text = _acquire(day, edition, page, body_path, deadline, fetcher)
        except (ValueError, OSError) as error:
            gaps.extend({'publication_id': row['publication_id'], 'edition_number': edition,
                         'printed_page': page, 'reason': str(error)[:240]}
                        for row, _ in rows)
            continue
        attachment['observations'] = [_observation(row, checksum, text) for row, checksum in rows]
        attachments.append(attachment)
    if previous(connection, run_id, root, day)[:3] != current[:3]:
        raise ValueError('DOU checkpoint changed during PDF acquisition')
    result = {'run_id': run_id, 'root': root, 'day': day.isoformat(), 'attempt': attempt,
              'input_digest': input_digest, 'receipt_digest': receipt_digest,
              'attachments': attachments, 'gaps': gaps, 'fact_approval': False}
    (output / 'pages.json').write_bytes(canonical(result) + b'\n')
    return result


def _observation(row, checksum, text):
    title = normalized(row['title'])
    matches = len(re.findall(rf'(?<!\w){re.escape(title)}(?!\w)', text))
    return {'publication_id': row['publication_id'], 'publication_url': row['url'],
            'listing_url': row['listing_url'], 'listing_sha256': checksum,
            'title_match': 'unique' if matches == 1 else 'ambiguous' if matches else 'missing'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--root', default='federal-publication-discovery')
    parser.add_argument('--day', required=True, type=date.fromisoformat)
    parser.add_argument('--bodies', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--publication', action='append', required=True)
    parser.add_argument('--seconds', type=int, default=60)
    args = parser.parse_args()
    with connect() as connection:
        result = acquire(connection, args.run_id, args.root, args.day, args.bodies, args.output,
                         args.publication, seconds=args.seconds)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()

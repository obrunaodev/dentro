"""Enumerate a court repository by publication date, including its undated bucket."""
import csv
from datetime import date, datetime, timedelta
import io
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.encoding import digest
from rebuild.listings.authorization_leads import authorization_kind
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_court_dspace import _item_fields, _link, _nodes_for, _one, _text
from rebuild.transport.http import SourceFailure
from rebuild.transport.bodies import retain
from rebuild.native.adapter import _page_count, _run


RECRUITMENT = re.compile(r'\b(?:concurs\w*|certame\w*|edita[li]\w*|selecao|seletiv\w*|candidat\w*|'
                         r'comissao organizadora|cadastro de reserva|provimento|nomea\w*|contrat\w*|admiss\w*|homolog\w*)\b')


def _position(reader, seen, expected_total):
    summaries = {_text(n) for n in _nodes_for(reader, 'p.pagination-info')}
    parts = re.fullmatch(r'Exibindo itens (\d+)-(\d+) de (\d+)', summaries.pop()) if len(summaries) == 1 else None
    if not parts:
        raise SourceFailure('court_date_page_total_unverified')
    first, last, total = map(int, parts.groups())
    if first != seen + 1 or not first <= last <= total or (expected_total is not None and total != expected_total):
        raise SourceFailure('court_date_page_changed')
    return last, total


def _next(reader, response, base, remaining):
    urls = {_link(n, response.url) for n in _nodes_for(reader, 'a.next-page-link')}
    target = next(iter(urls)) if len(urls) == 1 else None
    if (not remaining and urls) or (remaining and (not target or target.partition('?')[0] != base)):
        raise SourceFailure('court_date_pagination_unverified')
    return target


def _official_dates(label):
    stamps = set()
    for token in label.split(';'):
        for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
            try:
                stamps.add(datetime.strptime(token.strip(), fmt).date())
                break
            except ValueError:
                continue
        else:
            return set()
    return stamps


def _buckets(collection, fetch, window, receipt):
    reader = read_archive_html(collection)
    urls = {_link(n, collection.url) for n in reader.links if normalized(_text(n)) == 'data de publicacao'}
    if len(urls) != 1:
        raise SourceFailure('court_date_index_missing')
    index = urls.pop()
    route = index.partition('?')[0]
    if route != collection.url.rstrip('/') + '/browse' or parse_qs(urlsplit(index).query) != {'type': ['dataPublicacao']}:
        raise SourceFailure('court_date_index_scope_unverified')
    controls = fetch(index, parent=collection.url)
    reader = read_archive_html(controls)
    fields = _one(reader, 'form#aspect_artifactbrowser_ConfigurableBrowse_div_browse-controls')
    if fields['attrs'].get('action') != 'browse' or controls.url != index:
        raise SourceFailure('court_date_index_controls_unverified')
    sizes = {n['attrs'].get('value') for n in _nodes_for(reader, 'option', _one(reader, 'select[name=rpp]', fields))}
    if '100' not in sizes:
        raise SourceFailure('court_date_index_page_size_unverified')
    url = route + '?' + urlencode({'type': 'dataPublicacao', 'order': 'ASC', 'rpp': '100'})
    total, parent, seen, selected = None, controls.url, set(), []
    for _ in range(60):
        page = fetch(url, parent=parent)
        if page.url != url:
            raise SourceFailure('court_date_index_redirect')
        reader = read_archive_html(page)
        last, total = _position(reader, len(seen), total)
        table = _one(reader, 'table.ds-table')
        if table['attrs'].get('id') != 'aspect_artifactbrowser_ConfigurableBrowse_table_browse-by-dataPublicacao-results':
            raise SourceFailure('court_date_index_wrong_table')
        if [_text(n) for n in _nodes_for(reader, 'th', table)] != ['Data de publicação']:
            raise SourceFailure('court_date_column_unverified')
        for anchor in _nodes_for(reader, 'a', table):
            label, link = _text(anchor), _link(anchor, page.url)
            if (link.partition('?')[0] != route or parse_qs(urlsplit(link).query) != {'value': [label], 'type': ['dataPublicacao']}
                    or label in seen):
                raise SourceFailure('court_date_bucket_unverified')
            seen.add(label)
            stamps = _official_dates(label)
            if not stamps or any(window[0] <= d <= window[1] for d in stamps):
                selected.append((page.url, link, label, next(iter(stamps)) if len(stamps) == 1 else None))
        if len(seen) != last:
            raise SourceFailure('court_date_bucket_count_mismatch')
        receipt['listing_urls'].append(page.url)
        parent, url = page.url, _next(reader, page, route, last < total)
        if not url:
            receipt['date_values'] = total
            return selected
    raise SourceFailure('court_date_dictionary_budget')


def _items(fetch, bucket, collection, receipt):
    parent, url, label, stamp = bucket
    total, seen = None, set()
    for _ in range(8):
        response = fetch(url, parent=parent)
        reader = read_archive_html(response)
        if response.url != url or not any(_text(n).endswith('pela Data de publicação "' + label + '"') for n in _nodes_for(reader, 'h1')):
            raise SourceFailure('court_date_bucket_scope_unverified')
        last, total = _position(reader, len(seen), total)
        listing = _one(reader, 'ul.ds-artifact-list')
        for node in _nodes_for(reader, 'li.ds-artifact-item', listing):
            a = _one(reader, 'a[href]', _one(reader, 'div.artifact-title', node))
            link = _link(a, response.url, host=urlsplit(collection.url).hostname,
                         path=re.escape(str(PurePosixPath(urlsplit(collection.url).path).parent)) + r'/\d+')
            if link in seen or urlsplit(link).query:
                raise SourceFailure('court_date_item_repeated')
            seen.add(link)
            yield response, _text(a).removeprefix('Título: '), link, stamp, label
        if last != len(seen):
            raise SourceFailure('court_date_item_count_mismatch')
        receipt['listing_urls'].append(response.url)
        parent, url = response.url, _next(reader, response, url.partition('?')[0], last < total)
        if not url:
            return
    raise SourceFailure('court_date_item_page_budget')


def _printed_archive_date(raw, page_count, title, label, deadline):
    """Recover a historical date from an explicit gazette imprint corroborated by the repository."""
    if not 1 <= page_count <= 6 or not (raster := shutil.which('pdftoppm')) or not (ocr := shutil.which('tesseract')):
        return None
    signed = dates(title)
    suffix = re.fullmatch(r'\d{2,3}-(\d{2})-(\d{2})', label)
    if len(signed) != 1 or not suffix:
        return None
    with tempfile.TemporaryDirectory(prefix='dentro-publication-imprint-') as directory:
        path = Path(directory) / 'act.pdf'
        path.write_bytes(raw)
        text = _ocr_archive_page(path, page_count, raster, ocr, deadline)
    publication = _corroborated_imprint(text.decode('utf-8'), signed.pop(), suffix)
    return (publication, text) if publication else None


def _corroborated_imprint(text, signed_on, suffix):
    imprints = re.findall(r'\bpublicad[oa] n[oa] [«"“]?[^.;]{2,64}?[»"”]? (?:do |no )?dia '
                          r'(\d{1,2} de [a-z]+ de \d{4})\b', normalized(text))
    recovered = {v for match in imprints for v in dates(match)}
    if len(recovered) == 1:
        publication = recovered.pop()
        if publication >= signed_on and publication[:4] == signed_on[:4] and publication[5:] == '-'.join(suffix.groups()):
            return publication
    return None


def _ocr_archive_page(path, page, raster, ocr, deadline, *, tsv=False):
    prefix = path.with_name('page')
    _run([raster, '-f', str(page), '-l', str(page), '-scale-to', '1800', '-singlefile', '-gray',
          str(path), str(prefix)], min(deadline, time.monotonic() + 8), 4096, serial_omp=True)
    command = [ocr, str(prefix.with_suffix('.pgm')), 'stdout', '-l', 'por', '--psm', '3']
    if tsv:
        command.append('tsv')
    raw, _ = _run(command, min(deadline, time.monotonic() + 12), 128 * 1024, serial_omp=True)
    return raw


def _readable_ocr(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8')), delimiter='\t', quoting=csv.QUOTE_NONE)
    if reader.fieldnames != 'level page_num block_num par_num line_num word_num left top width height conf text'.split():
        raise SourceFailure('court_date_ocr_result_unverified')
    words, confidence = [], []
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise SourceFailure('court_date_ocr_result_unverified')
        if row['level'] == '5' and row['text'].strip():
            word = row['text']
            value = float(row['conf'])
            if row['page_num'] != '1' or not 0 <= value <= 100:
                raise SourceFailure('court_date_ocr_result_unverified')
            words.append(word)
            if len(word) > 2 and word.isalpha():
                confidence.append(value)
    # Reject sparse or unclear scans before interpreting the absence of recruitment language.
    if len(confidence) < 24 or sum(value >= 70 for value in confidence) * 5 < len(confidence) * 4:
        raise SourceFailure('court_date_ocr_readability_unverified')
    return ' '.join(words)


def _recover_missing_pages(raw, pages, deadline):
    tools = [shutil.which(name) for name in ('pdfinfo', 'pdftoppm', 'tesseract')]
    if not 1 <= len(pages) <= 6 or not all(tools):
        raise SourceFailure('court_date_document_text_unverified')
    info, raster, ocr = tools
    recovered = [number for number, page in enumerate(pages, 1) if not page.strip()]
    with tempfile.TemporaryDirectory(prefix='dentro-court-date-ocr-') as directory:
        path = Path(directory) / 'act.pdf'
        path.write_bytes(raw)
        if _page_count(path, info, deadline) != len(pages):
            raise SourceFailure('court_date_ocr_page_count_unverified')
        complete = list(pages)
        for number in recovered:
            complete[number - 1] = _readable_ocr(_ocr_archive_page(path, number, raster, ocr, deadline, tsv=True))
    return complete, recovered


def _outside_publication_month_day(label, disclosure, window):
    """Bound a damaged year only when the publisher independently corroborates the month and day."""
    parts = re.fullmatch(r'(\d{3})-(\d{2}-\d{2})', label)
    if not parts or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', disclosure):
        return False
    try:
        next_day = date.fromisoformat(disclosure) + timedelta(days=1)
    except (ValueError, OverflowError):
        return False
    year = str(next_day.year)
    if (parts[2] != next_day.strftime('%m-%d') or
            parts[1] not in {year[:i] + year[i + 1:] for i in range(len(year))}):
        return False
    # Keep every possible year. A matching month/day within the window requires the exact edition.
    for possible_year in range(window[0].year, window[1].year + 1):
        try:
            possible = date.fromisoformat(f'{possible_year:04d}-{parts[2]}')
        except ValueError:
            continue
        if window[0] <= possible <= window[1]:
            return False
    return True


def _scan_scope(pages, title, label, disclosure, window):
    matches = [n for n, page in enumerate(pages, 1) if RECRUITMENT.search(normalized(page))]
    if not matches and not RECRUITMENT.search(normalized(title)) and _outside_publication_month_day(label, disclosure, window):
        return 'corroborated_month_day_outside_window', []
    return 'unresolved_scanned_publication', matches


def _screen(fetch, listing, title, url, stamp, label, profile, deadline, window):
    from rebuild.listings.range_court_dspace import _repository_pdf
    item = fetch(url, parent=listing.url)
    if item.url != url:
        raise SourceFailure('court_date_item_redirect')
    reader = read_archive_html(item)
    view = _one(reader, 'div#aspect_artifactbrowser_ItemViewer_div_item-view')
    fields = _item_fields(reader, view)
    if (fields.get('titulo') != title or normalized(profile['institution_name']) not in normalized(fields.get('autor', ''))
            or fields.get('data de publicacao', '(Sem informação)') != label):
        raise SourceFailure('court_date_member_metadata_unverified')
    pdf = _repository_pdf(item, reader, view, fetch)
    pages = _pdf_text(pdf.raw, deadline)
    evidence = {'url': url, 'pdf_url': pdf.url, 'sha256': digest(pdf.raw), 'pages': len(pages)}
    if not pages or any(not p.strip() for p in pages):
        printed = _printed_archive_date(pdf.raw, len(pages), title, label, deadline) if not stamp else None
        if printed and not window[0].isoformat() <= printed[0] <= window[1].isoformat():
            return {**evidence,
                    'date': printed[0], 'text_digest': retain(fetch.directory, printed[1]),
                    'basis': 'corroborated_gazette_imprint', 'matching_pages': []}, set()
        if not stamp:
            complete, numbers = _recover_missing_pages(pdf.raw, pages, deadline)
            full_text = '\f'.join(complete)
            disclosure = fields.get('data de disponibilizacao', '')
            basis, matches = _scan_scope(complete, title, label, disclosure, window)
            return {**evidence, 'date': None, 'text_digest': retain(fetch.directory, full_text.encode()),
                    'basis': basis,
                    'reported_publication': label, 'disclosed_on': disclosure,
                    'ocr_pages': numbers, 'matching_pages': matches}, set()
        raise SourceFailure('court_date_document_text_unverified')
    matches = [(i, p) for i, p in enumerate(pages, 1) if re.search(r'\b(?:concurso publico|certame publico)\b', normalized(p))]
    evidence.update(text_digest=retain(fetch.directory, '\f'.join(pages).encode()),
                    matching_pages=[i for i, _ in matches], date=stamp.isoformat() if stamp else None)
    kinds = {v for _, p in matches if (v := authorization_kind(p))}
    return evidence, kinds


def inspect_dates(collection, fetch, profile, window, deadline, result):
    """Check all dated and unclassifiable buckets before certifying the scoped inventory."""
    from rebuild.listings.range_court_dspace import _prove_act
    receipt = {'kind': 'court_publication_date_inventory', 'status': 'partial', 'url': collection.url,
               'listing_urls': [], 'documents': [], 'window': [day.isoformat() for day in window]}
    result['archive_coverage'].append(receipt)
    try:
        buckets = _buckets(collection, fetch, window, receipt)
        for bucket in buckets:
            for listing, title, url, stamp, label in _items(fetch, bucket, collection, receipt):
                try:
                    doc, kinds = _screen(fetch, listing, title, url, stamp, label, profile, deadline, window)
                    receipt['documents'].append(doc)
                    if doc.get('basis') == 'unresolved_scanned_publication':
                        raise SourceFailure('court_date_scanned_publication_needs_exact_edition')
                    if doc['matching_pages'] and not kinds:
                        if stamp:
                            result['publications'].append({'kind': 'institution_archive_lead', 'date': stamp.isoformat(),
                                'title': title, 'url': doc['pdf_url'], 'listing_url': listing.url,
                                'date_origin': 'court_repository_publication_date', 'matching_pages': doc['matching_pages']})
                        raise SourceFailure('court_date_contest_mention_needs_classification')
                    elif kinds:
                        if not stamp or len(kinds) != 1:
                            raise SourceFailure('court_date_act_scope_unverified')
                        act, proof = _prove_act(listing, title, url, fetch, profile, window, deadline, kinds.pop())
                        if not any(a['identity'] == act['identity'] for a in result['official_acts']):
                            result['official_acts'].append(act)
                            result['official_act_evidence'].append({'url': url, 'proof_id': act['source']['proof_id'], **proof})
                except (ValueError, OSError) as err:
                    result['gaps'].append({'reason': str(err)[:240], 'url': url, 'kind': 'court_date_document'})
    except (ValueError, OSError) as err:
        result['gaps'].append({'reason': str(err)[:240], 'url': collection.url, 'kind': 'court_date_index'})
    else:
        receipt['status'] = 'partial' if any(g.get('kind') == 'court_date_document' for g in result['gaps']) else 'checked'

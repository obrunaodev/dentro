"""Follow a checked MG gallery opening into the normal full-edital intake."""
import argparse
from datetime import date
from functools import partial
import json
from pathlib import Path
import re
import time

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.legacy_edition_store import seed_recovery_candidate
from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_edition_store, daily_local_openings, date_range, range_store
from rebuild.listings.daily_dou_store import selected_checkpoint
from rebuild.listings.pilot_schedule import PROFILES, ROOTS
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_handoff import SHA256
from rebuild.listings.range_http import MIB, OfficialFetch, SourceFailure, issuer_contexts
from rebuild.listings.range_mg_sweep import ROOT_ID, _gallery_tasks, verify_gallery_receipt
from rebuild.listings.runner import connect
from rebuild.listings.store import boundary


JOURNAL = 'mg-publication'
PRINT_DAY = re.compile(r'\b(\d{2})/(\d{2})/(20\d\d)\b')
PRINT_HINT = re.compile(r'^publicacao(?:\s*/\s*divulgacao| e divulgacao)? do edital d[eo] concurso publico\b')
DATE_CELL = re.compile(r'(?:ate |em )?' + PRINT_DAY.pattern)
DECLARATION = re.compile(r'\btornam? public[oa] (?:a realizacao|a abertura)\b')


def publication_hint(pages, require_year, through):
    """Read an exact calendar search hint from the original notice's publication row."""
    candidates = set()
    for page in pages:
        lines = [normalized(line) for line in page.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            if not PRINT_HINT.match(line):
                continue
            found = PRINT_DAY.findall(line)
            if not found and index + 1 < len(lines) and (cell := DATE_CELL.fullmatch(lines[index + 1])):
                found = [cell.groups()]
            for day, month, year in found:
                stamp = date(int(year), int(month), int(day))
                if stamp.year == require_year and stamp <= through:
                    candidates.add(stamp)
    if len(candidates) != 1:
        raise SourceFailure('mg_edition_publication_hint_unverified')
    return candidates.pop()


def _opening_words(text):
    source = normalized(text[:24_000])
    opening = DECLARATION.search(source)
    if opening is None:
        raise SourceFailure('mg_edition_opening_declaration_unverified')
    words = re.findall(r'[^\W_]+', source[opening.start():])
    if len(words) < 36:
        raise SourceFailure('mg_edition_opening_declaration_unverified')
    return words[:36]


def _opening_row(gallery):
    headings = {normalized(title) for title in gallery['titles']}
    matches = [(row, page) for page, rows in _rows_by_page(gallery) for row in rows
               if normalized(row['title']) in headings]
    if len(matches) != 1 or len(matches[0][0]['pdf_urls']) != 1:
        raise SourceFailure('mg_edition_original_gallery_row_unverified')
    return matches[0]


def _rows_by_page(gallery):
    offset = 0
    for page in gallery['pages']:
        limit = offset + page['rows']
        yield page, gallery['attachments'][offset:limit]
        offset = limit


def _gallery_opening(root, gallery, directory, through, deadline):
    row, page = _opening_row(gallery)
    title = normalized(row['title'])
    identifier = daily_local_openings.MG_NUMBERED_HEADING.fullmatch(title)
    if identifier is None:
        raise SourceFailure('mg_edition_numbered_opening_unverified')
    target, = row['pdf_urls']
    _, root_url, profile = root
    fetch = OfficialFetch(root_url, profile, directory, deadline)
    # The caller has already replayed the parent page and this exact file link.
    fetch.seen.add(page['url'])
    response = fetch(target, parent=page['url'], limit=8 * MIB, timeout=20)
    if (response.url != target or response.status != 200
            or response.headers.get('content-type', '').partition(';')[0] != 'application/pdf'):
        raise SourceFailure('mg_edition_gallery_pdf_response_unverified')
    pages = _pdf_text(response.raw, deadline)
    first = ' '.join(pages[:5])
    if title not in normalized(first[:8500]):
        raise SourceFailure('mg_edition_gallery_pdf_identity_unverified')
    day = publication_hint(pages, int(identifier[2]), through)
    receipt = {key: value for key, value in fetch.receipts[-1].items() if key not in ('retrieved_at', 'cached')}
    return day, title, _opening_words(first), {'page': page, 'document_url': row['url'], 'pdf': receipt}


def _edition_day(connection, journal, day, link, work, deadline, contexts):
    observation = 'mg-gallery-edition-' + digest(canonical(link))[:32]
    planned = date_range.run_identity([journal], (day, day), observation)

    def observe(task, window, directory, cache, stop):
        result = date_range.observe(task, window, directory, cache, stop, contexts=contexts)
        return dict(result, gallery_publication_discovery=link)

    run = date_range.run(connection, [journal], (day, day), observation, work,
                         max_tasks=1, seconds=deadline - time.monotonic(), retry_gaps=True, observer=observe,
                         export_name=f'checkpoints-{planned[:32]}.jsonl')
    attempt, _, checksum, payload = selected_checkpoint(connection, run['run_id'], JOURNAL, day)
    if payload.get('gallery_publication_discovery') != link or payload['state'] not in ('checked', 'partial'):
        raise SourceFailure('mg_edition_exact_day_unverified')
    return {'run': run['run_id'], 'root': JOURNAL, 'day': day, 'attempt': attempt, 'receipt': checksum}, payload


def _matching_opening(payload, directory, title, declaration):
    matches = [candidate for candidate in daily_local_openings.discover(payload, directory)
               if normalized(candidate['title']) == title]
    if len(matches) != 1:
        raise SourceFailure('mg_edition_exact_opening_unverified')
    candidate, = matches
    captured, _ = daily_local_openings.capture(payload, directory, candidate)
    if _opening_words(captured['article_text']) != declaration:
        raise SourceFailure('mg_edition_opening_declaration_conflict')
    return candidate


def _gallery_run_day(connection, run):
    dates = connection.execute('''SELECT DISTINCT publication_day FROM public.dentro_iaia_date_range_checkpoint
        WHERE run_id=%s AND root_id LIKE 'mg-gallery-%%' LIMIT 2''', (run,)).fetchall()
    if len(dates) != 1:
        raise ValueError('One checked SEPLAG sweep window required')
    return dates[0][0]


def _catalog_seed(connection, observed, candidate):
    identity = daily_edition_store.key(candidate)
    fresh = seed_recovery_candidate(connection, observed, candidate)
    saved = daily_edition_store.read(connection, identity)
    if saved is None or not daily_edition_store._same_candidate(saved['candidate'], candidate):
        raise SourceFailure('mg_edition_existing_candidate_conflict')
    return {'candidate_id': identity, 'publication_id': candidate['publication_id'],
            'publication_date': observed['day'].isoformat(), 'edition_id': candidate['edition_id'],
            'title': candidate['title'], 'edition_run': observed['run'], 'edition_receipt': observed['receipt'],
            'state': 'discovered' if fresh else saved['state']}


def advance(connection, root, journal, gallery_run, roster_run, work, *, offset, max_galleries, seconds, contexts):
    """Follow one bounded slice of already replayable publisher galleries."""
    boundary(connection)
    if (any(not SHA256.fullmatch(run) for run in (gallery_run, roster_run)) or not 0 <= offset <= 365
            or not 1 <= max_galleries <= 24 or not 1 <= seconds <= 900):
        raise ValueError('Bounded MG gallery edition handoff inputs required')
    directory = (work / 'bodies').resolve()
    day = _gallery_run_day(connection, gallery_run)
    roster = range_store.previous(connection, roster_run, ROOT_ID, day)
    if roster is None or 'gallery_roster' not in roster[3]:
        raise ValueError('Official MG publisher roster checkpoint required')
    _, _, checksum, payload = roster
    window = tuple(date.fromisoformat(value) for value in payload['window'])
    tasks = _gallery_tasks(root, payload['gallery_roster'], window, directory, checksum, payload['requests'])
    deadline = time.monotonic() + seconds
    result = {'entries': [], 'gaps': [], 'next_offset': offset}
    for metadata, _, _ in tasks[offset:offset + max_galleries]:
        if time.monotonic() >= deadline:
            break
        result['next_offset'] += 1
        key = metadata['id']
        try:
            saved = range_store.previous(connection, gallery_run, key, day)
            if saved is None:
                raise SourceFailure('mg_edition_gallery_checkpoint_unavailable')
            attempt, _, receipt, source = saved
            gallery = verify_gallery_receipt(source, directory, root=root, roster_checkpoint=roster)
            hint, title, declaration, proof = _gallery_opening(root, gallery, directory, window[1], deadline)
            link = {'gallery_run': gallery_run, 'gallery_id': key, 'gallery_day': day.isoformat(),
                    'gallery_attempt': attempt, 'gallery_receipt': receipt, 'roster_run': roster_run,
                    'roster_receipt': checksum, 'suggested_day': hint.isoformat(), 'opening_title': title,
                    'declaration_digest': digest(canonical(declaration)), **proof}
            observed, printed = _edition_day(connection, journal, hint, link, work, deadline, contexts)
            candidate = _matching_opening(printed, directory, title, declaration)
            result['entries'].append(_catalog_seed(connection, observed, candidate))
        except (ValueError, OSError) as error:
            result['gaps'].append({'gallery_id': key, 'reason': str(error)[:240]})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gallery-run', required=True)
    parser.add_argument('--roster-run', required=True)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--max-galleries', type=int, default=12)
    parser.add_argument('--seconds', type=int, default=360)
    parser.add_argument('--tls-issuers', type=Path)
    args = parser.parse_args()
    root, = date_range.roots_and_profiles(ROOTS, PROFILES, [ROOT_ID])
    journal, = date_range.roots_and_profiles(ROOTS, PROFILES, [JOURNAL])
    contexts = issuer_contexts(args.tls_issuers, set(journal[2]['hosts'])) if args.tls_issuers else {}
    with connect() as connection:
        result = advance(connection, root, journal, args.gallery_run, args.roster_run, args.work, offset=args.offset,
                         max_galleries=args.max_galleries, seconds=args.seconds, contexts=contexts)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()

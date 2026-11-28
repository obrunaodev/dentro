"""Follow approved notice URLs linked from verified date-range PDF page leads."""
import argparse
from contextlib import ExitStack
from datetime import date
import json
from pathlib import Path
import re
import time

from rebuild.blind.handoff import DEFAULT_LIMITS, discover, notice_urls
from rebuild.blind.handoff_pdf_limits import RANGE_PDF_BYTES
from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.handoff_trust import edge_allowed, scope_for, validate_policy
from rebuild.blind.handoff_week import _merge_candidate
from rebuild.transport.spool import PdfSpool
from rebuild.institutions.source import decode, unique_object
from rebuild.core.encoding import canonical, digest
from rebuild.listings.range_gazettes import pdf_from_edition
from rebuild.transport.http import MAX_RESPONSE, MIB
from rebuild.transport.bodies import retain, retain_pdf


MAX_NOTICES = 12
MAX_CHECKPOINT_LINE = 64 * MIB
MAX_INPUT_GAPS = 100
SHA256 = re.compile(r'[0-9a-f]{64}')
IDENTITY = re.compile(r'(?:edital|concurso)\s*(?:n[ºo°.]*\s*)?\d{1,4}\s*/\s*\d{4}', re.I)
NOTICE = re.compile(r'concurso\s+p[úu]blico|processo\s+seletivo', re.I)


def _checkpoint(raw):
    entry = json.loads(raw, object_pairs_hook=unique_object)
    payload = entry.get('result') if isinstance(entry, dict) else None
    if (not isinstance(payload, dict)
            or any(not isinstance(entry.get(key), str) or not SHA256.fullmatch(entry[key])
                   for key in ('run_id', 'input_digest', 'receipt_digest'))
            or digest(canonical(payload)) != entry['receipt_digest']):
        raise ValueError('Date-range checkpoint receipt digest differs')
    dates, day = payload.get('window'), payload.get('day')
    if (not isinstance(dates, list) or len(dates) != 2
            or any(not isinstance(stamp, str) or date.fromisoformat(stamp).isoformat() != stamp for stamp in dates)
            or not isinstance(day, str) or not dates[0] <= day <= dates[1] or date.fromisoformat(day).isoformat() != day):
        raise ValueError('Date-range checkpoint has an invalid publication window')
    return entry, tuple(dates)


def _body(directory, expected, limit):
    if not isinstance(expected, str) or not SHA256.fullmatch(expected):
        raise ValueError('Retained evidence SHA-256 required')
    path = (directory / expected).resolve()
    if not path.is_relative_to(directory) or not 0 < path.stat().st_size <= limit:
        raise ValueError('Retained evidence lies outside its body boundary')
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError('Retained evidence bytes differ from their digest')
    return raw


def _notice_spans(text, url, policy, unsupported=None):
    spans = {}
    for link in notice_urls(text):
        begin = max(0, link['start'] - 1200)
        identities = list(IDENTITY.finditer(text, begin, link['start']))
        if not identities or not NOTICE.search(text, identities[-1].start(), link['start']):
            continue
        if link['error']:
            continue
        try:
            destination = scope_for(policy, link['url'])
        except ValueError:
            # Interleaved columns can place unrelated printed URLs next to the notice.
            continue
        if destination['kind'] not in ('institution', 'organizer'):
            continue
        try:
            edge_allowed(policy, url, link['url'])
        except ValueError as error:
            if unsupported is not None:
                unsupported(link['url'], str(error))
            continue
        start, end = identities[-1].start(), link['end']
        previous = spans.get(start)
        # Adjacent official URLs belong to one notice only when its nearest edital is the same.
        if previous is not None and end - previous <= 250:
            spans[start] = end
        elif previous is None:
            spans[start] = end
    return spans.items()


def _verified_pages(bodies, attachment, part, receipts):
    source = attachment['source_sha256']
    if (attachment['url'], source) not in receipts:
        raise ValueError('PDF source lacks its successful checkpoint HTTP receipt')
    archive = _body(bodies, source, MAX_RESPONSE)
    if digest(pdf_from_edition(archive, part)) != attachment['pdf_sha256']:
        raise ValueError('Decoded PDF differs from its checkpoint digest')
    text = _body(bodies, attachment['page_text_sha256'], 16 * MIB).decode('utf-8')
    pages = text.split('\f')
    if type(attachment['pages']) is not int or len(pages) != attachment['pages']:
        raise ValueError('Retained PDF text page count differs from its checkpoint')
    return pages


def _evidence_key(row):
    return row['url'], row['pdf_sha256'], row['page_text_sha256']


def _checkpoint_notices(entry, bodies, policy, deadline, input_gap):
    payload = entry['result']
    attachments = {_evidence_key(row): row for row in payload.get('attachments', [])}
    parts = {(edition['id'], part['pdf_url']): part for edition in payload['editions']
             for part in edition.get('pdf_parts', [edition]) if part.get('pdf_url')}
    receipts = {(r['url'], r['sha256']) for r in payload['requests']
                if r['status'] == 200 and r['method'] == 'GET' and r.get('sha256')}
    verified_key, pages = None, []
    for lead in payload['publications']:
        if time.monotonic() >= deadline:
            return
        if lead.get('kind') != 'page_lead':
            continue
        url = lead['url']
        try:
            if scope_for(policy, url)['kind'] != 'notice':
                continue
        except ValueError:
            continue
        locator = {'page': lead['page'], 'date': lead['date'], 'lane': payload['root']['scope'],
                   'source_id': payload['root']['id'], 'edition_id': lead['edition_id'],
                   'checkpoint_sha256': entry['receipt_digest'], 'page_text_sha256': lead['page_text_sha256']}
        try:
            part = parts[(lead['edition_id'], url)]
            key = _evidence_key(lead)
            part_identity = (lead['edition_id'], key)
            if verified_key != part_identity:
                pages = _verified_pages(bodies, attachments[key], part, receipts)
                verified_key = part_identity
            if type(lead['page']) is not int or type(part.get('pdf_page_offset', 0)) is not int:
                raise ValueError('PDF lead has an invalid page locator')
            index = lead['page'] - part.get('pdf_page_offset', 0) - 1
            if lead['date'] != payload['day'] or lead['date'] != part['date'] or not 0 <= index < len(pages):
                raise ValueError('PDF lead is outside its exact checkpoint date or page bounds')
            text = pages[index]
            def unsupported(destination, reason):
                input_gap({'url': url, 'locator': locator, 'destination': destination,
                           'kind': 'unapproved_notice_destination', 'reason': reason[:240]})

            for start, end in _notice_spans(text, url, policy, unsupported):
                yield {'url': url, 'sha256': lead['pdf_sha256'], 'text': text[start:end],
                       'locator': {**locator, 'text_start': start, 'text_end': end}}
        except (KeyError, OSError, ValueError) as error:
            input_gap({'url': url, 'locator': locator, 'reason': str(error)[:240]})


def _inputs(work, policy, maximum, deadline, checkpoint, expected_run_id):
    bodies = (work / 'bodies').resolve()
    notices, gaps, seen, checkpoints = [], [], set(), set()
    run_id = window = None
    daily_portal_dates = set()
    deferred = dropped = 0

    def input_gap(gap):
        nonlocal dropped
        if len(gaps) < MAX_INPUT_GAPS:
            gaps.append(gap)
        else:
            dropped += 1

    with (work / checkpoint).open('rb') as stream:
        for line in iter(lambda: stream.readline(MAX_CHECKPOINT_LINE + 1), b''):
            if len(line) > MAX_CHECKPOINT_LINE:
                raise ValueError('Date-range checkpoint exceeds its byte boundary')
            entry, dates = _checkpoint(line)
            if expected_run_id is not None and entry['run_id'] != expected_run_id:
                raise ValueError('Date-range checkpoint belongs to a different run')
            payload = entry['result']
            day_root = (payload['day'], payload['root']['id'])
            if run_id is None:
                run_id = entry['run_id']
            if entry['run_id'] != run_id or day_root in checkpoints:
                raise ValueError('Date-range checkpoints mix runs or duplicate root dates')
            checkpoints.add(day_root)
            # Daily institutional readers retain the date they actually queried.
            if payload.get('adapter') == 'portal' and dates == (payload['day'],) * 2:
                daily_portal_dates.add(payload['day'])
            elif window is None:
                window = dates
            elif dates != window:
                raise ValueError('Date-range checkpoints mix publication windows')
            for notice in _checkpoint_notices(entry, bodies, policy, deadline, input_gap):
                loc = notice['locator']
                identity = (notice['url'], notice['sha256'], loc['page'], loc['text_start'])
                if identity not in seen:
                    seen.add(identity)
                    if len(notices) < maximum:
                        notices.append(notice)
                    else:
                        deferred += 1
            if time.monotonic() >= deadline:
                break
    if run_id is None:
        raise ValueError('No date-range checkpoints to inspect')
    if window is None:
        window = min(daily_portal_dates), max(daily_portal_dates)
    if any(not window[0] <= day <= window[1] for day in daily_portal_dates):
        raise ValueError('Daily portal checkpoint lies outside the publication window')
    return run_id, window, notices, deferred, gaps, dropped


def _acquire_notice(notice, policy, window, blob_dir, deadline, limits, fetcher, pdf_budget):
    with ExitStack() as resources:
        def owned_fetch(url, allowed, until, **options):
            receipt = fetcher(url, allowed, until, **options)
            spool = receipt.get('pdf_spool') if isinstance(receipt, dict) else None
            if isinstance(spool, PdfSpool):
                resources.callback(spool.close)
            return receipt

        report, receipts = discover(notice, policy, window, limits=limits, fetcher=owned_fetch,
                                    range_pdf_budget=pdf_budget)
        for receipt in receipts.values():
            if 'pdf_spool' in receipt:
                retain_pdf(blob_dir, receipt['pdf_spool'], deadline)
            else:
                retain(blob_dir, receipt['raw'])
    return report


def _follow(notices, policy, window, blob_dir, deadline, fetcher, stream_pdfs):
    reports, documents = [], {}
    limits = dict(DEFAULT_LIMITS)
    remaining = RANGE_PDF_BYTES if stream_pdfs else limits['bytes']
    for notice in notices:
        limits['seconds'] = min(DEFAULT_LIMITS['seconds'], int(deadline - time.monotonic()))
        if min(limits['seconds'], remaining, limits['requests']) < 1:
            break
        limits['bytes'] = min(remaining, DEFAULT_LIMITS['bytes'])
        report = _acquire_notice(notice, policy, window, blob_dir, deadline, dict(limits), fetcher,
                                 remaining if stream_pdfs else None)
        reports.append(report)
        limits['requests'] -= report['requests']
        remaining -= report['reserved_bytes']
        for document in report['documents']:
            _merge_candidate(documents, document, notice)
    return reports, documents


def run(work, policy, output, *, max_notices=MAX_NOTICES, seconds=DEFAULT_LIMITS['seconds'], fetcher=None,
        checkpoint='checkpoints.jsonl', expected_run_id=None, stream_pdfs=False):
    """Verify exported range evidence and retain its separately acquired handoff graph."""
    validate_policy(policy)
    if (not isinstance(work, Path) or not isinstance(output, Path) or output.exists()
            or not isinstance(checkpoint, str) or not re.fullmatch(r'checkpoints(?:-[0-9a-f]{32})?\.jsonl', checkpoint)
            or type(max_notices) is not int or not 1 <= max_notices <= MAX_NOTICES
            or type(seconds) is not int or not 1 <= seconds <= DEFAULT_LIMITS['seconds']
            or fetcher is not None and not callable(fetcher) or type(stream_pdfs) is not bool):
        raise ValueError('An acquisition directory, new output directory and bounded handoff budget are required')
    if fetcher is None:
        fetcher, stream_pdfs = scoped_fetcher(policy), True
    deadline = time.monotonic() + seconds
    run_id, window, notices, deferred, gaps, dropped = _inputs(work, policy, max_notices, deadline,
                                                           checkpoint, expected_run_id)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    blobs = output / 'blobs'
    blobs.mkdir(mode=0o700)
    reports, documents = _follow(notices, policy, window, blobs, deadline, fetcher, stream_pdfs)
    deferred += len(notices) - len(reports)
    no_scoped_notice = not notices and not gaps and time.monotonic() < deadline
    if no_scoped_notice:
        gaps.append({'reason': 'No authorized notice identified in the retained PDF page leads'})
    bounded = deferred or time.monotonic() >= deadline or any(report['status'] == 'bounded' for report in reports)
    incomplete = not reports or gaps or any(report['status'] != 'complete_supported_graph' for report in reports)
    status = 'bounded' if bounded else 'incomplete' if incomplete else 'complete_supported_graph'
    summary = {'run_id': run_id, 'window': list(window), 'status': status, 'notices': len(reports),
               'deferred_notices': deferred, 'additional_candidates': len(documents), 'omitted_input_gaps': dropped,
               'no_scoped_notice': no_scoped_notice and not bounded}
    (output / 'handoff.json').write_bytes(canonical({**summary, 'policy_sha256': digest(canonical(policy)),
                                                     'input_gaps': gaps, 'reports': reports}))
    (output / 'candidates.jsonl').write_bytes(b''.join(canonical(row) + b'\n' for row in documents.values()))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--max-notices', type=int, default=MAX_NOTICES)
    parser.add_argument('--seconds', type=int, default=DEFAULT_LIMITS['seconds'])
    args = parser.parse_args()
    if not 0 < args.policy.stat().st_size <= 256 * 1024:
        parser.error('Bounded handoff policy required')
    result = run(args.work, decode(args.policy.read_bytes()), args.output,
                 max_notices=args.max_notices, seconds=args.seconds)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()

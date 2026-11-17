"""Extend retained week candidates through dynamic official handoffs into a NEW directory."""
import argparse
import gzip
import json
from pathlib import Path
import re
import time
from rebuild.blind.handoff import DEFAULT_LIMITS
from rebuild.blind.handoff import discover, notice_urls
from rebuild.blind.handoff_trust import edge_allowed, scope_for, validate_policy
from rebuild.institutions.source import canonical, digest


def verified_file(directory, relative, files):
    """Read an exact manifest member and reject path traversal or changed evidence."""
    if relative not in files:
        raise ValueError('Unretained evidence member')
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError('Evidence path escapes acquisition directory')
    raw = path.read_bytes()
    if digest(raw) != files[relative]['sha256'] or len(raw) != files[relative]['bytes']:
        raise ValueError('Sealed evidence file changed: ' + relative)
    return raw


def retained_notices(directory, policy, *, diagnostics=None):
    """Derive notice spans from retained page candidates, using no answer-key data."""
    if not isinstance(directory, Path):
        raise ValueError('Acquisition directory required')
    if diagnostics is not None and not isinstance(diagnostics, list):
        raise ValueError('Mutable input-gap list required')
    validate_policy(policy)
    manifest = json.loads((directory / 'freeze.json').read_bytes())
    files = {entry['path']: entry for entry in manifest['files']}
    candidates = [json.loads(line) for line in verified_file(directory, 'candidates.jsonl', files).splitlines()]
    requests = [json.loads(line) for line in verified_file(directory, 'requests.jsonl', files).splitlines()]
    receipts = {row['sha256']: row for row in requests if row.get('status') == 200 and row.get('stored_path')}
    seen, notices, page_cache = set(), {}, {}
    for candidate_index, candidate in enumerate(candidates):
        try:
            if scope_for(policy, candidate['official_url'])['kind'] != 'notice':
                continue
        except ValueError:
            continue
        if 'extracted_page_file' in candidate:
            path = candidate['extracted_page_file']
            if path not in page_cache:
                page_cache[path] = json.loads(verified_file(directory, path, files))
            text = next(page['text'] for page in page_cache[path] if page['page'] == candidate['page'])
            locator = {'file': path, 'page': candidate['page'], 'file_sha256': files[path]['sha256'],
                       'lane': candidate['lane'], 'source_id': candidate['source_id']}
        elif candidate['inspection_level'] == 'body':
            path, text = 'candidates.jsonl', candidate['excerpt']
            locator = {'file': path, 'candidate_index': candidate_index, 'field': 'excerpt',
                       'file_sha256': files[path]['sha256'], 'lane': candidate['lane'], 'source_id': candidate['source_id']}
        else:
            continue
        receipt = receipts[candidate['evidence_sha256']]
        if candidate['evidence_sha256'] not in seen:
            if digest(gzip.decompress(verified_file(directory, receipt['stored_path'], files))) != candidate['evidence_sha256']:
                raise ValueError('Retained source digest mismatch')
            seen.add(candidate['evidence_sha256'])
        for link in notice_urls(text):
            try:
                edge_allowed(policy, candidate['official_url'], link['url'])
            except ValueError:
                continue
            preceding = text[max(0, link['start'] - 1200):link['start']]
            identities = list(re.finditer(r'(?i)edital\s*(?:n[ºo°.]*\s*)?\d{1,4}\s*/\s*\d{4}', preceding))
            # A gazette page contains unrelated acts. Bind the URL to the nearest
            # explicit edital, rather than inheriting every identifier on the page.
            if not identities:
                if diagnostics is not None:
                    diagnostics.append({'url': link['url'], 'locator': locator,
                                        'reason': 'No nearest explicit edital identity in retained notice context'})
                continue
            start = max(0, link['start'] - 1200) + identities[-1].start()
            end = link['end']
            if not re.search(r'(?i)concurso\s+p[úu]blico', text[start:end]):
                if diagnostics is not None:
                    diagnostics.append({'url': link['url'], 'locator': locator,
                                        'reason': 'No concurso-publico context binding URL to nearest edital'})
                continue
            identity = (path, locator.get('page'), locator.get('candidate_index'), start)
            if identity not in notices:
                notices[identity] = {'url': candidate['official_url'], 'sha256': candidate['evidence_sha256'],
                    'text': text[start:end], 'locator': {**locator, 'text_start': start, 'text_end': end}}
            elif end - notices[identity]['locator']['text_end'] <= 250:
                notices[identity]['text'] = text[start:end]
                notices[identity]['locator']['text_end'] = end
    return list(notices.values())


def _merge_candidate(documents, document, notice):
    identity = document['publication_id']
    previous = documents.get(identity)
    origins = [] if previous is None else previous['origins']
    listing_origins = [] if previous is None else previous['listing_origins']
    if previous is None or (previous['download_status'] != 'acquired' and document['download_status'] == 'acquired'):
        single_body = document['download_status'] == 'acquired' and len(document['attachments']) == 1
        documents[identity] = {**document, 'origins': origins, 'lane': notice['locator']['lane'],
            'source_id': notice['locator']['source_id'], 'issuer': None,
            'inspection_level': 'body' if single_body else 'metadata',
            'evidence_sha256': document['attachments'][0]['sha256'] if single_body else document['listing_sha256'],
            'attachment_sha256': document['attachments'][0]['sha256'] if single_body else None,
            'excerpt': document['listing_row'],
            'linked_evidence_sha256': list(dict.fromkeys([notice['sha256'], document['listing_sha256']]))}
    documents[identity]['listing_origins'] = list(listing_origins)
    for listing in document['listing_origins']:
        if listing not in documents[identity]['listing_origins']:
            documents[identity]['listing_origins'].append(listing)
    origin = {'notice_sha256': document['notice_sha256'], 'notice_locator': document['notice_locator']}
    if origin not in documents[identity]['origins']:
        documents[identity]['origins'].append(origin)


def run(directory, policy, output, window, *, fetcher=None):
    """Preserve week candidates and write handoff receipts/bodies separately from sealed input."""
    if not isinstance(output, Path) or output.exists():
        raise ValueError('Use a new output directory')
    diagnostics = []
    notices = retained_notices(directory, policy, diagnostics=diagnostics)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'blobs').mkdir()
    documents, reports, cache = {}, [], {}
    remaining = dict(DEFAULT_LIMITS)
    deadline = time.monotonic() + remaining['seconds']
    def cached_fetch(url, allowed, request_deadline, *, max_bytes):
        if url not in cache:
            from rebuild.events.transport import fetch
            cache[url] = (fetch if fetcher is None else fetcher)(url, allowed, request_deadline, max_bytes=max_bytes)
        return cache[url]
    for notice in notices[:12]:
        remaining['seconds'] = min(DEFAULT_LIMITS['seconds'], int(deadline - time.monotonic()))
        if remaining['seconds'] < 1 or remaining['requests'] < 1 or remaining['bytes'] < 1:
            break
        options = {'fetcher': cached_fetch, 'limits': dict(remaining)}
        report, receipts = discover(notice, policy, window, **options)
        reports.append(report)
        remaining['requests'] -= report['requests']
        remaining['bytes'] -= report['reserved_bytes']
        for receipt in receipts.values():
            (output / 'blobs' / receipt['sha256']).write_bytes(receipt['raw'])
        for document in report['documents']:
            _merge_candidate(documents, document, notice)
    deferred = len(notices) - len(reports)
    if not notices:
        diagnostics.append({'reason': 'No compatible retained notice found; unsupported input is not negative coverage'})
    status = 'bounded' if deferred or any(report['status'] == 'bounded' for report in reports) else (
        'incomplete' if diagnostics or any(report['status'] != 'complete_supported_graph' for report in reports)
        else 'complete_supported_graph')
    (output / 'handoff.json').write_bytes(canonical({'regression_only': True, 'reports': reports,
        'deferred_notices': deferred, 'input_gaps': diagnostics, 'status': status,
        'input_support': 'retained page text or body excerpts with nearest edital and concurso-publico context; other shapes remain unsupported'}))
    original = (directory / 'candidates.jsonl').read_bytes()
    additional = b''.join(canonical(row) + b'\n' for row in documents.values())
    (output / 'candidates.jsonl').write_bytes(original + additional)
    return {'notices': len(notices), 'additional_candidates': len(documents),
            'deferred_notices': deferred, 'status': status, 'statuses': [report['status'] for report in reports]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--acquisition', type=Path, required=True)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--replay-capture', type=Path)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    args = parser.parse_args()
    from rebuild.blind.handoff_capture import retained_fetcher
    fetcher = retained_fetcher(args.replay_capture) if args.replay_capture else None
    result = run(args.acquisition, json.loads(args.policy.read_bytes()), args.output, (args.start, args.end), fetcher=fetcher)
    print(json.dumps(result))


if __name__ == '__main__':
    main()

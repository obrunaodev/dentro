"""Run independent bounded institution-root discovery into a fresh regression output."""
import argparse
from datetime import date
import json
from pathlib import Path
from urllib.parse import urlsplit
from rebuild.blind.handoff import DEFAULT_LIMITS, _accepted_receipt, discover
from rebuild.blind.handoff_capture import retained_fetcher
from rebuild.blind.handoff_trust import scope_for, validate_policy
from rebuild.core.urls import canonical_url
from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.handoff_week import _merge_candidate
from rebuild.core.encoding import canonical
import time
import re


def _seed(root, policy, boundary, deadline):
    url = root['url']
    for attempt in range(2):
        try:
            receipt = boundary(url, [url], deadline, max_bytes=DEFAULT_LIMITS['response_bytes'])
        except TimeoutError:
            if attempt or deadline - time.monotonic() < 1:
                raise
        else:
            _accepted_receipt(receipt, url, DEFAULT_LIMITS['response_bytes'], policy)
            return receipt


def validate_configuration(configuration):
    """Require reviewed, scope-bound directory roots with traceable provenance."""
    if not isinstance(configuration, dict) or set(configuration) != {'policy', 'roots'}:
        raise ValueError('Directory policy and independently justified roots required')
    policy, roots = configuration['policy'], configuration['roots']
    validate_policy(policy)
    if not isinstance(roots, list) or not 1 <= len(roots) <= 4:
        raise ValueError('One to four institution roots required')
    for root in roots:
        if (not isinstance(root, dict) or set(root) != {'url', 'provenance_url', 'provenance_sha256', 'reason', 'lane'}
                or scope_for(policy, root['url'])['kind'] != 'institution'
                or root['lane'] not in ('federal', 'mg_state', 'bh_municipal')
                or canonical_url(root['provenance_url']) != root['provenance_url']
                or not isinstance(root['provenance_sha256'], str) or not re.fullmatch('[a-f0-9]{64}', root['provenance_sha256'])
                or not isinstance(root['reason'], str) or not 1 <= len(root['reason']) <= 1000):
            raise ValueError('Reviewed institution root provenance required')


def run_directories(configuration, output, window, *, fetcher=None, seconds=None):
    """Discover official institution/event rows without supplying any known event path."""
    validate_configuration(configuration)
    if (not isinstance(window, tuple) or len(window) != 2 or any(type(value) is not str for value in window)
            or tuple(date.fromisoformat(value).isoformat() for value in window) != window or window[0] > window[1]):
        raise ValueError('Inclusive canonical date window required')
    if fetcher is not None and not callable(fetcher):
        raise ValueError('HTTP boundary callable required')
    if seconds is not None and (type(seconds) is not int or not 1 <= seconds <= DEFAULT_LIMITS['seconds']):
        raise ValueError('A bounded shared directory budget is required')
    if not isinstance(output, Path) or output.exists():
        raise ValueError('Use a new output directory')
    policy, roots = configuration['policy'], configuration['roots']
    boundary = scoped_fetcher(policy) if fetcher is None else fetcher
    output.mkdir(parents=True)
    (output / 'blobs').mkdir()
    reports, documents, gaps = [], {}, []
    deadline = None if seconds is None else time.monotonic() + seconds
    for root in roots:
        limit = time.monotonic() + DEFAULT_LIMITS['seconds'] if deadline is None else deadline
        if limit - time.monotonic() < 1:
            gaps.append({'url': root['url'], 'kind': 'bounded', 'reason': 'Shared directory deadline exhausted'})
            continue
        try:
            receipt = _seed(root, policy, boundary, limit)
        except (OSError, ValueError) as error:
            gaps.append({'url': root['url'], 'reason': str(error), 'kind': 'blocked'})
            continue
        def seeded_fetch(url, allowed, deadline, *, max_bytes):
            return receipt if url == root['url'] else boundary(url, allowed, deadline, max_bytes=max_bytes)
        notice = {'url': root['url'], 'sha256': receipt['sha256'], 'text': root['url'],
                  'locator': {'source_kind': 'institution_directory', 'lane': root['lane'],
                              'source_id': scope_for(policy, root['url'])['id'], **root}}
        remaining = DEFAULT_LIMITS['seconds'] if deadline is None else int(deadline - time.monotonic())
        if remaining < 1:
            gaps.append({'url': root['url'], 'kind': 'bounded', 'reason': 'Shared directory deadline exhausted'})
            continue
        limits = {**DEFAULT_LIMITS, 'seconds': remaining}
        report, receipts = discover(notice, policy, window, fetcher=seeded_fetch, limits=limits, directory=True)
        reports.append(report)
        for acquired in receipts.values():
            (output / 'blobs' / acquired['sha256']).write_bytes(acquired['raw'])
        for document in report['documents']:
            _merge_candidate(documents, document, notice)
    status = 'bounded' if (any(report['status'] == 'bounded' for report in reports)
                           or any(gap['kind'] == 'bounded' for gap in gaps)) else 'incomplete'
    (output / 'handoff.json').write_bytes(canonical({'regression_only': True, 'reports': reports,
        'input_gaps': gaps, 'status': status, 'roots': roots, 'per_root_limits': DEFAULT_LIMITS,
        'input_support': 'Independent scoped institution-directory fanout; no claim that the sealed notice input identifies these departments/events'}))
    (output / 'candidates.jsonl').write_bytes(b''.join(canonical(row) + b'\n' for row in documents.values()))
    return {'roots': len(roots), 'reports': len(reports), 'additional_candidates': len(documents), 'status': status}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--replay-capture', type=Path)
    parser.add_argument('--transport', choices=('python', 'system-curl'), default='python')
    parser.add_argument('--tls-issuers', type=Path)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    args = parser.parse_args()
    configuration = json.loads(args.policy.read_bytes())
    boundary = retained_fetcher(args.replay_capture) if args.replay_capture else None
    if args.tls_issuers is not None:
        if args.replay_capture or args.transport != 'python':
            parser.error('TLS issuer supplements apply only to the verified live Python transport')
        from rebuild.institutions.source import PublicHTTPS
        from rebuild.listings.range_http import issuer_contexts
        hosts = {urlsplit(item['url']).hostname for item in configuration['policy']['scopes']}
        contexts = issuer_contexts(args.tls_issuers, hosts)
        def connection(host, **options):
            return PublicHTTPS(host, context=contexts.get(host), **options)
        boundary = scoped_fetcher(configuration['policy'], connection_factory=connection)
    if args.transport == 'system-curl' and args.replay_capture is None:
        from rebuild.blind.handoff_curl import curl_hop
        boundary = scoped_fetcher(configuration['policy'], hop_fetcher=curl_hop)
    print(json.dumps(run_directories(configuration, args.output,
                                    (args.start, args.end), fetcher=boundary)))


if __name__ == '__main__':
    main()

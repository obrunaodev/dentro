"""Check discovered public endpoints and retain observed redirects without claiming extraction coverage."""
import argparse
import concurrent.futures
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from collectors.banks import public_url
from collectors.transport import PublicHTTPSHandler
from collectors.sources import SafeRedirect


def check(url, cache):
    candidate = 'https://' + url[7:] if url.startswith('http://') else url
    if not public_url(candidate):
        return url, {'status': 'invalid_url'}
    try:
        with build_opener(SafeRedirect(), PublicHTTPSHandler()).open(Request(candidate, headers={'User-Agent': 'Dentro-source-directory/1.0'}), timeout=12) as response:
            final = response.url
            if not public_url(final):
                raise ValueError('Non-public redirect')
            body = response.read(1024 * 1024)
            digest = hashlib.sha256(body).hexdigest()
            (cache / (digest + '.html')).write_bytes(body)
            return url, {'status': 'reachable', 'requested_url': candidate, 'resolved_url': final,
                         'http_status': response.status, 'sha256': digest,
                         'content_type': response.headers.get('Content-Type', ''),
                         'body_truncated': len(body) == 1024 * 1024}
    except (OSError, URLError, ValueError) as exc:
        return url, {'status': 'unavailable', 'requested_url': candidate,
                     'http_status': exc.code if isinstance(exc, HTTPError) else None,
                     'error': type(exc).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path(__file__).resolve().parents[1] / 'backend/reference_data')
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--only-unchecked', action='store_true')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    dataset = json.loads((args.directory / 'official_sources.json').read_text())
    urls = sorted({entry['protocol']['request']['url'] if 'protocol' in entry else entry.get('discovered_url', entry['url'])
                   for entry in dataset['sources']})
    previous_path = args.directory / 'source_checks.json'
    previous_data = json.loads(previous_path.read_text()) if args.only_unchecked and previous_path.exists() else {'checks': {}, 'checked_at': None}
    previous = {url: {'checked_at': previous_data['checked_at'], **result} for url, result in previous_data['checks'].items()}
    urls = [url for url in urls if url not in previous]
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        results = dict(pool.map(lambda url: check(url, args.cache), urls))
    checked_at = datetime.now(timezone.utc).isoformat()
    results = {url: {**result, 'checked_at': checked_at} for url, result in results.items()}
    value = {'schema_version': 1, 'checked_at': checked_at, 'checks': {**previous, **results}}
    (args.directory / 'source_checks.json').write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'checked': len(results), 'reachable': sum(item['status'] == 'reachable' for item in results.values())}))


if __name__ == '__main__':
    main()

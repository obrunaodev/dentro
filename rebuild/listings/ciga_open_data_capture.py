"""Capture CIGA's official monthly package and dated resources in the shared body store."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlencode

from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings.ciga_open_data import ORIGIN, archive_rows, resources
from rebuild.listings.range_http import _one_request
from rebuild.transport.bodies import retain

_API = ORIGIN + '/api/3/action/'
_METADATA_LIMIT = 3 * 1024 * 1024


def _request(url, limit):
    reply = _one_request(url, 'GET', None, {}, limit, monotonic() + 45, contexts={}, bounded_gzip=True)
    if reply.status != 200 or reply.url != url:
        raise ValueError('CIGA open-data capture requires a direct response from the publisher')
    return reply.raw


def _metadata(action, query, capture):
    url = _API + action + '?' + urlencode(query)
    raw = capture(url, _METADATA_LIMIT)
    response = decode(raw)
    if not isinstance(response, dict) or response.get('success') is not True:
        raise ValueError('Official CKAN request failed')
    return url, raw, response['result']


def _month_package(first, directory, fetch):
    title = f'Publicações de {first:%m/%Y}'
    filters = 'organization:ciga AND groups:diario-oficial-dos-municipios-ciga-diario'
    query = {'fq': filters, 'q': f'title:"{title}"', 'rows': 2}
    url, raw, found = _metadata('package_search', query, fetch)
    search_sha = retain(directory, raw)
    entries = [item for item in found['results'] if item['title'] == title]
    if found['count'] != len(entries) or len(entries) != 1:
        raise ValueError('CIGA has not published a unique package for this month')
    entry, = entries
    package_url, raw, package = _metadata('package_show', {'id': entry['name']}, fetch)
    if (package['id'], package['name'], package['title']) != (entry['id'], entry['name'], title):
        raise ValueError('CIGA search and active package disagree')
    return package, dict(search_url=url, search_sha256=search_sha, package_url=package_url,
                         package_sha256=retain(directory, raw))


def capture(first, last, directory, *, fetch=_request, cached=()):
    """Acquire verified resources for one month, reusing previously checked bytes."""
    if (not isinstance(first, date) or not isinstance(last, date) or first > last
            or (first.year, first.month) != (last.year, last.month) or not isinstance(directory, Path)):
        raise ValueError('Expected two dates in the same month and one evidence directory')
    package, result = _month_package(first, directory, fetch)
    package_sha = result['package_sha256']
    result.update(first=str(first), last=str(last), resources=[])
    previous = {rec['url']: rec for rec in cached if rec.get('package_sha256') == package_sha}
    for row in resources(package, first, last):
        stored = previous.get(row['url'])
        if stored and not re.fullmatch(r'[0-9a-f]{64}', stored['sha256']):
            raise ValueError('Invalid retained CIGA resource digest')
        path = directory / stored['sha256'] if stored else None
        if path and path.is_file() and not path.is_symlink():
            body = path.read_bytes()
            if digest(body) != stored['sha256']:
                raise ValueError('Retained CKAN resource failed integrity verification')
        else:
            body = fetch(row['url'], row['size'])
        row['sha256'] = digest(body)
        # Reconcile the advertised number of records before the ZIP can support a coverage claim.
        for _ in archive_rows(row, body):
            pass
        retain(directory, body)
        result['resources'].append(dict(row, package_sha256=package_sha))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--first', type=date.fromisoformat, required=True)
    parser.add_argument('--last', type=date.fromisoformat, required=True)
    parser.add_argument('--bodies', type=Path, required=True)
    parser.add_argument('--reuse', type=Path, help='Previously retained capture receipt')
    args = parser.parse_args()
    cached = json.loads(args.reuse.read_bytes())['resources'] if args.reuse else ()
    print(json.dumps(capture(args.first, args.last, args.bodies, cached=cached), ensure_ascii=False))


if __name__ == '__main__':
    main()

"""Capture a daily independent comparison without granting listing sites access to official intake."""

import argparse
from datetime import datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from tools.audit_external_listings import MAP, compare, words
from tools.audit_municipal_listing_scopes import audit, directory


URLS = {'pci': 'https://www.pciconcursos.com.br/concursos/',
        'ache': 'https://www.acheconcursos.com.br/concursos-abertos'}
CATALOG_QUERY = """from database import connect
import json
with connect('vps') as db:
    db.execute('SET TRANSACTION READ ONLY')
    db.execute("SET LOCAL statement_timeout='15s'")
    rows = db.execute('''SELECT DISTINCT ON (contest_id) contest_id, payload #>> '{beneficiary,name}'
        FROM public.dentro_app_official_lifecycle_revision
        ORDER BY contest_id, revision DESC LIMIT 50001''').fetchall()
    if len(rows)>50000 or any(not name for _,name in rows):
        raise ValueError('Incomplete catalog identity export')
    print(json.dumps([{'id': str(key), 'name': name} for key,name in rows]))
"""


def get_index(provider):
    url = URLS[provider]
    request = Request(url, headers={'User-Agent': 'Dentro/1.0 (public listing coverage audit)'})
    with urlopen(request, timeout=15) as response:
        if response.status != 200 or urlsplit(response.url)[:2] != urlsplit(url)[:2]:
            raise ValueError('Unexpected listing index response')
        return response.read(8 * 1024 * 1024 + 1)


def publish(path, payload):
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(gzip.compress(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode(), mtime=0))
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def run(destination, now, snapshot, geography, catalog, fetch):
    """Commit each provider separately so replay reads only missing independent controls."""
    day = now.astimezone(ZoneInfo('America/Sao_Paulo')).date()
    folder = destination / day.isoformat()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    missing = [p for p in URLS if not (folder / (p + '.json.gz')).exists()]
    if not missing:
        return {}
    coverage = snapshot()
    age = now - datetime.fromisoformat(coverage['as_of'])
    if not timedelta(0) <= age <= timedelta(days=1):
        raise ValueError('Coverage export is stale or in the future')
    statuses = {scope: value for scope, _, _, value in coverage['rows']}
    geo, rows = geography(), catalog()
    names = directory(geo['municipalities'])
    states = {words(r['name']).replace(' ', '-'): r['uf'] for r in geo['states']}
    states['federais'] = 'NACIONAL'
    result = {}
    for provider in missing:
        try:
            raw = fetch(provider)
            control = compare(raw, provider, states, rows)
            scoped = audit(provider, raw, states, names, statuses, control)
            unread = sorted(key for key, state in control['section_status'].items()
                            if state in ('partial', 'unread', 'conflicting'))
            suffix = '.partial.json.gz' if unread else '.json.gz'
            publish(folder / (provider + suffix), {
                'captured_at': now.isoformat(), 'catalog_count': len(rows), 'coverage_as_of': coverage['as_of'],
                'unread_sections': unread, 'index': control, 'municipalities': scoped})
            result[provider] = {'articles': control['unique_articles'], 'municipal': scoped['counts_by_route_state']}
            if unread:
                result[provider]['partial'] = unread
        except (OSError, ValueError) as error:
            result[provider] = {'failed': str(error)[:180]}
    return result


def capture_openings(destination, now, observe):
    """Keep the first complete public observation per local day and retry after failed observations."""
    folder = destination / now.astimezone(ZoneInfo('America/Sao_Paulo')).date().isoformat()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = folder / 'public-openings.json.gz'
    if output.exists():
        return {'state': 'already_recorded'}
    try:
        observed = observe()
        publish(output, observed)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return {'failed': str(error)[:180]}
    return {key: len(rows) for key, rows in observed.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--coverage', type=Path, required=True)
    parser.add_argument('--catalog-runtime', required=True)
    parser.add_argument('--public-base', help='Observe signed openings visible on this public catalog')
    args = parser.parse_args()

    def catalog():
        cmd = ['docker', 'exec', '-i', args.catalog_runtime, 'python', '-B', '-']
        return json.loads(subprocess.run(cmd, input=CATALOG_QUERY.encode(), stdout=subprocess.PIPE,
                                         check=True, timeout=25).stdout)

    def geography():
        with gzip.open(MAP) as stream:
            return json.load(stream)

    now = datetime.now(timezone.utc)
    visibility = {}
    if args.public_base:
        from tools.observe_public_openings import capture_runtime
        visibility['public_openings'] = capture_openings(args.destination, now,
            lambda: capture_runtime(args.public_base, args.catalog_runtime))
    result = run(args.destination, now, lambda: json.loads(args.coverage.read_bytes()),
                 geography, catalog, get_index)
    result.update(visibility)
    print(json.dumps(result or {'state': 'already_recorded'}, sort_keys=True))
    return int(any('failed' in receipt or 'partial' in receipt for receipt in result.values()))


if __name__ == '__main__':
    raise SystemExit(main())

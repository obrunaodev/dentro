"""Seed municipal publication routes from bounded, shared official DOM/ES editions."""

import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import gzip
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo

from rebuild.blind.handoff_html import normalized
from rebuild.listings.national_source_leads import INVENTORY
from rebuild.listings.range_http import _one_request
from rebuild.listings.source_dom_es import ROOT, original, witnesses


def collect(municipalities, end, days, evidence, deadline, fetch):
    """Read each edition once and validate one original for each exact IBGE scope."""
    if not 1 <= days <= 30 or not municipalities:
        raise ValueError('A populated municipality directory and 1–30 days are required')
    names = {normalized(t['name']): t['ibge_id'] for t in municipalities if t['uf'] == 'ES'}
    proofs, issues = {}, defaultdict(int)
    for offset in range(days):
        day = end - timedelta(days=offset)
        if time.monotonic() >= deadline:
            raise TimeoutError('DOM/ES shared seed scan exceeded its overall deadline')
        try:
            for row in witnesses(day, evidence, deadline, fetch):
                city = names.get(normalized(row['city']))
                if city is None:
                    continue
                scope = f"municipal:{row['branch']}:{city[:2]}:{city}"
                if scope in proofs:
                    continue
                try:
                    proofs[scope] = original(row, evidence, deadline, fetch)
                except (ValueError, OSError) as exc:
                    issues[str(exc)[:100]] += 1
        except (OSError, ValueError) as exc:
            issues[f'{day} {str(exc)[:100]}'] += 1
    return proofs, dict(issues)


def record(connection, proofs, today):
    """Record scoped source history and coalesce replays with identical original bytes."""
    from rebuild.listings.source_url_registry import _record

    additions = 0
    for scope, proof in sorted(proofs.items()):
        with connection.transaction():
            connection.execute('SELECT pg_advisory_xact_lock(1313093)')
            seen = connection.execute("""SELECT 1 FROM public.dentro_iaia_official_source_history
                WHERE scope=%s AND kind='diario' AND url=%s AND evidence->>'original_url'=%s
                  AND evidence->>'original_sha256'=%s AND observed_on=%s LIMIT 1""",
                (scope, ROOT, proof['original_url'], proof['original_sha256'], today)).fetchone()
            if not seen:
                _record(connection, [scope], 'diario', 'dom-es:municipal-edition', today, ROOT, proof)
                additions += 1
    return additions


def main():
    """Collect a fresh seed artifact and optionally register its verified originals."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days', type=int, default=14)
    parser.add_argument('--seconds', type=int, default=600, choices=range(30, 1201), metavar='30..1200')
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--register', action='store_true')
    args = parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    with gzip.open(INVENTORY) as f:
        towns = json.load(f)['municipalities']
    def fetch(url, deadline):
        return _one_request(url, 'GET', None, {}, 3*1024*1024, deadline, contexts={})
    proofs, issues = collect(towns, today, args.days, args.evidence, time.monotonic()+args.seconds, fetch)
    result = {'schema_version': 1, 'root': ROOT, 'scopes': proofs}
    args.output.write_bytes(gzip.compress(json.dumps(result, ensure_ascii=False, sort_keys=True,
                                                      separators=(',', ':')).encode(), mtime=0))
    counts = {'verified_scopes': len(proofs), 'issue_counts': issues, 'registered': None}
    if args.register:
        from rebuild.listings.runner import connect
        with connect() as connection:
            counts['registered'] = record(connection, proofs, today)
    print(json.dumps(counts, sort_keys=True))


if __name__ == '__main__':
    main()

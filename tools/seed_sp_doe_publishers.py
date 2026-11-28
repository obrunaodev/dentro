"""Discover São Paulo municipal issuers from original DOESP publications."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import partial
import gzip
import json
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

from rebuild.core.text import normalized
from rebuild.listings.national_source_leads import INVENTORY
from rebuild.listings.range_http import _one_request
from rebuild.transport.bodies import retain
from rebuild.listings import source_sp_doe as source


_RECRUITMENT = re.compile(r'\b(?:concursos? publicos?|processos? seletivos?)\b')


def _locations(municipalities):
    locations = defaultdict(set)
    for row in municipalities:
        if row['uf'] == 'SP' and row['ibge_id'].startswith('35'):
            locations[normalized(row['name'])].add(row['ibge_id'])
    return {name: next(iter(codes)) for name, codes in locations.items() if len(codes) == 1}


def _read_day(day, fetch, bodies, deadline):
    url = source.listing_url(day)
    try:
        response = fetch(url, deadline)
        acts = source.listing(day, response)
    except (OSError, ValueError) as error:
        return {'date': day.isoformat(), 'url': url, 'gap': str(error)[:180]}, None, []
    return {'date': day.isoformat(), 'url': url, 'sha256': retain(bodies, response.raw),
            'listed_acts': len(acts)}, response, acts


def _qualify(item, fetch, bodies, deadline):
    scope, options = item
    issues = Counter()
    for act, response in options[:3]:
        try:
            result = source.proof(act, scope, fetch(act.url, deadline), response, bodies)
        except (OSError, ValueError) as error:
            issues[str(error)[:180]] += 1
        else:
            return scope, result, issues
    return scope, None, issues


def _lead(item, fetch, bodies, deadline):
    scope, act = item
    try:
        original = fetch(act.url, deadline)
        auth, text = source.original(act, original)
    except (OSError, ValueError) as error:
        return {'scope': scope, 'day': act.day, 'url': act.url, 'gap': str(error)[:180]}
    return {'scope': scope, 'day': act.day, 'title': act.title, 'url': source.PUBLIC + act.slug,
            'original_url': act.url, 'original_sha256': retain(bodies, original.raw), 'auth_code': auth,
            'recruitment_mention': bool(_RECRUITMENT.search(normalized((act.title + ' ' + text)[:100000])))}


def collect(municipalities, end, days, bodies, deadline, fetch, *, excluded_scopes=frozenset()):
    """Check all advertised dates, then verify one original per matched IBGE scope."""
    if type(end) is not date or type(days) is not int or not 1 <= days <= 30:
        raise ValueError('Choose a publication date and 1–30 days')
    cities = _locations(municipalities)
    if not cities:
        raise ValueError('São Paulo IBGE identities are required')
    listings, candidates, issues, proofs, leads = [], defaultdict(list), Counter(), {}, []
    with ThreadPoolExecutor(max_workers=3) as workers:
        for offset in range(days):
            day = end - timedelta(days=offset)
            entry, response, acts = _read_day(day, fetch, bodies, deadline)
            listings.append(entry)
            for act in acts:
                code = cities.get(normalized(act.city))
                if code is None or act.branch is None:
                    issues['municipality_or_power_unresolved'] += 1
                    continue
                scope = f'municipal:{act.branch}:35:{code}'
                if scope in excluded_scopes:
                    continue
                candidates[scope].append((act, response))
                if _RECRUITMENT.search(normalized(act.title + ' ' + act.excerpt)):
                    leads.append((scope, act))
        for scope, result, failures in workers.map(partial(_qualify, fetch=fetch, bodies=bodies, deadline=deadline),
                                                  sorted(candidates.items())):
            issues.update(failures)
            if result is not None:
                proofs[scope] = result
        screened = list(workers.map(partial(_lead, fetch=fetch, bodies=bodies, deadline=deadline), leads))
    return {'schema_version': 1, 'root': source.ROOT, 'days': listings, 'scopes': proofs,
            'candidate_scopes': len(candidates), 'recruitment_leads': screened, 'issue_counts': dict(issues)}


def register(connection, proofs, observed_on):
    """Add each freshly verified publisher binding through the existing registry transaction."""
    from rebuild.listings.source_url_registry import _record

    covered = 0
    for scope, proof in proofs.items():
        if proof['scope'] != scope or proof['verification'] != source.QUALIFICATION:
            raise ValueError('Source qualification does not bind the requested scope')
        with connection.transaction():
            connection.execute('SELECT pg_advisory_xact_lock(1313093)')
            previous = connection.execute('''SELECT 1 FROM public.dentro_iaia_official_source_history
                WHERE scope=%s AND kind='diario' LIMIT 1''', (scope,)).fetchone()
            _record(connection, [scope], 'diario', source.PROTOCOL, observed_on, source.ROOT, proof)
            covered += previous is None
    return covered


def main():
    """Run a bounded official-root blind scan and optionally record its fresh evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--end', type=date.fromisoformat)
    parser.add_argument('--days', type=int, default=14, choices=range(1, 31), metavar='1..30')
    parser.add_argument('--seconds', type=int, default=600, choices=range(30, 1201), metavar='30..1200')
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--register', action='store_true')
    parser.add_argument('--missing-only', action='store_true', help='Skip scopes with any existing Diário history')
    args = parser.parse_args()
    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    end = args.end or today
    if end > today or (args.register and (today - end).days + args.days - 1 > source.MAX_WITNESS_AGE):
        parser.error(f'Registration requires dates within the last {source.MAX_WITNESS_AGE} days')
    args.evidence.mkdir(parents=True, exist_ok=True)
    with gzip.open(INVENTORY) as stream:
        towns = json.load(stream)['municipalities']

    def fetch(url, deadline):
        if time.monotonic() >= deadline:
            raise TimeoutError('DOESP blind scan deadline')
        return _one_request(url, 'GET', None, {}, 3 * 1024 * 1024, deadline, contexts={})

    excluded = frozenset()
    if args.missing_only:
        from rebuild.institutions.sync import connect

        with connect() as connection:
            excluded = frozenset(scope for scope, in connection.execute('''SELECT DISTINCT scope
                FROM public.dentro_iaia_official_source_history WHERE kind='diario'
                AND split_part(scope,':',1)='municipal' AND split_part(scope,':',3)='35' '''))
    capture = collect(towns, end, args.days, args.evidence, time.monotonic() + args.seconds, fetch,
                      excluded_scopes=excluded)
    args.output.write_bytes(gzip.compress(json.dumps(capture, ensure_ascii=False, sort_keys=True,
                                                      separators=(',', ':')).encode(), mtime=0))
    result = {'listed_acts': sum(row.get('listed_acts', 0) for row in capture['days']),
              'days_with_gaps': sum('gap' in row for row in capture['days']), 'issue_counts': capture['issue_counts'],
              'excluded_scopes': len(excluded), 'candidate_scopes': capture['candidate_scopes'],
              'verified_scopes': len(capture['scopes']),
              'recruitment_mentions': sum(row.get('recruitment_mention', False) for row in capture['recruitment_leads'])}
    if args.register:
        from rebuild.institutions.sync import connect

        with connect() as connection:
            result['newly_covered'] = register(connection, capture['scopes'], today)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()

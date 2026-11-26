"""Locate independent listings in the official coverage matrix without feeding them to discovery."""

import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from tools.audit_external_listings import HOSTS, Index, MAP, words


OWNER = re.compile(r'\b(prefeitura|camara)(?: municipal)? (?:da estancia turistica |do municipio )?d[aeo] ')
SHARED = re.compile(r'\b(?:prefeitura(?: municipal)? e (?:a )?camara|camara(?: municipal)? e (?:a )?prefeitura)\b')


def directory(towns):
    """Index full IBGE municipal names within each UF, including same-name collisions."""
    names = defaultdict(lambda: defaultdict(set))
    for town in towns:
        names[town['uf']][tuple(words(town['name']).split())].add(town['ibge_id'])
    return names


def municipal_scope(raw, uf, names):
    """Associate explicit prefeitura or câmara captions only with an exact name and UF."""
    caption = words(raw)
    hits = list(OWNER.finditer(caption))
    if len(hits) != 1 or SHARED.search(caption):
        return None
    hit, = hits
    tail = tuple(caption[hit.end():].split())
    candidates = []
    for length in range(1, len(tail) + 1):
        ids = names.get(uf, {}).get(tail[:length])
        if ids and (length == len(tail) or tail[length] == uf.lower()):
            candidates.extend(ids)
    if len(set(candidates)) == 1:
        city = candidates[0]
        power = 'executive' if hit[1] == 'prefeitura' else 'legislative'
        return f'municipal:{power}:{city[:2]}:{city}'


def audit(provider, raw, states, names, coverage, benchmark):
    """Separate missing publisher routes from capture or identity work inside mapped scopes."""
    index = Index(provider, states)
    index.feed(raw.decode('utf-8-sig'))
    index.close()
    leads, withheld = [], []
    for article in benchmark['articles']:
        row = index.rows[article['url']]
        captions = row['labels'] | row['titles']
        matches = {scope for uf in row['areas'] for title in captions
                   if (scope := municipal_scope(title, uf, names))}
        reason = None
        if any(len(OWNER.findall(words(t))) > 1 or SHARED.search(words(t)) for t in captions) or len(matches)>1:
            reason = 'multiple_possible_municipal_employers'
        elif not matches:
            reason = ('municipal_employer_unresolved' if any(OWNER.search(words(t)) for t in captions)
                      else 'no_explicit_municipal_employer')
        else:
            scope, = matches
            if scope in coverage:
                leads.append(dict(article, scope=scope, diario_status=coverage[scope]))
            else:
                reason = 'scope_absent_from_matrix'
        if reason:
            withheld.append({'url':article['url'],'reason':reason,'candidate_scopes':sorted(matches)})
    return {'counts_by_route_state': dict(Counter(i['diario_status'] for i in leads)), 'articles': leads,
            'withheld_counts': dict(Counter(i['reason'] for i in withheld)), 'withheld': withheld,
            'total_articles':len(benchmark['articles'])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in (*HOSTS, 'coverage', 'benchmark', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    with gzip.open(MAP) as stream:
        geo = json.load(stream)
    with gzip.open(args.benchmark) as stream:
        benchmark = json.load(stream)
    coverage = json.loads(args.coverage.read_bytes())
    status = {scope: state for scope, _, _, state in coverage['rows']}
    states = {words(r['name']).replace(' ', '-'): r['uf'] for r in geo['states']}
    states['federais'] = 'NACIONAL'
    names = directory(geo['municipalities'])
    result = {'coverage_as_of': coverage['as_of']}
    for provider in HOSTS:
        raw = getattr(args, provider).read_bytes()
        if sha256(raw).hexdigest() != benchmark[provider]['source_sha256']:
            raise ValueError('Listing capture differs from benchmark')
        result[provider] = audit(provider, raw, states, names, status, benchmark[provider])
    args.output.write_bytes(gzip.compress(json.dumps(result, ensure_ascii=False, indent=1).encode(), mtime=0))


if __name__ == '__main__':
    main()

"""Build auditable JSON references from downloaded public metadata without executing upstream code."""
import argparse
import ast
import csv
import hashlib
import io
import json
import re
import unicodedata
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from reference_entities import entity_sources


def folded(value):
    return ''.join(char for char in unicodedata.normalize('NFKD', value.casefold()) if not unicodedata.combining(char))


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.current, self.text = [], None, []

    def handle_starttag(self, tag, attributes):
        if tag == 'a':
            self.current, self.text = dict(attributes).get('href'), []

    def handle_data(self, text):
        if self.current:
            self.text.append(text)

    def handle_endtag(self, tag):
        if tag == 'a' and self.current:
            self.links.append((self.current, ' '.join(''.join(self.text).split())))
            self.current = None


def links(path):
    parser = Links()
    parser.feed(path.read_text(encoding='utf-8'))
    return parser.links


def read_csv(path):
    return list(csv.DictReader(io.StringIO(path.read_bytes().decode('latin1')), delimiter=';'))


def provenance(cache, manifest):
    return [{**item, 'sha256': hashlib.sha256((cache / item['file']).read_bytes()).hexdigest()}
            for item in manifest['upstreams']]


def taxonomy(cache, policy, evidence, timestamp):
    occupations = [row for row in read_csv(cache / policy['occupation_file']) if row['CODIGO'] in policy['occupation_codes']]
    selected = {row['CODIGO'] for row in occupations}
    synonyms = [row for row in read_csv(cache / policy['synonym_file'])
                if row['CODIGO'] in selected and folded(row['TITULO']) not in {folded(term) for term in policy['ambiguous_aliases']}]
    role_terms = sorted({row['TITULO'] for row in occupations + synonyms} | set(policy['specialties']) | set(policy['additional_titles']), key=folded)
    return {'schema_version': 1, 'generated_at': timestamp, 'label': policy['label'],
            'search_terms': policy['publication_terms'], 'gazette_queries': policy['gazette_queries'], 'role_terms': role_terms,
            'occupations': occupations, 'synonyms': synonyms, 'policy': policy,
            'provenance': [item for item in evidence if item['file'] in policy['provenance_files']],
            'limitation': 'Vocabulário expansível; CBO não é uma lista exaustiva de cargos públicos. Títulos genéricos exigem especialidade de TI no cargo; conteúdo programático e escolaridade não comprovam vaga de TI.'}


def source_entry(label, url, scope, branch, state, city, evidence, kind='gazette', **extra):
    identity = json.dumps([url, scope, branch, state, city], ensure_ascii=False)
    return {'id': hashlib.sha256(identity.encode()).hexdigest()[:24], 'label': label, 'url': url,
            'jurisdiction': scope, 'branch': branch, 'kind': kind,
            'geography': {'jurisdiction': scope, 'state': state, 'municipality_id': city},
            'status': 'discovered', 'collection_status': 'unvalidated', 'provenance_url': evidence,
            'definition': None, **extra}


def state_sources(cache, manifest, states):
    entries = []
    for directory in manifest['state_directories']:
        for url, label in links(cache / directory['file']):
            if not any(folded(word) in folded(label) for word in directory['label_terms']):
                continue
            matches = [state for state in states if folded(state['nome']) in folded(label)]
            if not matches:
                continue
            # Longest names prevent one state being attributed to its similarly named neighbor.
            state = max(matches, key=lambda item: len(item['nome']))
            if label in directory.get('rejected_labels', []):
                continue
            entries.append(source_entry(label, url, 'state', directory['branch'], state['sigla'], None,
                                        directory['url'], directory['kind']))
    return entries


def municipal_sources(cache, manifest, cities):
    entries = []
    root = cache / manifest['municipal_directory']['folder']
    for path in sorted(root.rglob('*.py')):
        tree, territory, urls = ast.parse(path.read_text()), None, []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                if any(isinstance(target, ast.Name) and target.id == 'TERRITORY_ID' for target in node.targets):
                    territory = ast.literal_eval(node.value)
                if any(isinstance(target, ast.Name) and target.id in manifest['municipal_directory']['url_fields'] for target in node.targets):
                    urls.extend(value.value for value in ast.walk(node.value) if isinstance(value, ast.Constant)
                                and isinstance(value.value, str) and value.value.startswith(('https://', 'http://')) and '{' not in value.value)
        if str(territory) not in cities:
            continue
        city = cities[str(territory)]
        evidence = manifest['municipal_directory']['blob_root'] + path.relative_to(root).as_posix()
        for url in dict.fromkeys(urls):
            entries.append(source_entry('Diário municipal · ' + city['name'], url, 'municipal', 'executive',
                                        city['state'], city['id'], evidence))
    return entries


def court_sources(cache, manifest, states):
    entries = []
    directory = manifest['court_directory']
    profiles = json.loads((cache / directory['index']).read_text())
    for index, (profile_url, label) in enumerate(profiles):
        path = cache / directory['folder'] / f'{index}.html'
        if not path.exists():
            continue
        candidates = [url for url, text in links(path) if text.rstrip('/') == url.rstrip('/') and urlsplit(url).hostname
                      and urlsplit(url).hostname.endswith('.jus.br') and urlsplit(url).hostname != urlsplit(profile_url).hostname
                      and not urlsplit(url).hostname.endswith('.' + urlsplit(profile_url).hostname.removeprefix('www.'))]
        if not candidates:
            continue
        state = next((item for item in states if folded(item['nome']) in folded(label)), None)
        scope = 'state' if state and 'regional' not in folded(label) else 'federal'
        entries.append(source_entry(label, candidates[0], scope, 'judiciary', state['sigla'] if scope == 'state' else None,
                                    None, profile_url, 'institution'))
    return entries


def assemble_sources(cache, destination, manifest, states, cities):
    sources = state_sources(cache, manifest, states) + municipal_sources(cache, manifest, cities) + court_sources(cache, manifest, states)
    sources.extend(entity_sources(cache, manifest['entity_directory'], cities, source_entry))
    sources.extend(manifest['additional_sources'])
    sources = list({entry['id']: entry for entry in sources}.values())
    checks_path = destination / 'source_checks.json'
    checks = json.loads(checks_path.read_text()) if checks_path.exists() else {'checks': {}, 'checked_at': None}
    for entry in sources:
        check = checks['checks'].get(entry['url'])
        if check is not None:
            entry['http_check'] = {'checked_at': checks['checked_at'], **check}
            if check['status'] == 'reachable':
                entry['discovered_url'], entry['url'] = entry['url'], check['resolved_url']
                entry['status'] = 'reachable'
        if 'protocol' in entry:
            endpoint = checks['checks'].get(entry['protocol']['request']['url'])
            if endpoint is not None:
                entry['endpoint_check'] = endpoint
        html_confirmed = check is not None and check['status'] == 'reachable' and 'text/html' in check['content_type']
        if entry['url'].startswith('https://') and ('protocol' in entry or html_confirmed):
            entry['definition'] = {'label': entry['label'], 'url': entry['url'], 'adapter': 'html',
                'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'role': entry['kind'],
                'geography': entry['geography'], 'allowed_hosts': [urlsplit(entry['url']).hostname],
                'path_prefix': '/', 'config': entry.get('protocol', {'include_root': True, **({'include_terms': []} if entry['kind'] == 'gazette' else {})}), 'enabled': True}
    return sources


def build(cache, destination):
    manifest = json.loads((destination / 'research_manifest.json').read_text())
    timestamp = datetime.now(timezone.utc).isoformat()
    evidence = provenance(cache, manifest)
    states = json.loads((cache / manifest['states_file']).read_text())
    state_ids = {str(state['id']): state['sigla'] for state in states}
    cities = {str(city['id']): {'id': str(city['id']), 'name': city['nome'], 'state': state_ids[str(city['id'])[:2]]}
              for city in json.loads((cache / manifest['cities_file']).read_text())}
    sources = assemble_sources(cache, destination, manifest, states, cities)
    municipal_index = {}
    for source in sources:
        if source['jurisdiction'] == 'municipal':
            municipal_index.setdefault(source['geography']['municipality_id'], {}).setdefault(source['branch'], []).append(source['id'])
    for city in cities.values():
        city['sources'] = municipal_index.get(city['id'], {})
        city['coverage'] = {branch: 'discovered' if city['sources'].get(branch) else 'unresolved'
                            for branch in ('executive', 'legislative', 'independent')}
        city['coverage']['judiciary'] = 'not_applicable'
    summary = {'states': len(states), 'municipalities': len(cities), 'sources': len(sources),
               'municipalities_with_discovered_sources': len({entry['geography']['municipality_id'] for entry in sources if entry['jurisdiction'] == 'municipal'}),
               'municipalities_without_discovered_sources': len(cities) - len(municipal_index),
               'verified_collectors': 0, 'complete': False}
    directory = {'schema_version': 1, 'generated_at': timestamp, 'summary': summary, 'sources': sources,
                 'states': states, 'municipalities': list(cities.values()), 'provenance': evidence,
                 'limitation': 'Inventário parcial de canais descobertos, não certificação de cobertura. URLs de diretórios podem estar desatualizadas. Órgãos e portais institucionais não equivalem a diários. Município sem canal identificado permanece sem cobertura; não se inventam endereços.'}
    for name, value in [('official_sources.json', directory), ('it_research.json', taxonomy(cache, manifest['it_policy'], evidence, timestamp))]:
        (destination / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({**summary, 'role_terms': len(taxonomy(cache, manifest['it_policy'], evidence, timestamp)['role_terms'])}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--destination', type=Path, default=Path(__file__).resolve().parents[1] / 'backend/reference_data')
    args = parser.parse_args()
    build(args.cache, args.destination)

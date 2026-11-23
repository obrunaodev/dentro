"""Build a nationwide seed map from retained official directory exports."""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from build_reference_data import Links, folded

UPSTREAMS = {
    'ibge.json': 'https://servicodados.ibge.gov.br/api/v1/localidades/municipios?orderBy=nome',
    'pr.html': 'https://www.parana.pr.gov.br/Pagina/Sites-das-Prefeituras-e-Camaras-Municipais',
    'alesp.html': 'https://www.al.sp.gov.br/documentacao/links-de-interesse/',
    'pi.json': 'https://sistemas.tce.pi.gov.br/api/portaldacidadania/prefeituras',
}
MUNICIPAL_FAMILIES = ('executive', 'legislative', 'indirect', 'independent')
STATE_FAMILIES = (*MUNICIPAL_FAMILIES, 'judiciary')


def municipality_rows(raw):
    """Use IBGE's municipality identity and preserve special territorial records."""
    rows = []
    for item in json.loads(raw):
        immediate = item['regiao-imediata']
        uf = (immediate['regiao-intermediaria'] if immediate else item['microrregiao']['mesorregiao'])['UF']
        rows.append((str(item['id']), uf['sigla'], item['nome']))
    if len(rows) != len({row[0] for row in rows}):
        raise ValueError('Duplicate IBGE locality identity')
    return sorted(rows)


def html_links(text):
    parser = Links()
    parser.feed(text)
    return parser.links


def directory_rows(inputs, municipalities):
    """Match official directory labels within a UF or by exact IBGE code."""
    names = {(uf, folded(name)): code for code, uf, name in municipalities}
    codes = {code: (uf, name) for code, uf, name in municipalities}
    pr = inputs['pr.html'].decode()
    sections = re.split(r'<h4[^>]*class="collapsible-item-title[^>]*>.*?</h4>', pr, flags=re.S)
    if len(sections) != 3 or 'Prefeituras' not in pr or 'Câmaras' not in pr:
        raise ValueError('Official Paraná directory layout changed')
    for branch, section in zip(('executive', 'legislative'), sections[1:], strict=True):
        for url, label in html_links(section.split('layout-column-editable', 1)[0]):
            yield 'pr.html', names.get(('PR', folded(label))), branch, url
    for url, label in html_links(inputs['alesp.html'].decode('latin-1')):
        prefix = 'Prefeitura do Município de '
        if label.startswith(prefix):
            yield 'alesp.html', names.get(('SP', folded(label[len(prefix):]))), 'executive', url
    for item in json.loads(inputs['pi.json']):
        code = str(item['codIBGE'])
        if codes.get(code, ('', ''))[0] != 'PI':
            raise ValueError('TCE-PI returned a code outside current Piauí geography')
        for branch, field in (('executive', 'urlPrefeitura'), ('legislative', 'urlCamara')):
            yield 'pi.json', code, branch, item.get(field)


def public_link(value):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value.strip())
        return url.scheme in ('http', 'https') and '.' in (url.hostname or '') and not url.username and not url.password
    except ValueError:
        return False


def build(inputs, legacy, verified_routes):
    """Keep existing publication candidates separate from new institutional site leads."""
    rows = municipality_rows(inputs['ibge.json'])
    old = {row['id']: row for row in legacy['municipalities']}
    if set(old) != {code for code, _, _ in rows}:
        raise ValueError('IBGE and legacy geography differ; reconcile before merging')
    leads = defaultdict(lambda: defaultdict(list))
    seen = set()
    for origin, code, branch, url in directory_rows(inputs, rows):
        if not code or not public_link(url):
            continue
        identity = (code, branch, url.strip(), origin)
        if identity not in seen:
            seen.add(identity)
            leads[code][branch].append({'url': url.strip(), 'directory': origin})
    sources = defaultdict(list)
    gazettes = set()
    for source in legacy['sources']:
        geo = source['geography']
        key = (source['jurisdiction'], geo['state'], geo['municipality_id'])
        sources[key].append(source['id'])
        if source['jurisdiction'] == 'municipal' and source['kind'] == 'gazette':
            gazettes.add(geo['municipality_id'])
    classifications = Path(__file__).resolve().parents[1] / 'rebuild/geography/classifications.json'
    districts = {item['ibge_code'] for item in json.loads(classifications.read_bytes())['exceptions']
                 if item['level'] == 'locality'}
    if not districts <= set(old):
        raise ValueError('IBGE special-locality classification is missing')
    municipalities = [dict(ibge_id=code, uf=uf, name=name,
                           expected_families=[] if code in districts else MUNICIPAL_FAMILIES,
                           municipal_status='special_locality' if code in districts else 'unresolved',
                           institution_leads=dict(leads.get(code, {})),
                           existing_source_ids=sorted(sources['municipal', uf, code]))
                      for code, uf, name in rows]
    states = [dict(ibge_id=str(row['id']), uf=row['sigla'], name=row['nome'],
                   expected_families=STATE_FAMILIES,
                   existing_source_ids=sorted(sources['state', row['sigla'], None]))
              for row in sorted(legacy['states'], key=lambda row: row['id'])]
    return {'schema_version': 1, 'authority': 'seed_inventory',
            'provenance': {key: {'url': url, 'sha256': sha256(inputs[key]).hexdigest()}
                           for key, url in UPSTREAMS.items()},
            'summary': {'statistical_localities': len(rows), 'ordinary_municipalities': len(rows) - len(districts),
                        'federative_units': len(states), 'municipalities_with_directory_leads': len(leads),
                        'municipalities_with_legacy_gazette_candidates': len(gazettes),
                        'new_directory_leads': dict(Counter(item[3] for item in seen)),
                        'ordinary_municipalities_without_directory_leads': len(rows) - len(districts | set(leads)),
                        'ordinary_municipalities_without_either_lead': len(rows) - len(districts | set(leads) | gazettes),
                        'directory_leads_by_uf': dict(sorted(Counter(uf for code, uf, _ in rows if code in leads).items())),
                        'verified_new_publishers': 0,
                        'existing_verified_route_records': len(verified_routes)},
            'federal': {'expected_families': STATE_FAMILIES,
                        'existing_source_ids': sorted(sources['federal', None, None])},
            'states': states, 'municipalities': municipalities,
            'verified_route_snapshot': verified_routes,
            'legacy_sources': {source['id']: {key: source[key] for key in ('url', 'kind', 'branch', 'provenance_url')}
                               for source in legacy['sources']}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures', type=Path)
    parser.add_argument('legacy', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    inputs = {name: (args.captures / name).read_bytes() for name in UPSTREAMS}
    routes = json.loads((args.captures / 'verified-routes.json').read_bytes())
    result = build(inputs, json.loads(args.legacy.read_bytes()), routes)
    content = (json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()
    args.output.write_bytes(gzip.compress(content, mtime=0))
    print(json.dumps(result['summary'], ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()

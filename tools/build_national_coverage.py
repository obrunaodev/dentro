"""Build a nationwide seed map from retained official directory exports."""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from build_reference_data import Links, folded

UPSTREAMS = {
    'ibge.json': 'https://servicodados.ibge.gov.br/api/v1/localidades/municipios?orderBy=nome',
    'pr.html': 'https://www.parana.pr.gov.br/Pagina/Sites-das-Prefeituras-e-Camaras-Municipais',
    'alesp.html': 'https://www.al.sp.gov.br/documentacao/links-de-interesse/',
    'ciga.html': 'https://static.dom.sc.gov.br/?r=site%2Fpage&view=entidades',
    'pi.json': 'https://sistemas.tce.pi.gov.br/api/portaldacidadania/prefeituras',
}
RS_DIRECTORY = ('https://iede.rs.gov.br/server/rest/services/SEPLAG/'
                'Sedes_Prefeituras_Municipais/MapServer/0/query'
                '?where=1%3D1&outFields=nm_mun%2Csite&returnGeometry=false&f=json')
OLDER_PNTP = ('pntp-2024.json', 'pntp-2023.json')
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
    if 'rs.json' in inputs:
        capture = json.loads(inputs['rs.json'])
        if capture.get('exceededTransferLimit') or not capture.get('features'):
            raise ValueError('Incomplete Rio Grande do Sul directory')
        for feature in capture['features']:
            fields = feature['attributes']
            url = fields.get('site')
            if isinstance(url, str) and re.fullmatch(r'[a-z0-9.-]+', url, re.I):
                url = 'https://' + url + '/'
            yield 'rs.json', names.get(('RS', folded(fields['nm_mun']))), 'executive', url


def interlegis_rows(raw, municipalities):
    """Map official Senado service referrals to IBGE and retain their page evidence."""
    capture = json.loads(raw)
    root = 'https://sigi.interlegis.leg.br/api/servicos/'
    if capture['url'] != root or sum(page['rows'] for page in capture['pages']) != len(capture['rows']):
        raise ValueError('Incomplete Interlegis capture')
    names = {(uf, folded(name)): code for code, uf, name in municipalities}
    for kind, uf, city, authority, service, url, page_index in capture['rows']:
        if kind != 'CM' or service not in ('LEGBR', 'PM', 'SAPL') or not isinstance(url, str):
            continue
        code = names.get((uf, folded(city)))
        if not code or not 1 <= page_index <= len(capture['pages']):
            continue
        if service == 'LEGBR' and re.fullmatch(r'[a-z0-9.-]+[.]leg[.]br', url, re.I):
            url = 'https://' + url + '/'
        if not public_link(url):
            continue
        page = capture['pages'][page_index - 1]
        if urlsplit(page['url'])._replace(query='').geturl() != root or not re.fullmatch(
                '[a-f0-9]{64}', page['sha256']):
            raise ValueError('Unexpected Interlegis page provenance')
        yield code, dict(url=url, directory='sigi.json', authority=authority, service=service,
                         source_url=page['url'], source_sha256=page['sha256'])


def sigpub_entities(raw, municipalities):
    """Keep only explicit município and Câmara names from the publisher's search roster."""
    capture = json.loads(raw)
    root = 'https://www.diariomunicipal.com.br/'
    if capture['url'] != root:
        raise ValueError('Unexpected SIGPub directory')
    prefixes = {'executive': r'(?:prefeitura(?: municipal)?|municipio) (?:d[aeo] )?',
                'legislative': r'camara(?: municipal)?(?: de vereadores)? (?:d[aeo] )?'}
    names = {(uf, folded(name)): code for code, uf, name in municipalities}
    for publisher in capture['publishers']:
        if 'entities' not in publisher:
            continue
        if (not publisher['url'].startswith(root) or publisher['search'] != publisher['url']+'pesquisar'
                or not re.fullmatch('[a-f0-9]{64}', publisher['sha256'])):
            raise ValueError('Unexpected SIGPub publisher evidence')
        for entity, label in publisher['entities']:
            if not re.fullmatch('[1-9][0-9]*', entity):
                continue
            for branch, prefix in prefixes.items():
                city = re.sub('^'+prefix, '', folded(label), count=1)
                code = names.get((publisher['uf'], city))
                if code and city != folded(label):
                    yield code, dict(branch=branch, provider='sigpub', entity_id=entity, label=label.strip(),
                                     search_url=publisher['search'], roster_sha256=publisher['sha256'])


def pntp_rows(raw, municipalities, directory='pntp.json'):
    """Bind transparency directory referrals to exact IBGE identities."""
    capture = json.loads(raw)
    source = capture['url']
    digest = capture['workbook_sha256']
    if (urlsplit(source).hostname != 'cdn.atricon.org.br' or not source.startswith('https://')
            or not re.fullmatch('[a-f0-9]{64}', digest)):
        raise ValueError('Unexpected PNTP workbook provenance')
    names = {code: folded(name) for code, _, name in municipalities}
    branches = {'Executivo': 'executive', 'Legislativo': 'legislative', 'Judiciário': 'judiciary'}
    for assessment, power, level, authority, uf, entity, code, city, url in capture['rows']:
        branch = branches.get(power)
        if not authority or not public_link(url):
            continue
        if level == 'Municipal' and (branch not in ('executive', 'legislative')
                                     or names.get(code) != folded(city)):
            continue
        yield code, level, branch, dict(url=url.strip(), directory=directory, authority=authority,
                                       source_url=source, source_sha256=digest, assessment_id=assessment,
                                       entity_id=entity, reported_power=power, reported_uf=uf)


def famem_entities(raw, municipalities):
    """Read named Maranhão entities from official gazette edition indexes."""
    capture = json.loads(raw)
    root = 'https://diariooficial.famem.org.br/'
    if capture['url'] != root:
        raise ValueError('Unexpected FAMEM gazette directory')
    names = {folded(name): code for code, uf, name in municipalities if uf == 'MA'}
    unique = set()
    for edition in reversed(capture['editions']):
        if (not edition['url'].startswith('https://painel.siganet.net.br/upload/')
                or not re.fullmatch('[a-f0-9]{64}', edition['sha256'])):
            raise ValueError('Unexpected FAMEM edition capture')
        for line in edition['text'].splitlines():
            match = re.fullmatch(r'(PREFEITURA MUNICIPAL|CÂMARA MUNICIPAL) DE (.+?)\s*\.{5,}\s*([1-9][0-9]*)',
                                 line.strip())
            if not match:
                continue
            code = names.get(folded(match[2]))
            branch = 'executive' if match[1].startswith('PREFEITURA') else 'legislative'
            if code and (code, branch) not in unique:
                unique.add((code, branch))
                yield code, dict(branch=branch, provider='gazette-witness',
                                 label=match[1]+' DE '+match[2].strip(), search_url=root,
                                 edition_url=edition['url'], witness_sha256=edition['sha256'])


def ciga_entities(raw, municipalities):
    """Read publisher-reported entities, retaining native IDs without inferring jurisdiction."""
    def key(name):
        return re.sub(r'[^a-z0-9]+', ' ', folded(name)).strip()

    names = {key(name): code for code, uf, name in municipalities if uf == 'SC'}
    groups = re.findall(r'<h2>(.*?)</h2>\s*<ul class="entidades-publicadoras">(.*?)</ul>',
                        raw.decode(), flags=re.S)
    entities = defaultdict(list)
    seen = set()
    for heading, contents in groups:
        headings = html_links(heading)
        label = headings[0][1] if len(headings) == 1 else heading.strip()
        code = names.get(key(label))
        if not code and label in ('Associações de Municípios', 'Consórcios Municipais'):
            code = label
        if not code:
            raise ValueError('CIGA directory municipality does not match IBGE')
        for href, label in html_links(contents):
            url = urljoin(UPSTREAMS['ciga.html'], href)
            parts = urlsplit(url)
            params = parse_qs(parts.query)
            ids = params.get('codigoEntidade', ())
            if (parts.netloc != urlsplit(UPSTREAMS['ciga.html']).netloc or len(ids) != 1
                    or not ids[0].isdigit() or not label or (code, ids[0]) in seen):
                raise ValueError('Unexpected CIGA publisher identity')
            seen.add((code, ids[0]))
            entities[code].append({'provider_id': ids[0], 'entity': label, 'url': url})
    if not entities:
        raise ValueError('CIGA publisher directory returned no municipality groups')
    return entities


def public_link(value):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value.strip())
        return url.scheme in ('http', 'https') and '.' in (url.hostname or '') and not url.username and not url.password
    except ValueError:
        return False


def municipal_portal_rows(raw, municipalities):
    """Read live portal captures, including official evidence for renamed localities."""
    geography = {code: (uf, name) for code, uf, name in municipalities}
    for code, url, authority, checksum, *extra in json.loads(raw):
        uf, name = geography.get(code, ('', ''))
        row = dict(url=url, directory='municipal-portals.json', authority=authority,
                   source_url=url, source_sha256=checksum)
        if extra:
            evidence, = extra
            observed = folded(evidence['excerpt'])
            witness = urlsplit(evidence['url'])
            alias = evidence['alias']
            if (not alias or not name or folded(name) not in observed or folded(alias) not in observed
                    or witness.scheme != 'https' or not (witness.hostname or '').endswith('.gov.br')
                    or not public_link(evidence['url']) or not re.fullmatch('[a-f0-9]{64}', evidence['sha256'])):
                raise ValueError('Municipality alias lacks official identity evidence')
            row['name_evidence'] = evidence
            name = alias
        city = re.escape(folded(name)) + r'(?!\w)'
        title = re.sub(r'\s+', ' ', re.sub(r'[-–|]', ' ', folded(authority)))
        chamber = re.search(r'\bcamara municipal(?: d[aeo])?\s+' + city, title)
        executive = re.search(
            r'\b(?:prefeitura(?: municipal)?(?: d[aeo])?\s+|municipio de\s+|pm\s*|portal\s*)' + city, title)
        if (not uf or not public_link(url) or urlsplit(url).scheme != 'https'
                or not urlsplit(url).netloc.endswith(f'.{uf.lower()}.gov.br')
                or bool(chamber) == bool(executive)
                or not re.fullmatch('[a-f0-9]{64}', checksum)):
            raise ValueError('Unexpected evidence for a municipal portal')
        yield code, 'legislative' if chamber else 'executive', row


def historical_publisher_rows(raw, municipalities):
    """Retain issuer and original edition evidence for a held publisher route."""
    names = {code: folded(name) for code, _, name in municipalities}
    for row in json.loads(raw):
        name = names.get(row['ibge_id'])
        label = re.fullmatch(r'(prefeitura|camara) municipal de (.+)', folded(row['label']))
        if (not name or not label or label[2] != name
                or any(not public_link(row[key]) or urlsplit(row[key]).scheme != 'https'
                       for key in ('edition_url', 'search_url'))
                or not re.fullmatch('[a-f0-9]{64}', row['edition_sha256'])):
            raise ValueError('Historical publisher witness does not match an official scope')
        yield row['ibge_id'], {**row, 'provider': 'historical-gazette',
                              'branch': 'executive' if label[1] == 'prefeitura' else 'legislative'}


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
    interlegis = set()
    if 'sigi.json' in inputs:
        for code, row in interlegis_rows(inputs['sigi.json'], rows):
            identity = (code, 'legislative', row['url'], 'sigi.json')
            if identity not in seen:
                seen.add(identity)
                leads[code]['legislative'].append(row)
                interlegis.add(code)
    pntp_municipal = set()
    pntp_other = []
    if 'pntp.json' in inputs:
        for code, level, branch, row in pntp_rows(inputs['pntp.json'], rows):
            if level != 'Municipal':
                pntp_other.append(dict(row, jurisdiction=level, reported_ibge=code))
                continue
            identity = (code, branch, row['url'], 'pntp.json')
            if identity not in seen:
                seen.add(identity)
                leads[code][branch].append(row)
                pntp_municipal.add(code)
    for directory in OLDER_PNTP:
        if directory not in inputs:
            continue
        missing_scopes = {(code, branch) for code, _, _ in rows for branch in MUNICIPAL_FAMILIES
                          if not leads.get(code, {}).get(branch)}
        for code, level, branch, row in pntp_rows(inputs[directory], rows, directory):
            if level == 'Municipal' and (code, branch) in missing_scopes and row not in leads[code][branch]:
                leads[code][branch].append(row)
    if 'municipal-portals.json' in inputs:
        for code, branch, row in municipal_portal_rows(inputs['municipal-portals.json'], rows):
            leads[code][branch].append(row)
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
    publisher_groups = ciga_entities(inputs['ciga.html'], rows)
    nonmunicipal = {key: publisher_groups.pop(key) for key in list(publisher_groups) if not key.isdigit()}
    shared = defaultdict(list)
    if 'sigpub.json' in inputs:
        for code, route in sigpub_entities(inputs['sigpub.json'], rows):
            if code not in districts and route not in shared[code]:
                shared[code].append(route)
    if 'famem.json' in inputs:
        for code, route in famem_entities(inputs['famem.json'], rows):
            shared[code].append(route)
    if 'historical-publishers.json' in inputs:
        for code, route in historical_publisher_rows(inputs['historical-publishers.json'], rows):
            shared[code].append(route)
    municipalities = [dict(ibge_id=code, uf=uf, name=name,
                           expected_families=[] if code in districts else MUNICIPAL_FAMILIES,
                           municipal_status='special_locality' if code in districts else 'unresolved',
                           institution_leads=dict(leads.get(code, {})),
                           publisher_reported_entities=publisher_groups.get(code, []),
                           shared_publisher_routes=shared.get(code, []),
                           existing_source_ids=sorted(sources['municipal', uf, code]))
                      for code, uf, name in rows]
    states = [dict(ibge_id=str(row['id']), uf=row['sigla'], name=row['nome'],
                   expected_families=STATE_FAMILIES,
                   existing_source_ids=sorted(sources['state', row['sigla'], None]))
              for row in sorted(legacy['states'], key=lambda row: row['id'])]
    return {'schema_version': 1, 'authority': 'seed_inventory',
            'provenance': {key: {'url': url, 'sha256': sha256(inputs[key]).hexdigest()}
                           for key, url in (UPSTREAMS | ({'sigi.json': 'https://sigi.interlegis.leg.br/api/servicos/'}
                                                if 'sigi.json' in inputs else {})
                                               | ({'sigpub.json':'https://www.diariomunicipal.com.br/'}
                                                 if 'sigpub.json' in inputs else {})
                                               | ({'famem.json':'https://diariooficial.famem.org.br/'}
                                                 if 'famem.json' in inputs else {})
                                               | ({'rs.json': RS_DIRECTORY} if 'rs.json' in inputs else {})
                                               | ({'municipal-portals.json': UPSTREAMS['ibge.json']}
                                                  if 'municipal-portals.json' in inputs else {})
                                               | ({'historical-publishers.json': UPSTREAMS['ibge.json']}
                                                  if 'historical-publishers.json' in inputs else {})
                                               | {name: 'https://pntp.atricon.org.br/dados-abertos/'
                                                  for name in ('pntp.json', *OLDER_PNTP) if name in inputs}).items()},
            'summary': {'statistical_localities': len(rows), 'ordinary_municipalities': len(rows) - len(districts),
                        'federative_units': len(states), 'municipalities_with_directory_leads': len(leads),
                        'municipalities_with_legacy_gazette_candidates': len(gazettes),
                        'new_directory_leads': dict(Counter(item[3] for item in seen)),
                        'ordinary_municipalities_without_directory_leads': len(rows) - len(districts | set(leads)),
                        'ordinary_municipalities_without_either_lead': len(rows) - len(districts | set(leads) | gazettes),
                        'directory_leads_by_uf': dict(sorted(Counter(uf for code, uf, _ in rows if code in leads).items())),
                        'municipalities_with_ciga_publisher_evidence': len(publisher_groups),
                        'ciga_publisher_entity_rows': sum(map(len, publisher_groups.values())),
                        'ordinary_municipalities_without_any_mapped_lead':
                            len(rows) - len(districts | set(leads) | gazettes | set(publisher_groups) | set(shared)),
                        'municipalities_with_sigpub_routes': sum(any(r['provider']=='sigpub' for r in routes)
                                                                  for routes in shared.values()),
                        'sigpub_scope_routes': sum(r['provider']=='sigpub' for routes in shared.values() for r in routes),
                        'municipalities_with_famem_witnesses': sum(any(r['provider']=='gazette-witness' for r in routes)
                                                                 for routes in shared.values()),
                        'verified_new_publishers': 0,
                        'existing_verified_route_records': len(verified_routes),
                        'municipalities_with_interlegis_leads': len(interlegis),
                        'municipalities_with_pntp_leads': len(pntp_municipal),
                        'nonmunicipal_pntp_leads': len(pntp_other)},
            'federal': {'expected_families': STATE_FAMILIES,
                        'existing_source_ids': sorted(sources['federal', None, None])},
            'states': states, 'municipalities': municipalities,
            'verified_route_snapshot': verified_routes,
            'pntp_nonmunicipal_institutions': pntp_other,
            'ciga_other_publisher_entities': nonmunicipal,
            'legacy_sources': {source['id']: {key: source[key] for key in ('url', 'kind', 'branch', 'provenance_url')}
                               for source in legacy['sources']}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures', type=Path)
    parser.add_argument('legacy', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    inputs = {name: (args.captures / name).read_bytes() for name in UPSTREAMS}
    for name in ('sigi.json', 'sigpub.json', 'famem.json', 'rs.json', 'municipal-portals.json', 'historical-publishers.json',
                 'pntp.json', *OLDER_PNTP):
        optional = args.captures / name
        if optional.is_file():
            inputs[name] = optional.read_bytes()
    routes = json.loads((args.captures / 'verified-routes.json').read_bytes())
    result = build(inputs, json.loads(args.legacy.read_bytes()), routes)
    content = (json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()
    args.output.write_bytes(gzip.compress(content, mtime=0))
    print(json.dumps(result['summary'], ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()

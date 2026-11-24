"""Resolve evidence-backed municipal institution candidates for one requested scope."""

from functools import lru_cache
import gzip
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.scope_policy import applicable


INVENTORY = Path(__file__).parents[1] / 'inventory' / 'national-coverage-map.json.gz'
_PRIORITIES = {'PM': 0, 'LEGBR': 2, 'SAPL': 3}
_LIMIT = 16 * 1024 * 1024
_POWERS = {'Executivo': 'executive', 'Legislativo': 'legislative', 'Judiciário': 'judiciary',
           'Ministério Público': 'independent', 'Tribunal de Contas': 'independent',
           'Defensoria Pública': 'independent'}


@lru_cache(maxsize=3)
def _index(path, modified_ns):
    with gzip.open(path, 'rb') as stream:
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise ValueError('Nationwide source inventory exceeds size limit')
    data = json.loads(raw)
    if data['schema_version'] != 1 or data['authority'] != 'seed_inventory':
        raise ValueError('Unsupported nationwide source inventory')
    rows = {row['ibge_id']: row for row in data['municipalities']}
    if len(rows) != len(data['municipalities']):
        raise ValueError('Duplicate nationwide municipality identity')
    return rows, data['provenance'], _national_scopes(data)


def _national_scopes(data):
    states = {row['name']: row['ibge_id'] for row in data.get('states', ())}
    scopes = {}
    for row in data.get('pntp_nonmunicipal_institutions', ()):
        branch = _POWERS.get(row['reported_power'])
        if not branch:
            continue
        if row['jurisdiction'] == 'Federal':
            scope = f'federal:{branch}:-:-'
        elif row['jurisdiction'] in ('Estadual', 'Distrital') and (state := states.get(row['reported_uf'])):
            scope = f'state:{branch}:{state}:-'
        else:
            continue
        scopes.setdefault(scope, []).append(row)
    return scopes


def institution_candidates(scope, inventory=INVENTORY):
    """Return up to four scoped official portal candidates with directory provenance."""
    if not applicable(scope):
        return []
    level, branch, state, city = scope.split(':')
    rows, provenance, national = _index(inventory, inventory.stat().st_mtime_ns)
    if level == 'municipal':
        town = rows.get(city)
        if town is None or not city.startswith(state) or town['municipal_status'] == 'special_locality':
            return []
        default = ('Câmara Municipal de ' if branch == 'legislative' else 'Prefeitura de ') + town['name']
        candidates_for_scope = town['institution_leads'].get(branch, ())
    else:
        default = ''
        candidates_for_scope = national.get(scope, ())
    candidates = {}
    leads = sorted(candidates_for_scope,
                   key=lambda row: (_PRIORITIES.get(row.get('service'), 1), row['url']))
    for lead in leads:
        try:
            url = canonical_url(lead['url'])
        except ValueError:
            continue
        if not urlsplit(url).hostname.endswith(('.gov.br', '.leg.br', '.jus.br', '.mp.br', '.def.br')):
            continue
        directory = provenance[lead['directory']]
        candidates.setdefault(url, {'url': url, 'scope': scope, 'authority': lead.get('authority', default),
                                    'directory_url': lead.get('source_url', directory['url']),
                                    'directory_sha256': lead.get('source_sha256', directory['sha256'])})
    return list(candidates.values())[:4]


def publisher_candidates(scope, inventory=INVENTORY):
    """Look up publisher-reported entity IDs in the exact municipal scope."""
    if not applicable(scope):
        return []
    level, branch, state, city = scope.split(':')
    if level != 'municipal' or not city.startswith(state):
        return []
    rows, _, _ = _index(inventory, inventory.stat().st_mtime_ns)
    town = rows.get(city, {})
    routes = [row for row in town.get('shared_publisher_routes', ())
              if row['branch'] == branch and row['provider'] in ('sigpub', 'gazette-witness')]
    routes.extend(_ciga_candidates(town, branch))
    if town.get('uf') == 'MT':
        from rebuild.listings.source_amm_mt import ROOT

        prefix = 'Prefeitura Municipal de ' if branch == 'executive' else 'Câmara Municipal de '
        routes = routes[:2] + [{'provider': 'amm-mt', 'branch': branch,
                                'label': prefix + town['name'], 'search_url': ROOT}]
    return routes[:3]


def _ciga_candidates(town, branch):
    if not town.get('publisher_reported_entities'):
        return
    names = {'executive': ('prefeitura municipal de ', 'municipio de '),
             'legislative': ('camara municipal de ', 'camara de vereadores de ')}
    labels = {prefix + normalized(town['name']) for prefix in names[branch]}
    for row in town['publisher_reported_entities']:
        parts = urlsplit(row['url'])
        entity = row['provider_id']
        if (normalized(row['entity']) in labels and parts.netloc == 'static.dom.sc.gov.br'
                and parse_qs(parts.query).get('codigoEntidade') == [entity]):
            yield {'provider': 'ciga', 'branch': branch, 'entity_id': entity, 'label': row['entity'],
                   'directory_url': row['url']}

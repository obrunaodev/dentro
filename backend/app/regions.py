"""Validate saved search regions against the official IBGE locality directory."""
import gzip
import io
import json
import re
import threading
import time
import unicodedata
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


SCOPES = ('federal', 'state', 'municipal')
BRANCHES = ('executive', 'legislative', 'judiciary', 'independent')
IBGE_URL = 'https://servicodados.ibge.gov.br/api/v1/localidades'
CACHE_SECONDS = 30 * 86400


class RegionDirectoryError(RuntimeError):
    """Report an unavailable or malformed official locality directory."""


def _valid_directory_rows(items, state_id):
    if not isinstance(items, list) or not items:
        return False
    for row in items:
        if not isinstance(row, dict) or not isinstance(row.get('id'), int) or not isinstance(row.get('nome'), str):
            return False
        if state_id is None:
            if not isinstance(row.get('sigla'), str) or not re.fullmatch('[A-Z]{2}', row['sigla']):
                return False
        elif not str(row['id']).startswith(state_id) or len(str(row['id'])) != 7:
            return False
    return True


def empty_preferences():
    """Return an unconfigured search without imposing one user's regions on others."""
    return {'scopes': [], 'states': [], 'branches': [], 'search_terms': [], 'role_terms': [],
            'configured': False, 'updated_at': None}


def validate_preferences(payload, require_research=False):
    """Validate bounded settings before directory validation or persistence."""
    if not isinstance(payload, dict):
        raise ValueError('Informe uma configuração de regiões válida.')
    scopes, states = payload.get('scopes'), payload.get('states')
    if not isinstance(scopes, list) or not all(isinstance(scope, str) and scope in SCOPES for scope in scopes):
        raise ValueError('Escolha somente as esferas federal, estadual ou municipal.')
    if len(set(scopes)) != len(scopes):
        raise ValueError('As esferas não podem ser repetidas.')
    if not isinstance(states, list) or len(states) > 3:
        raise ValueError('Selecione no máximo três estados.')
    if bool(scopes) != bool(states):
        raise ValueError('Selecione pelo menos uma esfera e um estado.')
    codes = set()
    for state in states:
        if not isinstance(state, dict) or not isinstance(state.get('code'), str) or not re.fullmatch('[A-Z]{2}', state['code']):
            raise ValueError('Informe a sigla de um estado válido.')
        if state['code'] in codes:
            raise ValueError('Os estados não podem ser repetidos.')
        codes.add(state['code'])
        cities = state.get('cities')
        if not isinstance(cities, list) or len(cities) > 3:
            raise ValueError('Selecione no máximo três cidades por estado.')
        ids = [city.get('id') for city in cities if isinstance(city, dict)]
        if len(ids) != len(cities) or any(not isinstance(value, str) or not re.fullmatch(r'\d{7}', value) for value in ids):
            raise ValueError('Informe o código IBGE de cada cidade.')
        if len(set(ids)) != len(ids):
            raise ValueError('As cidades de um estado não podem ser repetidas.')
    if 'municipal' in scopes and not any(state['cities'] for state in states):
        raise ValueError('Selecione uma cidade para pesquisar concursos municipais.')
    branches = payload.get('branches', [])
    if (not isinstance(branches, list) or any(not isinstance(branch, str) or branch not in BRANCHES for branch in branches)
            or len(branches) != len(set(branches))):
        raise ValueError('Escolha poderes válidos, sem repetições.')
    for field in ('search_terms', 'role_terms'):
        terms = payload.get(field, [])
        limit = 500 if field == 'role_terms' else 30
        if (not isinstance(terms, list) or len(terms) > limit
                or any(not isinstance(term, str) or not term.strip() or len(term) > 160 for term in terms)
                or len(set(term.casefold().strip() for term in terms)) != len(terms)):
            raise ValueError(f'Informe até {limit} termos distintos de até 160 caracteres.')
    if require_research and states and not research_configured(payload):
        raise ValueError('Selecione os poderes e informe termos de pesquisa e cargos de interesse.')
    return payload


def research_configured(payload):
    """Require explicit research interests before scheduling user-owned sources."""
    return all(payload.get(field) for field in ('scopes', 'states', 'branches', 'search_terms', 'role_terms'))


class IBGEDirectory:
    """Cache IBGE states and municipalities without maintaining local city lists."""
    def __init__(self, cache_dir):
        self.cache_dir = Path(cache_dir)
        self._lock = threading.RLock()

    def _read(self, key, endpoint, state_id=None):
        with self._lock:
            path = self.cache_dir / (key + '.json')
            cached = None
            try:
                stored = json.loads(path.read_text())
                if isinstance(stored, dict) and _valid_directory_rows(stored.get('items'), state_id) and isinstance(stored.get('fetched_at'), (int, float)):
                    cached = stored
                    if time.time() - stored['fetched_at'] < CACHE_SECONDS:
                        return stored['items']
            except (OSError, ValueError):
                pass
            request = Request(IBGE_URL + endpoint, headers={'Accept': 'application/json', 'User-Agent': 'Dentro/1.0'})
            try:
                with urlopen(request, timeout=20) as response:
                    body = response.read(4 * 1024 * 1024 + 1)
                    encoding = response.headers.get('Content-Encoding', '')
                if encoding == 'gzip':
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
                        body = compressed.read(4 * 1024 * 1024 + 1)
                elif encoding not in ('', 'identity'):
                    raise ValueError('Unsupported directory encoding')
                items = json.loads(body)
                if len(body) > 4 * 1024 * 1024 or not _valid_directory_rows(items, state_id):
                    raise ValueError('Unexpected directory response')
            except (OSError, URLError, ValueError, EOFError) as exc:
                # Verified directory data remains usable during an IBGE outage.
                if cached:
                    return cached['items']
                raise RegionDirectoryError('O diretório do IBGE está indisponível. Tente novamente.') from exc
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps({'fetched_at': time.time(), 'items': items}, ensure_ascii=False))
            temporary.replace(path)
            return items

    def states(self):
        """List the official state codes and names used by saved searches."""
        rows = self._read('states', '/estados?orderBy=nome')
        return [{'id': str(row['id']), 'code': row['sigla'], 'name': row['nome']} for row in rows]

    def cities(self, state_code):
        """List cities belonging to one verified state, including their IBGE IDs."""
        if not isinstance(state_code, str) or not re.fullmatch('[A-Z]{2}', state_code):
            raise ValueError('Informe a sigla de um estado válido.')
        state = next((state for state in self.states() if state['code'] == state_code), None)
        if state is None:
            raise ValueError('Estado não encontrado no diretório do IBGE.')
        rows = self._read('cities-' + state_code, '/estados/' + state['id'] + '/municipios?orderBy=nome', state['id'])
        return [{'id': str(row['id']), 'name': row['nome'], 'state_code': state_code} for row in rows]

    def preferences(self, payload, require_research=True):
        """Resolve submitted IDs to trusted names and reject cities from another state."""
        validate_preferences(payload, require_research=require_research)
        states = {state['code']: state for state in self.states()} if payload['states'] else {}
        selected = []
        for requested in payload['states']:
            state = states.get(requested['code'])
            if state is None:
                raise ValueError('Estado não encontrado no diretório do IBGE.')
            cities = {city['id']: city for city in self.cities(state['code'])} if requested['cities'] else {}
            if any(city['id'] not in cities for city in requested['cities']):
                raise ValueError('Uma cidade informada não pertence ao estado selecionado.')
            selected.append({'code': state['code'], 'name': state['name'], 'cities': [
                {'id': city['id'], 'name': cities[city['id']]['name']} for city in requested['cities']]})
        return {'scopes': [scope for scope in SCOPES if scope in payload['scopes']], 'states': selected,
                'branches': [branch for branch in BRANCHES if branch in payload.get('branches', [])],
                'search_terms': [term.strip() for term in payload.get('search_terms', [])],
                'role_terms': [term.strip() for term in payload.get('role_terms', [])]}


def _normalized(value):
    return ''.join(char for char in unicodedata.normalize('NFKD', value) if not unicodedata.combining(char)).lower()


def _municipal_name_matches(identity, city, state):
    if not isinstance(identity, str) or not isinstance(city.get('name'), str):
        return False
    place = re.escape(_normalized(city['name']))
    identifier = r'\b(?:prefeitura(?: municipal)?|municipio|camara municipal)\s+d[aeo]\s+'
    state_suffix = re.escape(_normalized(state['code']))
    if isinstance(state.get('name'), str):
        state_suffix += '|' + re.escape(_normalized(state['name']))
    return re.search(identifier + place + r'(?:\s*[-,/–(]\s*(?:' + state_suffix + r')\s*\)?)?\s*$',
                     _normalized(identity)) is not None


def region_match(item, preferences):
    """Match official territorial evidence without inferring vacancy locations from an issuer name."""
    if not isinstance(item, dict) or not isinstance(preferences, dict):
        raise ValueError('Concurso e configuração de regiões devem ser objetos.')
    validate_preferences(preferences)
    if not preferences['states']:
        return {'matches': False, 'location_unconfirmed': False}
    details = item.get('details') if isinstance(item.get('details'), dict) else {}
    geography = details.get('geography') if isinstance(details.get('geography'), dict) else {}
    jurisdiction = geography.get('jurisdiction') or item.get('jurisdiction')
    scope = jurisdiction
    if scope not in preferences['scopes']:
        return {'matches': False, 'location_unconfirmed': False}
    region = item.get('region') if isinstance(item.get('region'), dict) else {}
    state_code = geography.get('state') or region.get('state_code') or item.get('state_code')
    municipality_id = geography.get('municipality_id') or region.get('municipality_id') or item.get('municipality_id')
    branch = details.get('branch') or item.get('branch')
    if branch is not None and preferences.get('branches') and branch not in preferences['branches']:
        return {'matches': False, 'location_unconfirmed': False}
    if scope == 'municipal':
        issuer = details.get('issuer') if isinstance(details.get('issuer'), dict) else {}
        identity = issuer.get('name') if isinstance(issuer.get('name'), str) else item.get('institution')
        # State gazettes also publish municipal acts without IBGE IDs; require an exact official issuer name.
        matches = any(state['code'] == state_code and any(city['id'] == str(municipality_id)
                      or municipality_id is None and _municipal_name_matches(identity, city, state)
                      for city in state['cities']) for state in preferences['states'])
        return {'matches': matches, 'location_unconfirmed': False}
    if scope == 'state':
        return {'matches': any(state['code'] == state_code for state in preferences['states']),
                'location_unconfirmed': False}
    if details.get('ingestion_version') == 2:
        from .lifecycle import refresh_lifecycle
        lifecycle = refresh_lifecycle(item)
        current = set(lifecycle['decision']['role_ids'])
        codes = {place['state'] for role in lifecycle['roles'] if role['id'] in current for place in role['workplaces']}
        uncertain = item['status'] == 'authorized' and not codes
        return {'matches': bool(codes.intersection(state['code'] for state in preferences['states'])) or uncertain,
                'location_unconfirmed': uncertain}
    workplaces = item.get('workplaces')
    codes = {place['state_code'] for place in workplaces if isinstance(place, dict) and
             isinstance(place.get('state_code'), str) and re.fullmatch('[A-Z]{2}', place['state_code'])} if isinstance(workplaces, list) else set()
    if isinstance(state_code, str) and re.fullmatch('[A-Z]{2}', state_code):
        codes.add(state_code)
    workplace = item.get('workplace')
    if isinstance(workplace, str):
        codes.update(re.findall(r'(?<![A-Za-z])([A-Z]{2})(?![A-Za-z])', workplace))
        codes.update(state['code'] for state in preferences['states'] if state.get('name') and
                     re.search(r'\b' + re.escape(_normalized(state['name'])) + r'\b', _normalized(workplace)))
    known = bool(codes) or bool(workplace)
    unknown_authorization = not known and (item.get('status') == 'authorized' or
        isinstance(item.get('lifecycle'), dict) and item['lifecycle'].get('stage') == 'authorized')
    return {'matches': bool(codes.intersection(state['code'] for state in preferences['states'])) or unknown_authorization,
            'location_unconfirmed': unknown_authorization}


def matches_regions(item, preferences):
    """Return whether a contest belongs to the user's bounded regional search."""
    return region_match(item, preferences)['matches']

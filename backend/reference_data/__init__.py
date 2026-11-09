"""Load versioned research datasets independently of collector implementations."""
import copy
import json
import re
import os
import time
from functools import lru_cache
from pathlib import Path
from collectors.registry import validate_source, applicable_branch

DATA = Path(__file__).parent


@lru_cache(maxsize=4)
def _read_file(name):
    value = json.loads((DATA / name).read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('schema_version') != 1:
        raise ValueError('Invalid reference dataset: ' + name)
    return value


@lru_cache(maxsize=8)
def _read_database(name, database_url, epoch):
    import psycopg
    with psycopg.connect(database_url) as db:
        row = db.execute('SELECT payload FROM reference_datasets WHERE name=%s', (name,)).fetchone()
    if row is None:
        raise RuntimeError('Reference registry has not been imported')
    return json.loads(row[0])


def _read(name):
    database_url = os.environ.get('DATABASE_URL')
    return (_read_database(name, database_url, int(time.time()) // 60)
            if database_url else _read_file(name))


@lru_cache(maxsize=2)
def _database_states(database_url, epoch):
    import psycopg
    with psycopg.connect(database_url) as db:
        rows = db.execute("SELECT payload FROM registry_territories WHERE kind='state' ORDER BY state").fetchall()
    return [json.loads(row[0]) for row in rows]


def classification_states():
    """Return the sourced IBGE state vocabulary independently of account preferences."""
    database_url = os.environ.get('DATABASE_URL')
    rows = (_database_states(database_url, int(time.time()) // 60) if database_url
            else _read_file('official_sources.json')['states'])
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict)
            or not isinstance(row.get('sigla'), str) or not isinstance(row.get('nome'), str) for row in rows):
        raise ValueError('Invalid reference state vocabulary')
    return [{'code': row['sigla'], 'name': row['nome']} for row in rows]


@lru_cache(maxsize=2)
def _database_municipalities(database_url, epoch):
    import psycopg
    with psycopg.connect(database_url) as db:
        rows = db.execute("SELECT payload FROM registry_territories WHERE kind='municipal' ORDER BY id").fetchall()
    return [json.loads(row[0]) for row in rows]


def classification_municipalities():
    """Return the sourced IBGE municipality identities used to resolve explicit issuer names."""
    database_url = os.environ.get('DATABASE_URL')
    rows = (_database_municipalities(database_url, int(time.time()) // 60) if database_url
            else _read_file('official_sources.json')['municipalities'])
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict)
            or not all(isinstance(row.get(key), str) for key in ('id', 'name', 'state')) for row in rows):
        raise ValueError('Invalid reference municipality vocabulary')
    return rows


def research_terms(repo=None):
    """Return sourced publication queries and literal IT interests without shared mutable state."""
    if repo is not None:
        from app.source_registry import SourceRegistry
        return SourceRegistry(repo).dataset('it_research.json')
    return copy.deepcopy(_read('it_research.json'))


def role_family_pattern(normalize):
    """Read expandable job-table vocabulary without making generic job names IT evidence."""
    families = _read('it_research.json')['policy']['generic_role_families']
    return '(?:' + '|'.join(re.escape(normalize(family)) for family in families) + ')'


def generic_role_terms():
    """Return generic job families that cannot independently prove an IT specialty."""
    return tuple(_read('it_research.json')['policy']['generic_role_families'])


def source_directory(preferences, dataset=None):
    """Resolve researched publishers and explicit gaps for one saved geographic scope."""
    if not isinstance(preferences, dict):
        raise ValueError('Invalid reference scope')
    if dataset is None:
        dataset = _read('official_sources.json')
    states = {state['code'] for state in preferences.get('states', [])}
    cities = {city['id'] for state in preferences.get('states', []) for city in state['cities']}
    scopes, branches = preferences.get('scopes', []), preferences.get('branches', [])
    entries = []
    for entry in dataset['sources']:
        if not applicable_branch(entry['jurisdiction'], entry['branch']):
            continue
        geo = entry['geography']
        if entry['jurisdiction'] not in scopes or (branches and entry['branch'] not in branches):
            continue
        if entry['jurisdiction'] == 'state' and geo['state'] not in states:
            continue
        if entry['jurisdiction'] == 'municipal' and geo['municipality_id'] not in cities:
            continue
        # Federal publishers can list vacancies outside their headquarters or known workplaces.
        if entry['jurisdiction'] != 'federal' and entry.get('workplace_states') and not states.intersection(entry['workplace_states']):
            continue
        item = copy.deepcopy(entry)
        if item['definition'] is not None:
            item['definition'] = validate_source(item['definition'])
        entries.append(item)
    entries.sort(key=lambda item: (item['kind'] != 'gazette', item['definition'] is None, item['label'].casefold()))
    return {'schema_version': 1, 'generated_at': dataset['generated_at'],
            'national_summary': dataset['summary'], 'items': entries,
            'coverage': _coverage(preferences, entries), 'provenance': copy.deepcopy(dataset['provenance'])}


def _coverage(preferences, entries):
    result = []
    for scope in preferences.get('scopes', []):
        territories = ([None] if scope == 'federal' else
                       [state['code'] for state in preferences['states']] if scope == 'state' else
                       [city['id'] for state in preferences['states'] for city in state['cities']])
        for territory in territories:
            for branch in preferences.get('branches', []):
                matched = [item for item in entries if item['jurisdiction'] == scope and item['branch'] == branch
                           and (territory is None or territory in (item['geography']['state'], item['geography']['municipality_id']))]
                status = 'discovered' if matched else 'unresolved'
                if not applicable_branch(scope, branch):
                    status = 'not_applicable'
                result.append({'jurisdiction': scope, 'territory': territory, 'branch': branch,
                               'status': status, 'source_count': len(matched),
                               'verified_collection': False})
    return result

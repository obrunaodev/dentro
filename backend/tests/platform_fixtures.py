import json
from pathlib import Path

from app.bootstrap_registry import import_registry


def seed_registry(repo, directory):
    directory = Path(directory)
    definition = {'label': 'Fixture official journal', 'url': 'https://publisher.example.org/journal',
                  'adapter': 'html', 'jurisdiction': 'state', 'branch': 'executive', 'role': 'gazette',
                  'geography': {'jurisdiction': 'state', 'state': 'AA', 'municipality_id': None},
                  'config': {'include_root': True}, 'enabled': True}
    entry = {'id': 'publisher_fixture', 'label': definition['label'], 'url': definition['url'],
             'jurisdiction': 'state', 'branch': 'executive', 'kind': 'gazette', 'geography': definition['geography'],
             'definition': definition, 'provenance_url': 'https://publisher.example.org/directory',
             'status': 'discovered', 'collection_status': 'unvalidated'}
    profile = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/it_research.json').read_text())
    data = {'schema_version': 1, 'generated_at': '2026-10-31T00:00:00Z', 'summary': {}, 'provenance': [],
            'sources': [entry], 'states': [{'id': 11, 'sigla': 'AA', 'nome': 'Fixture state'}],
            'municipalities': [{'id': '1100001', 'name': 'Fixture city', 'state': 'AA'}]}
    values = {'official_sources.json': data, 'it_research.json': profile,
              'research_manifest.json': {'schema_version': 1},
              'coverage_policy.json': {'schema_version': 1, 'gazette_terms': ['Diário Oficial'],
                                      'verify_after_seconds': 86400, 'failure_after_seconds': 21600, 'max_discovered_links': 10}}
    for name, value in values.items():
        (directory / name).write_text(json.dumps(value))
    import_registry(repo, directory, merge=True)
    return entry


def configure_owner(repo, definition):
    user = repo.create_user('fixture-owner', 'fixture-password')
    repo.set_region_preferences(user, {'scopes': ['state'], 'branches': ['executive'],
        'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}],
        'search_terms': ['concurso público'], 'role_terms': ['Tecnologia da Informação']})
    repo.set_collection_sources(user, [definition])
    return user

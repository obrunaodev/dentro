"""Initialize discovery policy and missing-source targets without replacing operational decisions."""
import json
from pathlib import Path

from collectors.banks import public_url
from .bootstrap_registry import main as bootstrap_registry_main
from .source_registry import SourceRegistry
from .source_validation import VALIDATOR_VERSION


def initialize_discovery(repo, policy_path):
    """Import discovery policy once and derive locality targets from the operational registry."""
    with repo.connection() as db:
        present = db.execute("SELECT 1 FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()
        if not present:
            policy = validate_policy(json.loads(Path(policy_path).read_bytes()))
            db.execute('INSERT INTO reference_datasets VALUES (?,?,?) ON CONFLICT(name) DO NOTHING',
                       ('discovery_policy.json', json.dumps(policy, ensure_ascii=False), 'bootstrap'))
    _upgrade_validation_policy(repo, policy_path)
    _upgrade_institution_policy(repo, policy_path)
    _upgrade_archive_policy(repo, policy_path)
    _upgrade_discovery_controls(repo, policy_path)
    _upgrade_issuer_directory(repo, policy_path)
    policy = SourceRegistry(repo).dataset('discovery_policy.json')
    with repo.connection() as db:
        places = [dict(row) for row in db.execute('SELECT * FROM registry_territories')]
        sources = [json.loads(row['payload']) for row in db.execute("SELECT payload FROM registry_sources WHERE authority_status IN ('seeded','approved')")]
        known = {(item['jurisdiction'], item['branch'], item['geography']['state'], item['geography']['municipality_id'])
                 for item in sources if item['kind'] == 'gazette'}
        rows = [_territory_target(place, branch, known) for place in places
                for branch in policy['territory_branches'][place['kind']]]
        rows.extend(_institution_target(source) for source in sources if source['kind'] == 'institution')
        rows.extend(('directory:' + item['id'], json.dumps({'kind': 'directory', 'directory_id': item['id'],
                        'jurisdiction': item['jurisdiction'], 'state': item.get('state'),
                        'branch': item.get('branch'), 'municipality_id': None}), 'unresolved')
                    for item in policy.get('official_directories', []))
        db.executemany('''INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,?)
            ON CONFLICT(id) DO NOTHING''', rows)
        definition = repo._json_field(db, 'payload', 'definition')
        db.execute(f'''INSERT INTO source_validation_tasks(source_id) SELECT id FROM registry_sources
            WHERE authority_status IN ('pending','approved','seeded') AND {definition} IS NULL
            ON CONFLICT(source_id) DO NOTHING''')
    return {'targets': len(rows)}


def _upgrade_institution_policy(repo, policy_path):
    policy = SourceRegistry(repo).dataset('discovery_policy.json')
    if 'independent' in policy['territory_branches']['state']:
        return
    defaults = validate_policy(json.loads(Path(policy_path).read_bytes()))
    additions = {item['id']: item['institution_patterns'].get('independent') for item in defaults['providers']}
    for provider in policy['providers']:
        pattern = additions.get(provider['id'])
        if pattern is not None:
            provider['institution_patterns']['independent'] = pattern
    if not any('independent' in item['institution_patterns'] for item in policy['providers']):
        return
    policy['territory_branches']['state'].append('independent')
    with repo.connection() as db:
        db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'",
                   (json.dumps(validate_policy(policy), ensure_ascii=False),))


def _upgrade_validation_policy(repo, policy_path):
    with repo.connection() as db:
        row = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()
        policy = json.loads(row['payload'])
        if 'excluded_document_terms' not in policy:
            defaults = json.loads(Path(policy_path).read_bytes())
            policy['excluded_document_terms'] = defaults['excluded_document_terms']
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy, ensure_ascii=False),))
        if 'contest_navigation_terms' not in policy:
            defaults = json.loads(Path(policy_path).read_bytes())
            policy['contest_navigation_terms'] = defaults['contest_navigation_terms']
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy, ensure_ascii=False),))
        version = repo._json_field(db, 'payload', 'protocol_validation', 'validator_version')
        db.execute(f"""UPDATE source_validation_tasks SET next_check_at=0 WHERE source_id IN (
            SELECT id FROM registry_sources WHERE authority_status IN ('pending','approved','seeded')
            AND ({version} IS NULL OR CAST({version} AS INTEGER)<?))""", (VALIDATOR_VERSION,))


def validate_policy(policy):
    """Validate discovery configuration before it can schedule external requests."""
    if not isinstance(policy, dict) or policy.get('schema_version') != 1:
        raise ValueError('Invalid discovery policy')
    directory = policy.get('independent_issuer_directory')
    if directory is not None and (not isinstance(directory, dict) or set(directory) != {'api_root', 'web_root'}
                                  or not all(public_url(directory[key]) for key in directory)):
        raise ValueError('Invalid independent issuer directory')
    limits = {'max_websites': (1, 10), 'max_pages': (1, 20), 'max_depth': (0, 3),
              'max_candidates': (1, 20), 'max_sample_documents': (1, 3),
              'minimum_sample_characters': (1, 10000), 'request_timeout_seconds': (1, 30),
              'request_interval_seconds': (0, 30), 'unresolved_retry_seconds': (60, 2592000),
              'review_retry_seconds': (60, 2592000), 'failure_retry_seconds': (60, 2592000)}
    for key, (minimum, maximum) in limits.items():
        if type(policy.get(key)) is not int or not minimum <= policy[key] <= maximum:
            raise ValueError('Invalid discovery limit: ' + key)
    for key in ('navigation_terms', 'publication_terms'):
        if not isinstance(policy.get(key), list) or not policy[key] or any(not isinstance(term, str) or not term for term in policy[key]):
            raise ValueError('Invalid discovery terms: ' + key)
    if 'contest_navigation_terms' in policy and (not isinstance(policy['contest_navigation_terms'], list)
            or not policy['contest_navigation_terms'] or any(not isinstance(term, str) or not term.strip()
                for term in policy['contest_navigation_terms'])):
        raise ValueError('Invalid contest navigation terms')
    branches = policy.get('territory_branches')
    if not isinstance(branches, dict) or set(branches) != {'municipal', 'state'}:
        raise ValueError('Invalid discovery territory kinds')
    for kind, powers in branches.items():
        if (not isinstance(powers, list) or not powers or not set(powers) <= {'executive', 'legislative', 'judiciary', 'independent'}
                or kind == 'municipal' and not set(powers) <= {'executive', 'legislative'}):
            raise ValueError('Invalid discovery powers')
    if not isinstance(policy.get('providers'), list) or not policy['providers']:
        raise ValueError('Discovery requires a provider')
    for provider in policy['providers']:
        fields = ('id', 'url', 'query', 'results_path', 'website_path', 'entity_path')
        if not isinstance(provider, dict) or any(not isinstance(provider.get(key), str) or not provider[key] for key in fields):
            raise ValueError('Invalid discovery provider fields')
        if not public_url(provider['url']) or not isinstance(provider.get('locality_patterns'), dict) or not isinstance(provider.get('institution_patterns'), dict):
            raise ValueError('Invalid discovery provider configuration')
        if 'minimum_interval_seconds' in provider and (type(provider['minimum_interval_seconds']) is not int
                or not 1 <= provider['minimum_interval_seconds'] <= 86400):
            raise ValueError('Invalid provider interval')
        if 'batch_query' in provider and any(not isinstance(provider.get(key), str) or not provider[key]
                for key in ('batch_query', 'batch_locality_pattern', 'municipality_path')):
            raise ValueError('Incomplete provider batch mapping')
    _validate_directories(policy.get('official_directories', []))
    return policy


def _territory_target(place, branch, known):
    value = json.loads(place['payload'])
    municipal = place['kind'] == 'municipal'
    payload = {'kind': place['kind'], 'jurisdiction': place['kind'], 'branch': branch,
               'state': place['state'], 'municipality_id': place['id'] if municipal else None,
               'label': value['name'] if municipal else value['nome'], 'initial_urls': []}
    scope = (payload['jurisdiction'], branch, payload['state'], payload['municipality_id'])
    return (place['kind'] + ':' + place['id'] + ':' + branch, json.dumps(payload, ensure_ascii=False),
            'source_known' if scope in known else 'unresolved')


def _institution_target(source):
    payload = {'kind': 'institution', 'jurisdiction': source['jurisdiction'], 'branch': source['branch'],
               **source['geography'], 'label': source['label'], 'initial_urls': [source['url']],
               'registry_id': source['id']}
    return ('institution:' + source['id'], json.dumps(payload, ensure_ascii=False), 'unresolved')


def main():
    """Run registry bootstrap followed by additive discovery initialization in the init container."""
    import os
    from .postgres import open_repository
    bootstrap_registry_main()
    repo = open_repository(Path(os.environ.get('DENTRO_DATA_DIR', './data')), os.environ.get('DATABASE_URL'))
    print(json.dumps(initialize_discovery(repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')))
    from .reader_templates import install_reader_templates
    print(json.dumps({'staged_readers': install_reader_templates(repo, Path(__file__).resolve().parents[1] / 'reference_data/reader_templates.json')}))




def _upgrade_archive_policy(repo, policy_path):
    policy = SourceRegistry(repo).dataset('discovery_policy.json')
    if policy.get('archive_discovery_version') == 1:
        return
    defaults = validate_policy(json.loads(Path(policy_path).read_bytes()))
    for key in ('official_directories', 'institution_directory_terms', 'institution_label_pattern', 'institution_host_suffixes'):
        if key in defaults:
            policy[key] = defaults[key]
    policy['navigation_terms'] = list(dict.fromkeys([*policy['navigation_terms'], 'concursos', 'concursos públicos', *defaults.get('institution_directory_terms', [])]))
    for provider in policy['providers']:
        pattern = provider['institution_patterns'].get('independent')
        if isinstance(pattern, str) and 'Tribunal de Contas' not in pattern:
            provider['institution_patterns']['independent'] = pattern.replace(
                'Ministério Público|Defensoria Pública', 'Ministério Público|Defensoria Pública|Tribunal de Contas')
    policy['archive_discovery_version'] = 1
    with repo.connection() as db:
        db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'",
                   (json.dumps(validate_policy(policy), ensure_ascii=False),))




def _upgrade_issuer_directory(repo, policy_path):
    policy = SourceRegistry(repo).dataset('discovery_policy.json')
    if 'independent_issuer_directory' in policy:
        return
    defaults = validate_policy(json.loads(Path(policy_path).read_bytes()))
    if 'independent_issuer_directory' not in defaults:
        return
    policy['independent_issuer_directory'] = defaults['independent_issuer_directory']
    with repo.connection() as db:
        db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'",
                   (json.dumps(validate_policy(policy), ensure_ascii=False),))


def _validate_directories(definitions):
    if not isinstance(definitions, list) or len(definitions) > 100:
        raise ValueError('Invalid institution directory inventory')
    for entry in definitions:
        if (not isinstance(entry, dict) or not isinstance(entry.get('id'), str)
                or not public_url(entry.get('url')) or entry.get('jurisdiction') not in ('federal', 'state', 'municipal')
                or entry.get('entry_tag') not in ('h2', 'h3', 'table', 'article', 'section', 'body')
                or not isinstance(entry.get('host_suffixes'), list) or not entry['host_suffixes']
                or any(not isinstance(suffix, str) or not suffix.startswith('.') for suffix in entry['host_suffixes'])
                or not isinstance(entry.get('exclude_labels'), str)):
            raise ValueError('Invalid official directory reader')
        if entry['jurisdiction'] in ('state', 'municipal') and not isinstance(entry.get('state'), str):
            raise ValueError('State directory requires explicit geography')
        if 'detail_reader' in entry:
            from .institution_inventory import validate_detail_reader
            if entry.get('detail_pages') is not True:
                raise ValueError('Directory detail reader requires detail pages')
            validate_detail_reader(entry['detail_reader'])
        if 'typed_channel' in entry:
            from .ingestion_directory_handoff import validate_typed_channel
            validate_typed_channel(entry['typed_channel'])


def _upgrade_discovery_controls(repo, policy_path):
    policy = SourceRegistry(repo).dataset('discovery_policy.json')
    if policy.get('discovery_controls_version') == 1:
        return
    defaults = validate_policy(json.loads(Path(policy_path).read_bytes()))
    templates = {item['id']: item for item in defaults['providers']}
    for provider in policy['providers']:
        template = templates.get(provider['id'], {})
        for key in ('minimum_interval_seconds', 'batch_query', 'batch_locality_pattern', 'municipality_path'):
            if key in template:
                provider.setdefault(key, template[key])
    known = {item['id'] for item in policy.get('official_directories', [])}
    policy.setdefault('official_directories', []).extend(item for item in defaults.get('official_directories', [])
                                                       if item['id'] not in known and item['jurisdiction'] == 'municipal')
    policy['discovery_controls_version'] = 1
    with repo.connection() as db:
        db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(validate_policy(policy)),))
        kind = repo._json_field(db, 'payload', 'kind')
        db.execute(f"UPDATE discovery_targets SET next_check_at=0 WHERE {kind}='directory'")


if __name__ == '__main__':
    main()

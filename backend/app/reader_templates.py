"""Stage reviewed publishing recipes without replacing operational or human decisions."""
import hashlib
import json
import re
from pathlib import Path

from collectors.banks import public_url
from collectors.registry import validate_source
from collectors.protocols import render
from .source_registry import SourceRegistry


def install_reader_templates(repo, path):
    """Queue real reading tests for versioned recipes; never enable an untested mapping."""
    data = json.loads(Path(path).read_bytes())
    if not isinstance(data, dict) or data.get('schema_version') != 1 or not isinstance(data.get('readers'), list):
        raise ValueError('Invalid reader recipe dataset')
    registry, staged = SourceRegistry(repo), []
    profile = registry.dataset('it_research.json')
    protocols = data.get('protocols', {})
    if not isinstance(protocols, dict):
        raise ValueError('Invalid shared reader protocols')
    for recipe in data['readers']:
        reader = _validate_recipe(recipe, protocols)
        entry = registry.get(recipe['source_id'])
        if (entry is None or entry.get('definition') is not None or entry.get('authority_review')
                or entry['authority_status'] not in ('seeded', 'approved') or entry['url'] != recipe['expected_url']):
            continue
        digest = hashlib.sha256(json.dumps({'recipe': recipe, 'resolved_reader': reader}, sort_keys=True).encode()).hexdigest()
        if entry.get('reader_template_digest') == digest:
            continue
        template = validate_source({**reader, 'label': entry['label'], 'jurisdiction': entry['jurisdiction'],
            'branch': entry['branch'], 'geography': entry['geography'], 'enabled': True})
        entry.update(reader_template=template, reader_template_digest=digest, reader_recipe_evidence=recipe['evidence'],
                     reader_research={'states': [], 'search_terms': profile['search_terms'][:1], 'role_terms': profile['role_terms']})
        registry.revise(entry, entry['revision'], 'stage_reviewed_reader_recipe', entry['next_check_at'])
        with repo.connection() as db:
            db.execute('''INSERT INTO source_validation_tasks(source_id,next_check_at) VALUES (?,0)
                ON CONFLICT(source_id) DO UPDATE SET next_check_at=0''', (entry['id'],))
        staged.append(entry['id'])
    return staged


def _reader_mapping(reader, protocols):
    if not isinstance(reader, dict):
        raise ValueError('Invalid reader mapping')
    if 'protocol' not in reader:
        return reader
    if (set(reader) != {'protocol', 'parameters'} or not isinstance(reader['protocol'], str)
            or reader['protocol'] not in protocols or not isinstance(reader['parameters'], dict)
            or len(reader['parameters']) > 20 or any(not isinstance(value, (str, int)) or isinstance(value, bool)
                for value in reader['parameters'].values())):
        raise ValueError('Invalid shared reader protocol reference')
    return render(protocols[reader['protocol']], reader['parameters'])


def _validate_recipe(recipe, protocols):
    if not isinstance(recipe, dict) or set(recipe) != {'source_id', 'expected_url', 'reader', 'evidence'}:
        raise ValueError('Invalid reader recipe')
    expected = recipe['expected_url']
    if not isinstance(expected, str) or not public_url('https://' + expected[7:] if expected.startswith('http://') else expected):
        raise ValueError('Reader recipe requires a public original URL')
    reader = _reader_mapping(recipe['reader'], protocols)
    if not isinstance(reader, dict) or set(reader) - {'url', 'adapter', 'role', 'allowed_hosts', 'path_prefix', 'config'}:
        raise ValueError('Reader recipe cannot change publisher identity or scope')
    evidence = recipe['evidence']
    if not isinstance(evidence, list) or not evidence or any(not isinstance(item, dict)
            or not public_url(item.get('url')) or not isinstance(item.get('sha256'), str)
            or not re.fullmatch(r'[0-9a-f]{64}', item['sha256']) for item in evidence):
        raise ValueError('Reader recipe requires checksummed public evidence')
    return reader

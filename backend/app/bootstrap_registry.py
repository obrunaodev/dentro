"""Import researched seeds once without replacing worker-managed registry revisions."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .postgres import open_repository
from .source_registry import SourceRegistry, validate_entry


def import_registry(repo, seed_dir, merge=False):
    """Atomically seed an empty registry; explicitly merged seeds never overwrite reviewed rows."""
    with repo.connection() as db:
        exists = db.execute('SELECT 1 FROM registry_imports LIMIT 1').fetchone()
    if exists and not merge:
        return {'imported': False, **SourceRegistry(repo).summary()}
    directory = Path(seed_dir)
    names = ('official_sources.json', 'it_research.json', 'research_manifest.json', 'coverage_policy.json')
    raw = {name: (directory / name).read_bytes() for name in names}
    datasets = {name: json.loads(body) for name, body in raw.items()}
    if any(not isinstance(value, dict) or value.get('schema_version') != 1 for value in datasets.values()):
        raise ValueError('Invalid registry seed schema')
    source_data = datasets['official_sources.json']
    entries = [validate_entry(entry) for entry in source_data['sources']]
    digest = hashlib.sha256(b''.join(raw[name] for name in names)).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with repo.connection() as db:
        db.execute('SELECT pg_advisory_xact_lock(693582912)' if hasattr(db, 'raw') else 'BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM registry_imports WHERE digest=?', (digest,)).fetchone():
            return {'imported': False}
        _import_datasets(db, datasets, now)
        _import_territories(db, source_data)
        for entry in entries:
            geo, payload = entry['geography'], json.dumps(entry, ensure_ascii=False)
            inserted = db.execute('''INSERT INTO registry_sources
                (id,jurisdiction,branch,state,municipality_id,url,payload,updated_at) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO NOTHING RETURNING id''',
                (entry['id'], entry['jurisdiction'], entry['branch'], geo['state'], geo['municipality_id'], entry['url'], payload, now)).fetchone()
            if inserted:
                db.execute('INSERT INTO registry_source_revisions VALUES (?,?,?,?,?)', (entry['id'], 1, payload, 'seed', now))
        db.execute('INSERT INTO registry_imports VALUES (?,?,?)', (digest, now, json.dumps(source_data['summary'])))
    return {'imported': True, **SourceRegistry(repo).summary()}


def _import_datasets(db, datasets, timestamp):
    for name, value in datasets.items():
        if name == 'official_sources.json':
            value = {key: item for key, item in value.items() if key not in ('sources', 'states', 'municipalities')}
        db.execute('INSERT INTO reference_datasets VALUES (?,?,?) ON CONFLICT(name) DO NOTHING',
                   (name, json.dumps(value, ensure_ascii=False), timestamp))


def _import_territories(db, source_data):
    rows = []
    for state in source_data['states']:
        rows.append((str(state['id']), 'state', state['sigla'], json.dumps(state, ensure_ascii=False)))
    for city in source_data['municipalities']:
        if not isinstance(city['id'], str) or len(city['id']) != 7 or not isinstance(city['name'], str):
            raise ValueError('Invalid municipality seed')
        rows.append((city['id'], 'municipal', city['state'], json.dumps(city, ensure_ascii=False)))
    db.executemany('INSERT INTO registry_territories VALUES (?,?,?,?) ON CONFLICT(id) DO NOTHING', rows)


def main():
    """Bootstrap the bare-metal registry as a one-shot container before starting workers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed-dir', type=Path, default=Path(__file__).resolve().parents[1] / 'reference_data')
    parser.add_argument('--merge-seed', action='store_true')
    args = parser.parse_args()
    repo = open_repository(Path(os.environ.get('DENTRO_DATA_DIR', './data')), os.environ.get('DATABASE_URL'))
    print(json.dumps(import_registry(repo, args.seed_dir, merge=args.merge_seed)))


if __name__ == '__main__':
    main()

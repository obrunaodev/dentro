"""Copy only validated C1 IBGE labels/provenance into the VPS preference replica."""
import argparse
import json
from pathlib import Path
import sys

from .router import connect


def load_snapshot(path):
    """Re-run C1's full source-cohort checks before trusting any preference label."""
    if not isinstance(path, Path) or path.stat().st_size > 24 * 1024 * 1024:
        raise ValueError('Invalid bounded C1 snapshot file')
    geography = Path(__file__).resolve().parents[1] / 'geography'
    sys.path.insert(0, str(geography))
    from normalize import normalize
    value = normalize(json.loads(path.read_text()), (geography / 'classifications.json').read_bytes())
    return value


def import_labels(connection, normalized):
    """Atomically replace sourced labels without deleting existing selected identities."""
    if type(normalized) is not dict or not {'nodes', 'snapshot_digest', 'last_retrieved_at'}.issubset(normalized):
        raise ValueError('Validated C1 snapshot required')
    nodes = [node for node in normalized['nodes'] if node['level'] in ('uf', 'locality')]
    connection.execute('SELECT pg_advisory_xact_lock(1313011)')
    old = connection.execute('SELECT geography_id,snapshot_digest,source_checked_at FROM dentro_app_preference_geography').fetchall()
    if set(row[0] for row in old) - {node['geography_id'] for node in nodes}:
        raise ValueError('Source omitted previously known preference identities')
    if any(row[1] != normalized['snapshot_digest'] and row[2] >= normalized['last_retrieved_at'] for row in old):
        raise ValueError('Stale preference geography revision')
    for node in nodes:
        parent = node['parent_id'] if node['level'] == 'locality' else None
        source = 'https://servicodados.ibge.gov.br/api/v1/localidades/' + ('estados' if node['level'] == 'uf' else 'municipios')
        connection.execute('''INSERT INTO dentro_app_preference_geography
            (geography_id,level,ibge_code,name,abbreviation,kind,parent_id,snapshot_digest,source_checked_at,source_url)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(geography_id) DO UPDATE SET name=EXCLUDED.name,abbreviation=EXCLUDED.abbreviation,
            kind=EXCLUDED.kind,parent_id=EXCLUDED.parent_id,snapshot_digest=EXCLUDED.snapshot_digest,
            source_checked_at=EXCLUDED.source_checked_at,source_url=EXCLUDED.source_url''',
            (node['geography_id'], node['level'], node['ibge_code'], node['name'], node['abbreviation'],
             node['kind'], parent, normalized['snapshot_digest'], normalized['last_retrieved_at'], source))
    return len(nodes)


def main():
    """Import one explicitly supplied operator-trusted C1 capture with no iaia credential."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    args = parser.parse_args()
    normalized = load_snapshot(args.snapshot)
    with connect() as connection:
        count = import_labels(connection, normalized)
    print(f'PASS: {count} sourced preference labels imported; snapshot={normalized["snapshot_digest"]}')


if __name__ == '__main__':
    main()

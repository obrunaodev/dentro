"""Normalize archived geography using saved account data without publisher defaults."""
import argparse
import json
import os
import re
import unicodedata
from pathlib import Path

from .postgres import open_repository
from .snapshot import export_snapshot


def _fold(value):
    return ''.join(character for character in unicodedata.normalize('NFKD', value.casefold())
                   if not unicodedata.combining(character))


def archived_geography(item, preferences):
    """Resolve an old regional shorthand only when saved user geography proves one match."""
    scope = item.get('jurisdiction')
    if scope in ('federal', 'state', 'municipal'):
        return None
    if not isinstance(scope, str):
        return None
    possibilities = []
    for preference in preferences:
        for state in preference['states']:
            if _fold(scope) in (_fold(state['code']), _fold(state['name'])):
                possibilities.append({'jurisdiction': 'state', 'state': state['code'], 'municipality_id': None})
            for city in state['cities']:
                initials = ''.join(part[0] for part in re.findall(r'\w+', _fold(city['name'])))
                if _fold(scope) in (_fold(city['name']), initials):
                    possibilities.append({'jurisdiction': 'municipal', 'state': state['code'],
                                          'municipality_id': city['id']})
    unique = {json.dumps(value, sort_keys=True): value for value in possibilities}
    return next(iter(unique.values())) if len(unique) == 1 else None


def migrate_archived_geography(repo):
    """Preserve catalog identities and history while normalizing proven legacy scope values."""
    counts = {'updated_records': 0, 'updated_versions': 0, 'unresolved_records': 0}
    with repo.connection() as db:
        preferences = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM user_region_preferences')]
        for table, key, counter in (('opportunities', 'id', 'updated_records'),
                                    ('opportunity_versions', 'id', 'updated_versions')):
            rows = db.execute('SELECT ' + key + ',payload FROM ' + table).fetchall()
            for row in rows:
                item = json.loads(row['payload'])
                geography = archived_geography(item, preferences)
                if geography is None:
                    if table == 'opportunities' and item.get('jurisdiction') not in ('federal', 'state', 'municipal'):
                        counts['unresolved_records'] += 1
                    continue
                item['jurisdiction'] = geography['jurisdiction']
                item['details'] = {**(item.get('details') or {}), 'geography': geography}
                db.execute('UPDATE ' + table + ' SET payload=? WHERE ' + key + '=?',
                           (json.dumps(item, ensure_ascii=False), row[key]))
                counts[counter] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    root = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    repo = open_repository(root, os.environ.get('DATABASE_URL'))
    counts = migrate_archived_geography(repo)
    export_snapshot(repo, os.environ.get('DENTRO_PUBLIC_SNAPSHOT', str(root / 'public' / 'catalog.json')))
    print(json.dumps(counts))


if __name__ == '__main__':
    main()

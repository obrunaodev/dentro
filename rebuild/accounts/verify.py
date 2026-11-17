"""Verify repeatable private migrations, sourced labels and actual HTTP/PG behavior."""
import argparse
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'rebuild/catalog'))

from .import_geography import import_labels, load_snapshot
from .router import connect
from rebuild.migrations.migrate import apply, load_migrations


def main():
    """Run all F1 acceptance checks on an explicitly provisioned isolated VPS PG16."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    args = parser.parse_args()
    migrations = load_migrations(ROOT / 'rebuild/migrations/app')
    normalized = load_snapshot(args.snapshot)
    with connect() as connection:
        count = apply(connection, 'app', migrations)
        assert apply(connection, 'app', migrations) == 0
        print(f'PASS: private migrations applied={count}; identical second application=0', flush=True)
        imported = import_labels(connection, normalized)
        before = connection.execute('SELECT * FROM dentro_app_preference_geography ORDER BY geography_id').fetchall()
        import_labels(connection, normalized)
        after = connection.execute('SELECT * FROM dentro_app_preference_geography ORDER BY geography_id').fetchall()
        assert before == after
        print(f'PASS: {imported} sourced preference labels; identical replay preserves every row', flush=True)
        print('PASS: C1 snapshot SHA-256 ' + normalized['snapshot_digest'], flush=True)
    suite = unittest.defaultTestLoader.loadTestsFromNames(['rebuild.accounts.test_validation', 'rebuild.accounts.test_runtime'])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())

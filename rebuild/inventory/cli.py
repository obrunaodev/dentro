"""Stream the read-only inventory to standard output as UTF-8 JSON lines."""
import argparse
import json
import sys
import psycopg
from rebuild.inventory.report import records
from rebuild.institutions.sync import connect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('report', 'summary'))
    parser.add_argument('--page-size', type=int, default=200, choices=range(1, 201), metavar='1..200')
    args = parser.parse_args()
    try:
        with connect() as conn:
            for row in records(conn, args.action, args.page_size):
                print(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, psycopg.Error) as error:
        print(f'Inventory failed: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

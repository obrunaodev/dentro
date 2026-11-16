"""Run a finite listing slice, resuming only after committed complete pages."""
import argparse
import json
from pathlib import Path
import time
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.institutions.sync import connect
from rebuild.institutions.source import decode
from rebuild.listings.protocol import fetch_page
from rebuild.listings.store import open_scan, snapshot, commit_page


def run(connection, source_key, listing_key, inputs, *, max_pages=10, seconds=60, fetcher=fetch_page, route_generation=None):
    """Fetch outside transactions and advance only after atomic complete-page commit."""
    if type(max_pages) is not int or not 1 <= max_pages <= 366 or type(seconds) is not int or not 1 <= seconds <= 150:
        raise ValueError('Bounded page and time budgets required')
    if not callable(fetcher):
        raise ValueError('Source fetch boundary required')
    scan_id = open_scan(connection, source_key, listing_key, inputs, route_generation=route_generation)
    deadline, receipts = time.monotonic() + seconds, []
    for _ in range(max_pages):
        stored, page, terminal = snapshot(connection, scan_id)
        if terminal or time.monotonic() >= deadline:
            break
        raw = fetcher(stored, page, deadline)
        if time.monotonic() > deadline:
            raise TimeoutError('Listing run deadline exceeded; cursor unchanged for fetched page')
        receipts.append(commit_page(connection, scan_id, page, raw))
    _, page, terminal = snapshot(connection, scan_id)
    return {'scan_id': scan_id, 'next_page': page, 'terminal': terminal, 'pages': receipts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path, nargs='?')
    parser.add_argument('--active-route', action='store_true', help='Use the stored independently verified route')
    parser.add_argument('--source', required=True)
    parser.add_argument('--listing', required=True)
    parser.add_argument('--max-pages', type=int, default=10)
    parser.add_argument('--replay-directory', type=Path, help='Read page-N.json source bytes instead of HTTP')
    args = parser.parse_args()
    if args.active_route == (args.inputs is not None):
        parser.error('Choose an input file or --active-route')
    inputs = decode(args.inputs.read_bytes()) if args.inputs else None
    fetcher = fetch_page
    if args.replay_directory is not None:
        def replay(inputs, page, deadline):
            path = args.replay_directory / f'page-{page}.json'
            if not path.is_file() or not 0 < path.stat().st_size <= 3 * 1024 * 1024:
                raise ValueError('Missing or oversized replay source body')
            return path.read_bytes()
        fetcher = replay
    with connect() as connection:
        generation = None
        if args.active_route:
            from rebuild.listings.routes import current
            generation, _, inputs = current(connection, args.source, args.listing)
            if inputs is None:
                raise ValueError('Listing route revoked')
        print(json.dumps(run(connection, args.source, args.listing, inputs,
                             max_pages=args.max_pages, fetcher=fetcher, route_generation=generation)))


if __name__ == '__main__':
    main()

"""Plan or explicitly convert bounded observation storage without deleting original identities."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))

from app.observation_storage_migration import (
    MAX_BATCHES, MAX_BYTES, MAX_ROWS, MAX_SECONDS, commit_turn, create_plan, migration_status, prepare_turn,
)
from app.postgres import Connection, require_database_url, row_factory
from app.observation_storage_conversion import (
    commit_conversion, conversion_status, prepare_conversion, start_conversion,
)
from app.observation_storage_reverse import (
    READER_CAPABILITY, commit_reverse, prepare_reverse, reverse_status, start_reverse,
)


class MigrationRepository:
    """Connect to an explicitly selected PostgreSQL database without applying startup migrations."""
    def __init__(self, database_url):
        self.database_url = require_database_url(database_url)

    @contextmanager
    def connection(self):
        import psycopg
        db = psycopg.connect(self.database_url, row_factory=row_factory, connect_timeout=5)
        try:
            with db:
                yield Connection(db)
        finally:
            db.close()


def run_plan(repo, args):
    """Run at most twenty bounded planning turns, without converting observations."""
    if type(args.batches) is not int or not 1 <= args.batches <= MAX_BATCHES:
        raise ValueError('Planning batch limit must be between 1 and 20')
    cursor, turns = args.cursor, []
    deadline = time.monotonic() + MAX_SECONDS
    for _ in range(args.batches):
        remaining = deadline - time.monotonic() - 5
        if remaining <= 0:
            break
        turn = prepare_turn(repo, args.migration_id, args.candidate, args.source, args.policy, cursor, remaining)
        if args.dry_run:
            turns.append({'cursor': cursor, 'would_advance_to': turn.cursor, 'input_bytes': turn.input_bytes,
                'outcomes': [{'id': receipt['identity']['id'], 'outcome': outcome,
                              'code': receipt['code'], 'reason': receipt['reason']} for outcome, receipt, _ in turn.items]})
            break
        report = commit_turn(repo, turn)
        turns.append(report)
        cursor = turn.cursor
        if not turn.items:
            break
    return {'dry_run': args.dry_run, 'turns': turns, **migration_status(repo, args.migration_id,
        args.candidate, args.source, args.policy, cursor, args.issues_after)}


def _expired(signum, frame):
    raise TimeoutError('Observation migration reached its 120-second invocation budget; committed turns remain resumable')


def run_conversion(repo, args):
    """Execute at most twenty bounded conversion turns while retaining durable race budgets."""
    if type(args.batches) is not int or not 1 <= args.batches <= MAX_BATCHES:
        raise ValueError('Conversion batch limit must be between 1 and 20')
    cursor, turns = args.cursor, []
    deadline = time.monotonic() + MAX_SECONDS
    for _ in range(args.batches):
        remaining = deadline - time.monotonic() - 5
        if remaining <= 0:
            break
        turn = prepare_conversion(repo, args.migration_id, args.candidate, args.source, args.policy, cursor, remaining)
        report = commit_conversion(repo, turn)
        turns.append(report); cursor = report['cursor']
        if not turn.items:
            break
    return {'turns': turns, **conversion_status(repo, args.migration_id, args.candidate,
        args.source, args.policy, cursor, args.issues_after)}


def run_reverse(repo, args):
    """Run at most twenty reverse turns without resetting persisted rollback attempts."""
    if type(args.batches) is not int or not 1 <= args.batches <= MAX_BATCHES:
        raise ValueError('Rollback batch limit must be between 1 and 20')
    cursor, turns = args.cursor, []
    deadline = time.monotonic() + MAX_SECONDS
    for _ in range(args.batches):
        remaining = deadline - time.monotonic() - 5
        if remaining <= 0:
            break
        turn = prepare_reverse(repo, args.migration_id, args.candidate, args.source, args.policy, cursor, remaining)
        report = commit_reverse(repo, turn)
        turns.append(report)
        cursor = report['cursor']
        if not turn.items:
            break
    return {'turns': turns, **reverse_status(repo, args.migration_id, args.candidate,
        args.source, args.policy, cursor, args.issues_after)}


def main():
    """Require explicit candidate/source identities and retain completed work on a bounded stop."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database-url', default=os.environ.get('DATABASE_URL'))
    parser.add_argument('--candidate', required=True, help='Identity of the verified isolated candidate')
    parser.add_argument('--source', required=True, help='Identity of the retained original source receipt')
    actions = parser.add_subparsers(dest='action', required=True)
    start = actions.add_parser('start')
    start.add_argument('--rows', type=int, default=MAX_ROWS)
    start.add_argument('--bytes', type=int, default=MAX_BYTES)
    for name in ('plan', 'status', 'convert-start', 'convert', 'conversion-status', 'reverse-start', 'reverse', 'reverse-status'):
        action = actions.add_parser(name)
        action.add_argument('--migration-id', required=True)
        action.add_argument('--policy', required=True)
        action.add_argument('--cursor', type=int, required=name in ('plan', 'convert', 'reverse'))
        action.add_argument('--issues-after', type=int, default=0)
        if name == 'plan':
            action.add_argument('--batches', type=int, default=1)
            action.add_argument('--dry-run', action='store_true')
        elif name in ('convert', 'reverse'):
            action.add_argument('--batches', type=int, default=1)
        elif name == 'convert-start':
            action.add_argument('--attempts', type=int, default=3)
        elif name == 'reverse-start':
            action.add_argument('--attempts', type=int, default=3)
            action.add_argument('--control-revision', type=int, required=True)
            action.add_argument('--actor', required=True)
            action.add_argument('--receipt-json', required=True)
            action.add_argument('--reader-capability', default=READER_CAPABILITY)
    args = parser.parse_args()
    signal.signal(signal.SIGALRM, _expired)
    signal.alarm(MAX_SECONDS)
    try:
        repo = MigrationRepository(args.database_url)
        if args.action == 'start':
            result = create_plan(repo, args.candidate, args.source, args.rows, args.bytes)
        elif args.action == 'plan':
            result = run_plan(repo, args)
        elif args.action == 'convert-start':
            result = start_conversion(repo, args.migration_id, args.candidate, args.source, args.policy, args.attempts)
            result.pop('updated_at')
        elif args.action == 'convert':
            result = run_conversion(repo, args)
        elif args.action == 'conversion-status':
            result = conversion_status(repo, args.migration_id, args.candidate, args.source,
                                       args.policy, args.cursor, args.issues_after)
        elif args.action == 'reverse-start':
            result = start_reverse(repo, args.migration_id, args.candidate, args.source, args.policy,
                args.control_revision, args.actor, json.loads(args.receipt_json), args.attempts, args.reader_capability)
        elif args.action == 'reverse':
            result = run_reverse(repo, args)
        elif args.action == 'reverse-status':
            result = reverse_status(repo, args.migration_id, args.candidate, args.source,
                                    args.policy, args.cursor, args.issues_after)
        else:
            result = migration_status(repo, args.migration_id, args.candidate, args.source,
                                      args.policy, args.cursor, args.issues_after)
        print(json.dumps(result, sort_keys=True))
    finally:
        signal.alarm(0)


if __name__ == '__main__':
    main()

"""Bounded owner maintenance commands; previews never create migration authority."""
from contextlib import contextmanager
import json
import sys

from .ingestion_retirement import retire_jobs
from .ingestion_retirement_inputs import retirement_input
from .ingestion_retirement_selection import SUPPORTED_KINDS
from .ingestion_routes import RouteChanged
from .ingestion_storage import identifier, IngestionContention
from .postgres import PostgresRepository, require_database_url, schema_contract


COMMANDS = ('retirement-preview', 'retirement-status', 'retire-jobs')


class MaintenanceRepository(PostgresRepository):
    """Open only an existing matching schema, checking inside every maintenance transaction."""
    def __init__(self, database_url, readonly=False):
        self.database_url = require_database_url(database_url)
        self.readonly = readonly

    @contextmanager
    def connection(self):
        with super().connection() as db:
            if self.readonly:
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            db.execute("SET LOCAL lock_timeout='1000ms'")
            db.execute("SET LOCAL statement_timeout='15000ms'")
            # The normal constructor takes the exclusive form of this same lock.
            db.execute('SELECT pg_advisory_xact_lock_shared(693582911)')
            contract = schema_contract()
            exists = db.execute("SELECT to_regclass('application_schema_state') AS fingerprint_table, to_regclass('ingestion_schema_versions') AS version_table").fetchone()
            if any(value is None for value in exists.values()):
                raise ValueError('Schema mismatch: run the separately reviewed schema upgrade before retirement')
            fingerprint = db.execute('SELECT fingerprint FROM application_schema_state WHERE id=1').fetchone()
            versions = [row[0] for row in db.execute('SELECT version FROM ingestion_schema_versions ORDER BY version')]
            if fingerprint is None or fingerprint[0] != contract['fingerprint'] or versions != contract['versions']:
                raise ValueError('Schema mismatch: use matching release code and a separately reviewed schema upgrade')
            yield db


def configure_commands(commands):
    """Add verified retirement inputs without retaining the historical reason-only cancellation path."""
    for name in COMMANDS:
        command = commands.add_parser(name)
        command.add_argument('--migration-id', required=True, help='Raw stable name; omit the stored jobs: prefix')
        command.add_argument('--registration-id', required=name != 'retire-jobs')
        command.add_argument('--batch-size', type=int, default=100)
        command.add_argument('--continuity', action='append', default=[], metavar='CANDIDATE=OBLIGATION')
        if name == 'retire-jobs':
            command.add_argument('--reason', required=True)
            command.add_argument('--resume', action='store_true', help='Require an existing proof-bound plan')


def _inputs(args):
    if not args.registration_id:
        raise ValueError('Reason-only retirement is disabled: provide --registration-id from P06 and --continuity CANDIDATE=OBLIGATION from P07; preview with retirement-preview first')
    identifier(args.registration_id); identifier(args.migration_id)
    if args.migration_id.startswith('jobs:'):
        raise ValueError('Use the raw --migration-id, without the stored jobs: prefix')
    identifier('jobs:' + args.migration_id)
    if not 1 <= args.batch_size <= 1000 or len(args.continuity) > 1000:
        raise ValueError('Batch size must be 1..1000; supply at most 1000 continuity entries')
    proofs = {}
    for item in args.continuity:
        candidate, separator, obligation = item.rpartition('=')
        if not separator:
            raise ValueError('Use --continuity CANDIDATE=OBLIGATION with registered P07 IDs')
        identifier(candidate); identifier(obligation)
        if candidate in proofs:
            raise ValueError('Supply each continuity candidate once')
        proofs[candidate] = obligation
    return proofs


def _retirement_status(repo, migration_id, registration_id, proofs, limit, require_plan=False):
    """Read authenticated membership and saved outcomes without assessing or staging proofs."""
    registered, members = retirement_input(repo, registration_id)
    if not set(proofs) <= {member['candidate_id'] for member in members}:
        raise ValueError('Continuity candidate absent from registered selection')
    key = 'jobs:' + migration_id
    with repo.connection() as db:
        binding = db.execute('SELECT manifest_id FROM ingestion_retirement_bindings WHERE migration_id=?', (key,)).fetchone()
        if binding is not None and binding[0] != registered['id']:
            raise ValueError('Migration belongs to a different registered selection')
        if binding is None and db.execute('SELECT 1 FROM ingestion_migrations WHERE id=?', (key,)).fetchone():
            raise ValueError('Historical broad plan cannot resume; use a new verified migration ID')
        if require_plan and binding is None:
            raise ValueError('No proof-bound plan exists; use retire-jobs without --resume for its first bounded batch')
        rows = [dict(row) for row in db.execute('SELECT candidate_id,outcome FROM ingestion_retirement_members WHERE migration_id=? ORDER BY candidate_id', (key,))]
    outcomes = {row['candidate_id']: row['outcome'] for row in rows}
    pending = [member['candidate_id'] for member in members if outcomes.get(member['candidate_id'], 'pending') == 'pending']
    deferred = [row['candidate_id'] for row in rows if row['outcome'] == 'deferred']
    retired = sum(row['outcome'] == 'retired' for row in rows)
    return {'mode': 'backend-maintenance-status', 'migration_name': migration_id, 'migration_id': key,
            'registration_id': registration_id, 'writes': 0, 'proofs_revalidated': False,
            'totals': {'selected': len(members), 'examined': len(members) - len(pending),
                       'replaced': retired, 'retired': retired, 'pending': len(pending), 'deferred': len(deferred),
                       'excluded': None, 'failed': 0}, 'exclusion_supported': False,
            'unknown_kinds': sorted({member['kind'] for member in members if member['kind'] not in SUPPORTED_KINDS}),
            'next_candidate_ids': (pending if pending else [key for key in deferred if key in proofs])[:limit],
            'deferred_ids': deferred, 'scan_complete': not pending, 'complete': not pending and not deferred}


def run_command(args, database_url):
    """Execute one bounded batch or return a sanitized failure without printing database diagnostics."""
    import psycopg
    try:
        proofs = _inputs(args)
        reader = MaintenanceRepository(database_url, readonly=True)
        status = _retirement_status(reader, args.migration_id, args.registration_id, proofs, args.batch_size,
                                   require_plan=args.command == 'retirement-status' or getattr(args, 'resume', False))
        if args.command != 'retire-jobs':
            return {**status, 'mode': args.command}
        result = retire_jobs(MaintenanceRepository(database_url), args.migration_id, args.reason,
                             args.batch_size, registration_id=args.registration_id, continuity_ids=proofs)
        # Read only after the committed batch; another invocation can resume the same ID after interruption.
        status = _retirement_status(reader, args.migration_id, args.registration_id, proofs, args.batch_size, True)
        status.pop('writes')
        status.pop('proofs_revalidated')
        return {**status, 'mode': 'retire-jobs', 'batch_committed': True, 'batch_examined': len(result['processed']),
                'processed': result['processed'], 'proof_checks_enforced': True}
    except (ValueError, PermissionError, RouteChanged, IngestionContention) as error:
        failure = {'mode': args.command, 'status': 'failed', 'failed': 1, 'error': str(error)}
    except (psycopg.Error, OSError):
        failure = {'mode': args.command, 'status': 'failed', 'failed': 1,
                   'error': 'Database or manifest access failed; no credentials or document content are shown. Retry the same migration ID after checking access and schema.'}
    print(json.dumps(failure), file=sys.stderr)
    raise SystemExit(2)

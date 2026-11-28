"""Advance signed PDF acquisition, extraction and role facts in bounded daily slices."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from rebuild.evidence.storage import StorageError
from rebuild.listings.dossier_extraction import Worker
from rebuild.listings.dossier_original_archive import advance as archive_original
from rebuild.listings.dossier_role_workplaces import ExtractionPending, reconcile
from rebuild.listings.dossier_signed_documents import NonPdfSignedDocument, enroll


_TABLE = 'public.dentro_iaia_signed_dossier_daily'
_LOCK = (174648508, 3)


def _next(connection):
    # Generations are immutable inputs. The daily ledger tracks retries independently of organizer resolution.
    connection.execute(f"""INSERT INTO {_TABLE} (contest_id,generation)
        SELECT q.contest_id,q.generation FROM public.dentro_iaia_dossier_queue q
        JOIN public.dentro_iaia_official_act_snapshot s
            ON (s.contest_id,s.revision)=(q.contest_id,q.act_revision)
        WHERE EXISTS (
            SELECT 1 FROM jsonb_array_elements(s.snapshot->'acts') act
            WHERE lower(act->'identity'->>'kind')='edital'
              AND act->>'lifecycle' IN ('edital_published','registration_open','registration_closed'))
          AND NOT EXISTS (SELECT 1 FROM {_TABLE} j WHERE (j.contest_id,j.generation)=(q.contest_id,q.generation))
        ORDER BY q.contest_id LIMIT 8 ON CONFLICT DO NOTHING""")
    return connection.execute(f"""SELECT j.contest_id,j.generation,j.state,j.attempts
        FROM {_TABLE} j JOIN public.dentro_iaia_dossier_queue q USING (contest_id,generation)
        WHERE j.state IN ('pending','extracting') AND j.next_attempt<=clock_timestamp()
        ORDER BY j.next_attempt,j.contest_id LIMIT 1""").fetchone()


def _save(connection, job, state, *, issue=None, charge=False, delay_seconds=20):
    connection.execute(f"""UPDATE {_TABLE} SET state=%s,issue=%s,attempts=attempts+%s,
        next_attempt=clock_timestamp()+%s*interval '1 second'
        WHERE (contest_id,generation)=(%s,%s)""", (state, issue, int(charge), delay_seconds, *job[:2]))


def _advance(connection, job, storage, artifacts, retained=()):
    contest, generation, state, attempts = job
    if state == 'pending':
        if attempts == 4:
            _save(connection, job, 'held', issue='Acquisition attempt budget exhausted')
            return 'held'
        delay = 300 * (attempts + 1)
        _save(connection, job, 'pending', charge=True, delay_seconds=delay)
        try:
            with TemporaryDirectory(dir=artifacts) as work:
                list(enroll(connection, contest, storage, Path(work), generation_expected=generation, retained=retained))
        except (OSError, ValueError, StorageError) as error:
            state = 'held' if isinstance(error, NonPdfSignedDocument) or attempts == 3 else 'pending'
            _save(connection, job, state, issue=str(error)[:240], delay_seconds=delay)
            return state
        _save(connection, job, 'extracting')
        return 'extracting'
    try:
        outcome = reconcile(connection, contest, apply=True, generation_expected=generation,
                            municipal_input=(storage, artifacts))
    except ExtractionPending as error:
        _save(connection, job, 'extracting', issue=str(error)[:240])
        return 'extracting'
    except (OSError, ValueError, StorageError) as error:
        _save(connection, job, 'held', issue=str(error)[:240])
        return 'held'
    publication = outcome['publication']
    state = 'complete' if publication['status'] in ('queued', 'replayed') else 'held'
    _save(connection, job, state, issue=publication.get('reason'))
    return state


def tick(connection, worker, storage, artifacts, *, retained=()):
    """Run one ingestion step and one bounded CPU batch under a shared daily worker lock."""
    if not connection.execute('SELECT pg_try_advisory_lock(%s,%s)', _LOCK).fetchone()[0]:
        return {'state':'busy'}
    try:
        job = _next(connection)
        state = _advance(connection, job, storage, artifacts, retained) if job else 'idle'
        archive = archive_original(connection, storage, artifacts, retained)
        cpu = worker.run(connection, limit=30, seconds=60)
        return {'state':state, 'cpu':cpu, 'original':archive, **({'contest':str(job[0]), 'generation':job[1]} if job else {})}
    finally:
        connection.execute('SELECT pg_advisory_unlock(%s,%s)', _LOCK)


def main():
    """Run one daily slice or poll using the existing iaia credentials."""
    from rebuild.listings.runner import configured_public_storage
    from rebuild.institutions.sync import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', required=True, type=Path)
    parser.add_argument('--retained', type=Path, action='append', default=[],
                        help='Content-addressed official captures available on this host')
    parser.add_argument('--interval', type=int, choices=range(10, 301), metavar='10–300')
    args = parser.parse_args()
    args.artifacts.mkdir(parents=True, exist_ok=True)
    storage = configured_public_storage()
    worker = Worker(storage)
    try:
        while True:
            with connect() as connection:
                print(json.dumps(tick(connection, worker, storage, args.artifacts, retained=args.retained)), flush=True)
            if args.interval is None:
                return
            sleep(args.interval)
    finally:
        worker.close()


if __name__ == '__main__':
    main()

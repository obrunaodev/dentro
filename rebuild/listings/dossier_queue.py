"""Enroll exact official approvals and lease work by canonical contest."""

from typing import NamedTuple
from uuid import UUID, uuid4

from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_edition_store as intake


class Job(NamedTuple):
    """Immutable lease coordinates and the evidence generation claimed by the worker."""

    contest_id: UUID
    generation: int
    act_revision: int | None
    candidate_id: str | None
    edition_digest: str | None
    attempts: int
    token: UUID


_RESET = """generation=q.generation+1, attempts=0, next_attempt=clock_timestamp(),
    lease=NULL, leased_until=NULL, state='pending', issue=NULL, attempt_report=NULL"""
_SAVE_GENERATION = """RETURNING contest_id,generation,act_revision,candidate_id,edition_digest)
    INSERT INTO public.dentro_iaia_dossier_evidence_generation
      (contest_id,generation,act_revision,candidate_id,edition_digest)
    SELECT contest_id,generation,act_revision,candidate_id,edition_digest FROM changed"""


def enroll_act(connection, contest, revision):
    """Enroll an accepted act snapshot and fence any worker holding an earlier revision."""
    connection.execute(f'''WITH changed AS (INSERT INTO public.dentro_iaia_dossier_queue AS q (contest_id,act_revision)
        VALUES (%s,%s) ON CONFLICT (contest_id) DO UPDATE SET act_revision=excluded.act_revision,{_RESET}
        WHERE q.act_revision IS NULL OR q.act_revision<excluded.act_revision {_SAVE_GENERATION}''', (contest,revision))


def edition_digest(work):
    """Bind processing to the approval, original manifest, source locator and acquisition receipt."""
    return digest(canonical([work[field] for field in ('id','receipt','candidate','manifest','approval')]))


def enroll_edition(connection, contest, work, *, primary=False):
    """Add the accepted full edition under the already allocated contest identity."""
    # The signed full-edition outbox takes precedence over equivalent or recovered aliases.
    connection.execute(f'''WITH changed AS (INSERT INTO public.dentro_iaia_dossier_queue AS q (contest_id,candidate_id,edition_digest)
        VALUES (%s,%s,%s) ON CONFLICT (contest_id) DO UPDATE
        SET candidate_id=excluded.candidate_id,edition_digest=excluded.edition_digest,{_RESET}
        WHERE q.candidate_id IS NULL OR (%s AND q.candidate_id<>excluded.candidate_id) {_SAVE_GENERATION}''',
        (contest,work['id'],edition_digest(work),primary))


def claim(connection, *, contest_id=None):
    """Spend one attempt before releasing the lease to perform out-of-transaction work."""
    token = uuid4()
    predicate = ' AND contest_id=%s' if contest_id is not None else ''
    params = (contest_id,) if contest_id is not None else ()
    with connection.transaction():
        connection.execute(f'''UPDATE public.dentro_iaia_dossier_queue SET state='partial',
            issue='dossier_attempt_budget_exhausted',lease=NULL,leased_until=NULL
            WHERE contest_id=(SELECT contest_id FROM public.dentro_iaia_dossier_queue
              WHERE state='pending' AND attempts=3 AND leased_until<=clock_timestamp(){predicate}
              ORDER BY leased_until,contest_id LIMIT 1 FOR UPDATE SKIP LOCKED)''', params)
        row = connection.execute(f'''UPDATE public.dentro_iaia_dossier_queue SET
            lease=%s,leased_until=clock_timestamp()+interval '5 minutes',attempts=attempts+1
            WHERE contest_id=(SELECT contest_id FROM public.dentro_iaia_dossier_queue
              WHERE state='pending' AND attempts<3 AND next_attempt<=clock_timestamp()
                AND (lease IS NULL OR leased_until<=clock_timestamp()){predicate}
              ORDER BY next_attempt,contest_id LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING contest_id,generation,act_revision,candidate_id,edition_digest,attempts,lease''',
            (token,*params)).fetchone()
    return Job(*row) if row else None


def edition_matches_act(connection, job, work):
    """Reject an older full edition when accepted republication replaces its official source."""
    if job.act_revision is None:
        return True
    snapshot, = connection.execute('''SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s AND revision=%s''', (job.contest_id,job.act_revision)).fetchone()
    manifest, candidate = work['manifest'], work['candidate']
    if 'evidence' in manifest:
        document = manifest['evidence']['document_digest']
    else:
        document = manifest['document_digest']
    return all(act['source']['url']==candidate['gazette_url'] and act['source']['document_digest']==document
               for act in snapshot['acts'] if act['identity']['kind']=='edital'
               and 'corrects_dou_locator' in act['facts'])


def active_edition(connection, identity):
    """Lock the still-current acquisition and exact accepted evidence before writing a dossier receipt."""
    row = connection.execute(f"SELECT {intake._READ} FROM public.dentro_iaia_daily_edition_intake WHERE candidate_id=%s AND state IN ('queued','existing') AND conflict_at IS NULL", (identity,)).fetchone()
    if row is None:
        return None
    work = dict(zip(intake._FIELDS,row,strict=True))
    try:
        intake.checkpoint_locked(connection, work)
    except ValueError:
        return None
    # Reconciliation may already hold the intake row while waiting for its checkpoint.
    active = connection.execute(f'''SELECT {intake._READ} FROM public.dentro_iaia_daily_edition_intake
        WHERE candidate_id=%s AND conflict_at IS NULL FOR SHARE NOWAIT''', (identity,)).fetchone()
    return work if row == active else None

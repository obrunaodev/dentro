"""Make gazette indexing share the same durable physical CPU pool as concurso extraction."""

from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject, wait_subject
from .ingestion_gazette import _index_context, advance_edition
from .ingestion_storage import identity, transaction
from .job_queue import Acknowledged


def index_edition_cpu(repo, job):
    """Admit one finite gazette batch before reserving inspection budget or starting tools."""
    with transaction(repo) as db:
        row, payload = _index_context(db, job)
    reference = identity({'resource': row['resource_key'], 'partition': row['partition_key']})
    subject_payload = {'index_id': row['id'], 'generation': payload['generation']}
    subject = ready_subject(repo, 'gazette', reference, subject_payload, payload['source_id'], wake_dependency=True)
    preview = payload['edition_date'] is None
    pinned = {'digest': payload['document']['sha256'], 'policy': payload['native_policy_version'],
              'first': payload['cursor'], 'count': 1 if preview else payload['processing_policy']['native_pages']}
    # An undated edition may resume past page one; it is still a one-page inspection with a 30s deadline.
    stage = 'preview' if preview and pinned['first'] == 1 else 'inspection' if preview else 'native'
    try:
        turn = admit_turn(repo, job, subject, stage, pinned)
    except Exception:
        wait_subject(repo, subject, subject_payload, 'execution_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    from .ingestion_gazette_execution import GazetteExecution
    execution,outcome=None,None

    try:
        execution=GazetteExecution(repo,job,turn,pinned,
            'annex_start_pattern' in payload['definition']['config'].get('act_boundary',{}),stage)
        outcome = advance_edition(repo, job, native_reader=execution.read_native, metadata_reader=execution.read_metadata)
        return outcome
    finally:
        disposition = ('waiting' if outcome is None or outcome.outcome == 'retry' else 'failed' if outcome.outcome == 'blocked'
                       else 'finished' if outcome.outcome in ('complete', 'partial') else 'ready')
        reason = ('execution_requires_revalidation' if outcome is None else 'edition_retry_budget_exhausted'
                  if disposition == 'failed' else 'edition_retry_delay' if outcome.outcome == 'retry' else None)
        if execution is not None and execution.receipt is not None:
            finish_turn(repo, turn, disposition, reason)
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, reason)

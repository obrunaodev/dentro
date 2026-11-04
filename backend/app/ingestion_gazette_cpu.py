"""Make gazette indexing share the same durable physical CPU pool as concurso extraction."""
import json
import sys

from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_gazette import _index_context, advance_edition
from .ingestion_pdf import _page_result
from .ingestion_storage import identity, transaction
from .job_queue import Acknowledged
from .pdf_text import ExtractionError


def index_edition_cpu(repo, job):
    """Admit one finite gazette batch before reserving inspection budget or starting tools."""
    with transaction(repo) as db:
        row, payload = _index_context(db, job)
    reference = identity({'resource': row['resource_key'], 'partition': row['partition_key']})
    subject = ready_subject(repo, 'gazette', reference,
        {'index_id': row['id'], 'generation': payload['generation']}, payload['source_id'], wake_dependency=True)
    preview = payload['edition_date'] is None
    pinned = {'digest': payload['document']['sha256'], 'policy': payload['native_policy_version'],
              'first': payload['cursor'], 'count': 1 if preview else payload['processing_policy']['native_pages']}
    # An undated edition may resume past page one; it is still a one-page inspection with a 30s deadline.
    stage = 'preview' if preview and pinned['first'] == 1 else 'inspection' if preview else 'native'
    turn = admit_turn(repo, job, subject, stage, pinned)
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, outcome = None, None

    def read_batch(path, first, count, timeout):
        nonlocal receipt
        if first < pinned['first'] or first + count > pinned['first'] + pinned['count']:
            raise ExtractionError('Gazette extraction exceeds its admitted page range')
        result = run_controlled_process(repo, job, turn,
            [sys.executable, '-m', 'app.ingestion_cpu', path, 'native' if stage == 'inspection' else stage, str(first), str(count)])
        receipt = result['receipt']
        try:
            packets = [json.loads(line) for line in result['output'].splitlines(keepends=True) if line.endswith('\n')]
        except (ValueError, UnicodeError) as error:
            raise ExtractionError('Gazette CPU turn returned invalid packets') from error
        batch = _page_result(packets, not result['complete'])
        if packets[0]['first_page'] != first or len(batch['pages']) > count:
            raise ExtractionError('Gazette CPU turn returned another page batch')
        return batch

    try:
        outcome = advance_edition(repo, job, native_reader=read_batch)
        return outcome
    finally:
        disposition = 'finished' if outcome is not None and outcome.outcome in ('complete', 'partial') else 'ready'
        if receipt is not None:
            finish_turn(repo, turn, disposition)
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition)

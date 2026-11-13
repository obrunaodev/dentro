"""Wait for real, bounded CPU extraction before constructing reader validation fixtures."""
import time

from app.document_quality import POLICY_VERSION
from app.ingestion_extraction import reconcile_pdf


def _native_state(repo, digest, total):
    with repo.connection() as db:
        pages = {row['page'] for row in db.execute('''SELECT page FROM document_page_versions
            WHERE digest=? AND stage='native' AND policy_version=?''', (digest, POLICY_VERSION))}
        metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                              (digest, POLICY_VERSION)).fetchone()
        jobs = [dict(row) for row in db.execute('''SELECT state,attempts,last_error,available_at
            FROM worker_jobs WHERE kind='ingestion_reconcile' ORDER BY id LIMIT 32''')]
    return {'missing': sorted(set(range(1, total + 1)) - pages),
            'physical_total': metadata['total_pages'] if metadata is not None else None, 'jobs': jobs}


def extract_native_fixture(repo, queue, digest, total, *, max_wait=20, max_turns=32):
    """Require all native fixture pages; temporary queue emptiness is not completion."""
    if (not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest)
            or type(total) is not int or not 1 <= total <= 10000
            or type(max_wait) not in (int, float) or not 0 < max_wait <= 60
            or type(max_turns) is not int or not 1 <= max_turns <= 128):
        raise ValueError('Invalid native fixture extraction bounds')
    deadline, turns = time.monotonic() + max_wait, 0
    while True:
        state = _native_state(repo, digest, total)
        if state['physical_total'] == total and not state['missing']:
            return
        if time.monotonic() >= deadline or turns >= max_turns:
            raise AssertionError(f'Native fixture extraction exceeded its bounds: {state}')
        if not any(job['state'] in ('queued', 'running') for job in state['jobs']):
            raise AssertionError(f'Native fixture has no runnable continuation: {state}')
        job = queue.claim(['ingestion_reconcile'])
        if job is None:
            time.sleep(min(.05, max(0, deadline - time.monotonic())))
            continue
        reconcile_pdf(repo, job)
        turns += 1

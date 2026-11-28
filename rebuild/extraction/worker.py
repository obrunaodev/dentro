"""Run bounded native page extraction outside database locks and persist ordinary failures."""
from contextlib import ExitStack
import time

from rebuild.evidence.store import read_body
from rebuild.evidence.storage import StorageError
from rebuild.native.adapter import SECONDS, extract_page, open_document
from rebuild.extraction.checkpoint import cached_candidate, commit_page
from rebuild.extraction.queue import claim_page, fail_page, LeaseLost, StaleWork

CLAIM_WINDOW_SECONDS=90


def _process(connection, claim, produce):
    try:
        candidate = cached_candidate(connection,claim)
        cache_hit = candidate is not None
        if candidate is None:
            candidate = produce(claim)
        result = commit_page(connection,claim,candidate)
    except LeaseLost:
        return {'status':'stale_lease','page':claim['page']}
    except StaleWork as error:
        changed = fail_page(connection,claim,error,blocked=True)
        return {'status':'blocked' if changed else 'stale_lease','page':claim['page']}
    except (OSError,ValueError,StorageError) as error:
        changed = fail_page(connection,claim,error)
        return {'status':'failed' if changed else 'stale_lease','page':claim['page'],'reason':str(error)[:500]}
    return {'status':'checkpointed','cache_hit':cache_hit,**result}


def work_one(connection, storage, run_id, *, page=None, seconds=60, extractor=extract_page):
    """Process one claimed page or cached candidate; never convert an error into evidence."""
    if not callable(extractor):
        raise ValueError('Native tool I/O boundary required')
    claim = claim_page(connection,run_id,page=page,seconds=seconds)
    if claim is None:
        return {'status':'idle'}

    def produce(claim):
        raw = read_body(connection,storage,claim['context']['content_digest'])
        return extractor(raw,claim['page'])

    return _process(connection,claim,produce)


def work_batch(connection, storage, run_id, *, max_pages=10):
    """Reuse one source body within a finite batch of separately leased page checkpoints."""
    if type(max_pages) is not int or not 1<=max_pages<=100:
        raise ValueError('At most 100 native pages per batch')
    results=[]
    document=None
    claim_until=time.monotonic()+CLAIM_WINDOW_SECONDS
    with ExitStack() as resources:
        def produce(claim):
            nonlocal document
            checksum=claim['context']['content_digest']
            if document is None:
                raw=read_body(connection,storage,checksum)
                # Keep storage time outside the standard Poppler allowance.
                deadline=time.monotonic()+SECONDS
                document=resources.enter_context(open_document(raw,deadline=deadline))
            else:
                deadline=time.monotonic()+SECONDS
            if document.document_sha256!=checksum:
                raise StaleWork('Staged PDF differs from the claimed source body')
            return document.extract(claim['page'],deadline=deadline)

        for _ in range(max_pages):
            if time.monotonic()>=claim_until:
                break
            claim=claim_page(connection,run_id)
            if claim is None:
                results.append({'status':'idle'})
                break
            result=_process(connection,claim,produce)
            results.append(result)
            if document is None and result['status']=='failed':
                break
    return results

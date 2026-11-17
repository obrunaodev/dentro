"""Run one bounded native page outside database locks and persist ordinary failures."""
from rebuild.evidence.store import read_body
from rebuild.evidence.storage import StorageError
from rebuild.native.adapter import extract_page, NativeExtractionError
from .checkpoint import cached_candidate, commit_page
from .queue import claim_page, fail_page, LeaseLost, StaleWork


def work_one(connection, storage, run_id, *, page=None, seconds=60, extractor=extract_page):
    """Process one claimed page or cached candidate; never convert an error into evidence."""
    if not callable(extractor):
        raise ValueError('Native tool I/O boundary required')
    claim = claim_page(connection,run_id,page=page,seconds=seconds)
    if claim is None:
        return {'status':'idle'}
    try:
        candidate = cached_candidate(connection,claim)
        cache_hit = candidate is not None
        if candidate is None:
            raw = read_body(connection,storage,claim['context']['content_digest'])
            candidate = extractor(raw,claim['page'])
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

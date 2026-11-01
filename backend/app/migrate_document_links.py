"""Consolidate legacy URL jobs without deleting their evidence or operational history."""
import argparse
import json
import os
import time
from functools import lru_cache
from pathlib import Path

from collectors.documents import eligible_followup
from .collection import configured_targets
from .linked_resources import register_link
from .postgres import open_repository


def consolidate_links(repo, apply=False):
    """Preview or retire legacy jobs after preserving every eligible publication relationship."""
    if type(apply) is not bool:
        raise ValueError('Invalid migration mode')
    sources = {source['id'] for source in configured_targets(repo)}
    with repo.connection() as db:
        rows = db.execute("SELECT id,payload FROM worker_jobs WHERE kind='document_links' AND state IN ('queued','running') AND job_key LIKE ?",
                          ('documentlink:%',)).fetchall()
    counts = {'legacy_jobs': len(rows), 'eligible_origins': 0, 'excluded_jobs': 0, 'fetches_queued': 0}

    @lru_cache(maxsize=32)
    def observation(observation_id):
        return repo.observation(observation_id)

    for start in range(0, len(rows), 100):
        with repo.connection() as db:
            _consolidate_batch(repo, db, rows[start:start + 100], sources, observation, apply, counts)
    return counts


def _consolidate_batch(repo, db, rows, sources, observation, apply, counts):
    for row in rows:
        payload = json.loads(row['payload'])
        origin = observation(payload['observation_id'])
        parent = next((doc for doc in origin.get('documents', [])
                       if doc['url'] == payload['discovered_from']), None) if origin else None
        link = next((item for item in [*parent.get('linked_documents', []), *parent.get('related_pages', [])]
                     if item['url'] == payload['url']), None) if parent else None
        allowed = (payload['source_id'] in sources and parent is not None
                   and parent.get('status') == 'extracted' and parent.get('relationship') != 'unassociated'
                   and (parent.get('media_type') != 'application/pdf' or parent.get('validation_policy'))
                   and eligible_followup(payload['source_id'], parent['url'], payload['url'],
                                         link.get('label', '') if link else '', origin))
        counts['eligible_origins' if allowed else 'excluded_jobs'] += 1
        if not apply:
            continue
        if allowed:
            counts['fetches_queued'] += register_link(repo, payload['source_id'], origin,
                payload['discovered_from'], payload['url'], transaction=db)
        reason = 'Consolidated into shared URL resource' if allowed else 'Excluded by current source, date or concurso relevance rules'
        db.execute("""UPDATE worker_jobs SET state='cancelled',last_error=?,lease_token=NULL,
                lease_until=NULL,updated_at=? WHERE id=? AND state IN ('queued','running')""",
            (reason, int(time.time()), row['id']))


def main():
    """Run with download workers stopped when applying the legacy queue migration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    repo = open_repository(Path(os.environ.get('DENTRO_DATA_DIR', './data')), os.environ.get('DATABASE_URL'))
    print(json.dumps(consolidate_links(repo, args.apply)), flush=True)


if __name__ == '__main__':
    main()

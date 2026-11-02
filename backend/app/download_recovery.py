"""Consolidate legacy URL queues without deleting files, observations or source evidence."""
import argparse
import json
import os
import time
from pathlib import Path

from .postgres import open_repository


def consolidate_downloads(repo, apply=False):
    """Merge legacy download work during a stopped-worker maintenance window on PostgreSQL."""
    if type(apply) is not bool:
        raise ValueError('Invalid recovery mode')
    with repo.connection() as db:
        if not hasattr(db, 'raw'):
            raise ValueError('Download recovery requires PostgreSQL')
        summary = dict(db.execute('''SELECT COUNT(*) resources,COUNT(DISTINCT url) urls
                                    FROM linked_resources''').fetchone())
        if not apply:
            return summary
        running = db.execute("""SELECT COUNT(*) n FROM worker_jobs WHERE state='running'
            AND kind IN ('document_links','document_link_attach','document_links_scan')""").fetchone()['n']
        if running:
            raise RuntimeError('Stop download and link workers and resolve their leases before recovery')
        db.execute('''CREATE TEMP TABLE resource_merge ON COMMIT DROP AS
            SELECT resource_key,MIN(resource_key) OVER (PARTITION BY url) AS canonical FROM linked_resources''')
        db.execute('CREATE INDEX ON resource_merge(resource_key)')
        db.execute('''WITH donors AS (SELECT DISTINCT ON (r.url) m.canonical,r.document,r.checked_at
            FROM linked_resources r JOIN resource_merge m USING(resource_key) WHERE r.document IS NOT NULL
            ORDER BY r.url,r.checked_at DESC,r.resource_key)
            UPDATE linked_resources r SET document=d.document,checked_at=d.checked_at
            FROM donors d WHERE r.resource_key=d.canonical AND (r.document IS NULL OR r.checked_at<d.checked_at)''')
        summary['origins_moved'] = db.execute('''UPDATE linked_resource_origins o SET resource_key=m.canonical
            FROM resource_merge m WHERE o.resource_key=m.resource_key AND m.resource_key<>m.canonical''').rowcount
        summary['attachments_updated'] = db.execute('''UPDATE worker_jobs w SET
            payload=jsonb_set(w.payload::jsonb,'{resource_key}',to_jsonb(m.canonical))::text
            FROM resource_merge m WHERE w.kind='document_link_attach' AND w.state IN ('queued','dead')
            AND w.payload::jsonb->>'resource_key'=m.resource_key AND m.resource_key<>m.canonical''').rowcount
        now = int(time.time())
        # Preserve a representative publication context; attachment checks still run independently.
        db.execute('''WITH pending AS (SELECT DISTINCT ON (m.canonical) m.canonical,w.*
            FROM worker_jobs w JOIN resource_merge m ON w.payload::jsonb->>'resource_key'=m.resource_key
            WHERE w.kind='document_links' AND w.state='queued' ORDER BY m.canonical,w.created_at,w.id)
            INSERT INTO worker_jobs(id,job_key,kind,payload,state,priority,available_at,max_attempts,created_at,updated_at)
            SELECT md5('shared:'||canonical),'documenturl:'||canonical,'document_links',
            jsonb_set(payload::jsonb,'{resource_key}',to_jsonb(canonical))::text,'queued',priority,available_at,
            max_attempts,created_at,? FROM pending
            ON CONFLICT(job_key) DO UPDATE SET payload=excluded.payload,state='queued',attempts=0,
            available_at=excluded.available_at,updated_at=excluded.updated_at,last_error=NULL
            WHERE worker_jobs.state IN ('succeeded','cancelled')''', (now,))
        summary['duplicate_fetches_cancelled'] = db.execute('''UPDATE worker_jobs w SET state='cancelled',
            last_error='Shared URL download supersedes duplicate source fetch',updated_at=?
            FROM resource_merge m WHERE w.kind='document_links' AND w.state='queued'
            AND w.payload::jsonb->>'resource_key'=m.resource_key AND m.resource_key<>m.canonical''', (now,)).rowcount
        return summary


def main():
    """Print a dry run unless explicitly invoked with --apply after workers stop."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    repo = open_repository(Path(os.environ.get('DENTRO_DATA_DIR', './data')), os.environ['DATABASE_URL'])
    print(json.dumps(consolidate_downloads(repo, args.apply)))


if __name__ == '__main__':
    main()

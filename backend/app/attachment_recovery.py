"""Retire duplicate attachment work while retaining every publication origin and file."""
import time


def consolidate_attachments(repo, apply=False):
    """Keep one queued attachment per origin/resource during a stopped-producer maintenance window."""
    if type(apply) is not bool:
        raise ValueError('Invalid attachment recovery mode')
    with repo.connection() as db:
        if not hasattr(db, 'raw'):
            db.execute('BEGIN IMMEDIATE')
        origin = repo._json_field(db, 'payload', 'origin_key')
        resource = repo._json_field(db, 'payload', 'resource_key')
        candidates = f"""SELECT id,ROW_NUMBER() OVER (
            PARTITION BY {origin},{resource} ORDER BY available_at,id) position
            FROM worker_jobs WHERE state='queued'
            AND kind IN ('contest_attach','document_link_attach')
            AND {origin} IS NOT NULL AND {resource} IS NOT NULL"""
        duplicates = db.execute(f'SELECT COUNT(*) n FROM ({candidates}) ranked WHERE position>1').fetchone()['n']
        if not apply:
            return {'duplicate_jobs': duplicates}
        if db.execute("""SELECT 1 FROM worker_jobs WHERE state='running'
                AND kind IN ('contest_attach','document_link_attach') LIMIT 1""").fetchone():
            raise RuntimeError('Stop attachment workers and resolve their leases before recovery')
        # Attachment payloads resolve the latest shared resource at execution, so timestamp
        # duplicates do not represent independent content versions or different evidence.
        changed = db.execute(f"""UPDATE worker_jobs SET state='cancelled',updated_at=?,
            last_error='Superseded by queued attachment for the same publication origin and resource'
            WHERE state='queued' AND id IN (SELECT id FROM ({candidates}) ranked WHERE position>1)""",
            (int(time.time()),)).rowcount
        return {'duplicate_jobs': duplicates, 'cancelled_jobs': changed}

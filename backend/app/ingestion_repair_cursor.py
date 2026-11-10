"""Checkpoint bounded recovery scans independently of whether individual records can run."""
import time

from .ingestion_storage import transaction


def association_repair_batch(repo, sources, limit):
    """Rotate through dirty selected associations, including those currently blocked by evidence."""
    if not isinstance(sources, list) or not sources or any(not isinstance(value, str) or not value for value in sources):
        raise ValueError('Association repair requires selected source identifiers')
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid association repair batch')
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('associations','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='associations'" + suffix).fetchone()['cursor']
        source = repo._json_field(db, 'c.desired_input', 'source_id')
        sql = '''SELECT c.id,c.desired_input,j.state AS job_state FROM contest_resources c
            LEFT JOIN worker_jobs j ON j.job_key='contest_resource:' || c.id
            WHERE c.id>? AND (c.state IN ('ready','running') OR c.state='waiting' AND c.reason IN ('waiting_page_validation','waiting_agent_verification')) AND c.desired_generation>c.applied_generation
            AND (j.state IS NULL OR j.state IN ('succeeded','cancelled','dead')) AND ''' + source + ' IN (' + ','.join('?' for _ in sources) + ') ORDER BY c.id LIMIT ?'
        rows = db.execute(sql, (cursor, *sources, limit)).fetchall()
        if not rows and cursor:
            rows = db.execute(sql, ('', *sources, limit)).fetchall()
        # Advance even past invalid proofs; otherwise the same blocked prefix hides later work forever.
        next_cursor = rows[-1]['id'] if rows else ''
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='associations'",
                   (next_cursor, int(time.time())))
    return rows

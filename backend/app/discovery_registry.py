"""Persist unresolved research targets and the evidence from each discovery attempt."""
import json
import time
import uuid
from contextlib import nullcontext

from .job_queue import verify_lease


class DiscoveryRegistry:
    """Schedule locality and institution research independently of account subscriptions."""
    def __init__(self, repo):
        self.repo = repo

    def get(self, target_id):
        """Read one target, including its last attempt and evidence references."""
        if not isinstance(target_id, str) or not target_id:
            raise ValueError('Invalid discovery target')
        with self.repo.connection() as db:
            row = db.execute('SELECT * FROM discovery_targets WHERE id=?', (target_id,)).fetchone()
        return {**dict(row), 'payload': json.loads(row['payload']),
                'result': json.loads(row['result']) if row['result'] else None} if row else None

    def due(self, now, limit=100):
        """Read due channel research, including scopes that already have a gazette."""
        if type(now) is not int or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Invalid discovery batch')
        with self.repo.connection() as db:
            kind = self.repo._json_field(db, 'payload', 'kind')
            return [row['id'] for row in db.execute(f'''SELECT id FROM discovery_targets
                WHERE next_check_at<=?
                ORDER BY CASE WHEN {kind}='directory' THEN 0 ELSE 1 END,next_check_at,updated_at,id LIMIT ?''', (now, limit))]

    def record(self, target_id, status, result, next_check_at, lease, transaction=None):
        """Fence an attempt's evidence and retry date, optionally in the caller's transaction."""
        if status not in ('unresolved', 'needs_review', 'blocked', 'source_known') or not isinstance(result, dict):
            raise ValueError('Invalid discovery result')
        if type(next_check_at) is not int or next_check_at < 0:
            raise ValueError('Invalid discovery retry date')
        if transaction is not None and not callable(getattr(transaction, 'execute', None)):
            raise ValueError('Invalid discovery transaction')
        with (self.repo.connection() if transaction is None else nullcontext(transaction)) as db:
            verify_lease(db, lease)
            row = db.execute('''UPDATE discovery_targets SET status=?,result=?,next_check_at=?,
                attempts=attempts+1,updated_at=? WHERE id=? RETURNING id''',
                (status, json.dumps(result, ensure_ascii=False), next_check_at, int(time.time()), target_id)).fetchone()
            if row is None:
                raise ValueError('Unknown discovery target')
            db.execute('INSERT INTO discovery_attempts VALUES (?,?,?,?)',
                       (uuid.uuid4().hex, target_id, json.dumps({'status': status, **result}), int(time.time())))

    def summary(self):
        """Expose discovery progress without claiming nationwide institutional completeness."""
        with self.repo.connection() as db:
            return [dict(row) for row in db.execute('SELECT status,COUNT(*) AS count FROM discovery_targets GROUP BY status')]

    def page(self, limit=50):
        """Read recent discovery attempts for administrative inspection."""
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Invalid discovery page size')
        with self.repo.connection() as db:
            rows = db.execute('SELECT id FROM discovery_targets ORDER BY updated_at DESC,id LIMIT ?', (limit,))
            identities = [row['id'] for row in rows]
        return [self.get(identity) for identity in identities]

    def retry(self, target_id):
        """Request new research without changing any existing candidate's authority."""
        if not isinstance(target_id, str) or not target_id:
            raise ValueError('Invalid discovery target')
        with self.repo.connection() as db:
            row = db.execute("UPDATE discovery_targets SET next_check_at=0,status='unresolved' WHERE id=? RETURNING id", (target_id,)).fetchone()
        return row is not None


def discovery_job(target_id, target_kind):
    """Separate institution inventory work from the nationwide locality backlog."""
    if not isinstance(target_id, str) or not target_id or not isinstance(target_kind, str):
        raise ValueError('Invalid discovery routing target')
    institutional = target_kind in ('directory', 'institution')
    if target_kind == 'directory':
        return 'official_directory', 'official-directory:' + target_id
    return ('institution_discovery' if institutional else 'discovery',
            ('institution-discovery:' if institutional else 'discovery:') + target_id)

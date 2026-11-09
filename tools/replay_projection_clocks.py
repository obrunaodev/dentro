"""Replay legal-date decisions separately from the knowledge available to the replay."""
import json
from datetime import datetime

from app.ingestion_projection import _enqueue_projection, project_workspace


def replay_projection_clocks(repo, queue, sources, decision_as_of, knowledge_as_of):
    """Project a bounded selected-source cohort without rewriting any observed timestamp."""
    if (not isinstance(sources, (list, tuple, set)) or not 1 <= len(sources) <= 16
            or any(not isinstance(source, str) or not source for source in sources)
            or any(not isinstance(clock, datetime) or clock.tzinfo is None
                   for clock in (decision_as_of, knowledge_as_of)) or knowledge_as_of < decision_as_of):
        raise ValueError('Invalid retrospective projection cohort or clocks')
    with repo.connection() as db:
        source = repo._json_field(db, 'payload', 'identity_evidence', 'source_id')
        rows = db.execute('SELECT id,payload FROM contest_workspaces WHERE canonical_id IS NULL AND '
            + source + ' IN (' + ','.join('?' for _ in sources) + ') ORDER BY id LIMIT 129', tuple(sources)).fetchall()
    if len(rows) > 128:
        raise ValueError('Retrospective projection cohort exceeds 128 workspaces')
    for _ in range(2):
        for row in rows:
            _enqueue_projection(repo, row['id'], json.loads(row['payload'])['identity_evidence']['source_id'])
        for _ in range(256):
            job = queue.claim(['ingestion_project'])
            if job is None:
                break
            if job['payload']['source_id'] not in sources:
                raise ValueError('Retrospective replay found an unrelated projection job')
            result = project_workspace(repo, job, now=decision_as_of, evidence_as_of=knowledge_as_of)
            if result.outcome != 'workspace_projected':
                raise ValueError('Retrospective projection did not finish: ' + result.outcome)
        else:
            raise ValueError('Retrospective projection exceeded its bounded drain')

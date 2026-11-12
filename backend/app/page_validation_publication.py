"""Mask only affected catalog workspaces until validation retractions are projected."""

from .page_validation_delivery import affected_workspace_query


def validation_hidden_workspaces(repo,db,identities,for_publication=False):
    """Include unconsumed events and interrupted projection targets in the read fence."""
    if (not isinstance(identities,(list,tuple)) or len(identities)>100 or type(for_publication) is not bool
            or any(not isinstance(value,str) or not value for value in identities)):
        raise ValueError('Invalid validation publication batch')
    if not identities:
        return set()
    marks=','.join('?' for _ in identities)
    owners=affected_workspace_query(repo,db,correlated=True)
    policy_owners=affected_workspace_query(repo,db,correlated=True,policy_gap=True)
    unpublished='' if for_publication else ' OR target.required_published_revision IS NULL OR catalog.published_revision<target.required_published_revision'
    query='''WITH RECURSIVE aliases(root,id) AS (
        SELECT id,id FROM contest_workspaces WHERE id IN ('''+marks+''')
        UNION SELECT aliases.root,child.id FROM aliases JOIN contest_workspaces child ON child.canonical_id=aliases.id
        ) SELECT DISTINCT aliases.root FROM aliases WHERE EXISTS (
        SELECT 1 FROM page_validation_outbox event JOIN page_validation_decisions decision ON decision.id=event.decision_id
        LEFT JOIN page_validation_deliveries delivery ON delivery.event_id=event.id
        LEFT JOIN page_validation_projection_targets target ON target.event_id=event.id AND target.workspace_id=aliases.id
        LEFT JOIN ingestion_projection_requests request ON request.workspace_id=target.workspace_id
        JOIN catalog_state catalog ON catalog.id=1
        WHERE (target.workspace_id IS NOT NULL AND (request.workspace_id IS NULL OR request.applied_generation<target.target_generation'''+unpublished+'''))
        OR (target.workspace_id IS NULL AND (delivery.event_id IS NULL OR delivery.phase='workspaces')
          AND aliases.id IN ('''+owners+''')) ) OR EXISTS (
        SELECT 1 FROM page_validation_requirements required WHERE EXISTS (
          SELECT 1 FROM page_validation_requests pending JOIN page_validation_candidates candidate ON candidate.id=pending.candidate_id
          WHERE pending.policy_id=required.policy_id AND candidate.document_sha256=required.document_sha256)
        AND NOT EXISTS (SELECT 1 FROM page_validation_outbox committed JOIN page_validation_decisions accepted
          ON accepted.id=committed.decision_id WHERE accepted.document_sha256=required.document_sha256 AND accepted.policy_id=required.policy_id)
        AND aliases.id IN ('''+policy_owners+''')) OR EXISTS (
        SELECT 1 FROM page_validation_enrollments required
        WHERE NOT EXISTS (SELECT 1 FROM page_validation_requirements current
          WHERE current.document_sha256=required.document_sha256)
        AND aliases.id IN ('''+policy_owners+'''))'''
    return {row['root'] for row in db.execute(query,tuple(identities)).fetchall()}


def validation_review_pending(db):
    """Keep manual approvals behind the same pending validation changes as catalog publication."""
    return db.execute('''SELECT 1 FROM page_validation_outbox event
        LEFT JOIN page_validation_deliveries delivery ON delivery.event_id=event.id
        WHERE delivery.event_id IS NULL OR delivery.phase<>'complete'
        UNION ALL SELECT 1 FROM page_validation_projection_targets target
        LEFT JOIN ingestion_projection_requests request ON request.workspace_id=target.workspace_id
        JOIN catalog_state catalog ON catalog.id=1
        WHERE request.workspace_id IS NULL OR request.applied_generation<target.target_generation
           OR target.required_published_revision IS NULL OR catalog.published_revision<target.required_published_revision
        UNION ALL SELECT 1 FROM page_validation_requirements required
        JOIN page_validation_requests pending ON pending.policy_id=required.policy_id
        JOIN page_validation_candidates candidate ON candidate.id=pending.candidate_id AND candidate.document_sha256=required.document_sha256
        WHERE NOT EXISTS (SELECT 1 FROM page_validation_outbox committed JOIN page_validation_decisions decision
          ON decision.id=committed.decision_id WHERE decision.document_sha256=required.document_sha256 AND decision.policy_id=required.policy_id)
        UNION ALL SELECT 1 FROM page_validation_enrollments enrolled
        WHERE NOT EXISTS (SELECT 1 FROM page_validation_requirements required
          WHERE required.document_sha256=enrolled.document_sha256)
        LIMIT 1''').fetchone() is not None

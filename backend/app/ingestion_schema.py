"""Additive storage for versioned discovery and fenced ingestion work."""

SCHEMA = '''
CREATE TABLE IF NOT EXISTS ingestion_schema_versions (
    version INTEGER PRIMARY KEY, description TEXT NOT NULL
);
INSERT INTO ingestion_schema_versions VALUES (1,'concurso ingestion contracts') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (2,'typed records and bounded inspection') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (3,'stable registry channels and independent coverage') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (4,'bounded native gazette indexing') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (5,'typed evidence and edition identity') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (6,'record-qualified document ownership') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (7,'durable fair CPU admission') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (8,'coalesced resource handoffs') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (9,'bounded historical edition frontiers') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (10,'atomic scoped listing handoffs') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (11,'workspace-independent edition acquisition') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (12,'pinned listing refresh cycles') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (13,'version-specific isolated act checkpoints') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (14,'semantic materialization requirements') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (15,'source dispatch blockers') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (16,'bounded candidate inspection evidence') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (17,'bounded source resource refresh') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (18,'resumable association repair scan') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (19,'incremental verified container inventory') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (20,'cited per-association page facts') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (21,'journaled legacy queue retirement') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (22,'cohort catalog rollback checkpoints') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (23,'directory discovery dispositions') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (24,'ambiguous registry alias claims') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (25,'versioned fact reference inputs') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (26,'verified gazette issuer identities') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (41,'gazette issuer followup evidence') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (42,'bounded independent issuer lookup') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (43,'cited institution authorization quantities') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (44,'reversible allocation rechecks') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (45,'fenced gazette recovery replay') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (46,'bounded gazette replay groups') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (27,'edition-specific organizer relationships') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (28,'verified channel alias ownership') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (29,'scoped organizer acquisition recovery') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (30,'shared publisher request admission') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_http_hosts (
    host TEXT PRIMARY KEY, owner TEXT, lease_until DOUBLE PRECISION NOT NULL DEFAULT 0,
    next_at DOUBLE PRECISION NOT NULL DEFAULT 0, blocked_until DOUBLE PRECISION NOT NULL DEFAULT 0
);
INSERT INTO ingestion_schema_versions VALUES (31,'ordered merge discovery locks') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (32,'context-qualified container link reuse') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (37,'bounded current permission proof discovery') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_proof_sets (
    resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key), source_id TEXT NOT NULL,
    generation BIGINT NOT NULL CHECK(generation>=0), PRIMARY KEY(resource_key,source_id)
);
CREATE TABLE IF NOT EXISTS ingestion_proof_inputs (
    kind TEXT NOT NULL CHECK(kind IN ('grant','edition')), proof_id TEXT NOT NULL,
    resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key), fingerprint TEXT NOT NULL,
    PRIMARY KEY(kind,proof_id)
);
CREATE INDEX IF NOT EXISTS ingestion_proof_input_resource ON ingestion_proof_inputs(resource_key,kind,proof_id);

CREATE TABLE IF NOT EXISTS ingestion_organizer_links (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id),
    url TEXT NOT NULL, notice_id TEXT NOT NULL, source_id TEXT NOT NULL,
    record_key TEXT NOT NULL, record_revision BIGINT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ingestion_organizer_url ON ingestion_organizer_links(url,notice_id,id);
CREATE INDEX IF NOT EXISTS ingestion_organizer_source ON ingestion_organizer_links(source_id,id);
CREATE TABLE IF NOT EXISTS ingestion_employer_names (
    registry_id TEXT PRIMARY KEY REFERENCES registry_sources(id), organization_id TEXT NOT NULL,
    normalized_name TEXT NOT NULL, active INTEGER NOT NULL CHECK(active IN (0,1))
);
CREATE INDEX IF NOT EXISTS ingestion_employer_name ON ingestion_employer_names(normalized_name,registry_id);
CREATE INDEX IF NOT EXISTS ingestion_employer_name_punctuation
    ON ingestion_employer_names(REPLACE(REPLACE(normalized_name, ',', ''), '.', ''));
CREATE TABLE IF NOT EXISTS ingestion_issuer_followups (
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, record_revision BIGINT NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id), payload TEXT NOT NULL,
    updated_at BIGINT NOT NULL, PRIMARY KEY(source_id,record_key)
);
CREATE INDEX IF NOT EXISTS ingestion_issuer_followup_workspace ON ingestion_issuer_followups(workspace_id,source_id,record_key);
CREATE TABLE IF NOT EXISTS ingestion_issuer_directory_searches (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, record_key TEXT NOT NULL, record_revision BIGINT NOT NULL,
    payload TEXT NOT NULL, state TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_employer_dependencies (
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id), registry_id TEXT NOT NULL REFERENCES registry_sources(id),
    PRIMARY KEY(workspace_id,registry_id)
);
CREATE INDEX IF NOT EXISTS ingestion_employer_dependency ON ingestion_employer_dependencies(registry_id,workspace_id);
CREATE TABLE IF NOT EXISTS ingestion_fact_policies (
    version INTEGER PRIMARY KEY CHECK(version>1), fingerprint TEXT UNIQUE NOT NULL,
    payload TEXT NOT NULL
);
INSERT INTO ingestion_schema_versions VALUES (39,'incremental workspace fact aggregation') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_projection_fact_versions (
    fingerprint TEXT PRIMARY KEY, association_id TEXT NOT NULL, generation BIGINT NOT NULL,
    page INTEGER NOT NULL, stage TEXT NOT NULL, policy_version INTEGER NOT NULL,
    payload_sha256 TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_projection_changes (
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id), generation BIGINT NOT NULL,
    ordinal INTEGER NOT NULL, input_key TEXT NOT NULL,
    fingerprint TEXT REFERENCES ingestion_projection_fact_versions(fingerprint),
    PRIMARY KEY(workspace_id,generation,ordinal)
);
CREATE INDEX IF NOT EXISTS ingestion_projection_change_input
    ON ingestion_projection_changes(workspace_id,input_key,generation,ordinal);
CREATE TABLE IF NOT EXISTS ingestion_projection_aggregation (
    workspace_id TEXT PRIMARY KEY REFERENCES contest_workspaces(id), active_highwater BIGINT NOT NULL,
    applied_highwater BIGINT NOT NULL DEFAULT 0, policy_fingerprint TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('bootstrap','changes','reductions','complete')), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_projection_fact_inputs (
    workspace_id TEXT PRIMARY KEY REFERENCES contest_workspaces(id), policy_version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_directory_decisions (
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, record_revision BIGINT NOT NULL,
    payload TEXT NOT NULL, updated_at BIGINT NOT NULL,
    PRIMARY KEY(source_id,record_key,record_revision)
);
CREATE TABLE IF NOT EXISTS ingestion_page_facts (
    association_id TEXT NOT NULL, generation BIGINT NOT NULL, page INTEGER NOT NULL,
    stage TEXT NOT NULL, policy_version INTEGER NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(association_id,generation,page,stage,policy_version)
);
CREATE TABLE IF NOT EXISTS ingestion_projection_checks (
    workspace_id TEXT PRIMARY KEY REFERENCES contest_workspaces(id), checked_day TEXT NOT NULL,
    reason TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_container_scans (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, source_id TEXT NOT NULL, record_key TEXT NOT NULL,
    record_revision BIGINT NOT NULL, digest TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK(state IN ('ready','complete')), updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_container_contexts (
    scan_id TEXT PRIMARY KEY REFERENCES ingestion_container_scans(id), fingerprint TEXT NOT NULL,
    generation BIGINT NOT NULL, prepared INTEGER NOT NULL DEFAULT 0 CHECK(prepared IN (0,1))
);
CREATE INDEX IF NOT EXISTS ingestion_container_context_fingerprint ON ingestion_container_contexts(fingerprint,generation,scan_id);
CREATE TABLE IF NOT EXISTS ingestion_container_links (
    scan_id TEXT NOT NULL REFERENCES ingestion_container_scans(id), ordinal INTEGER NOT NULL,
    workspace_id TEXT NOT NULL, url TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('owned','unresolved','ignored')), reason TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(scan_id,ordinal)
);
CREATE INDEX IF NOT EXISTS ingestion_container_workspace ON ingestion_container_scans(workspace_id,id);
INSERT INTO ingestion_schema_versions VALUES (33,'bounded idle container policy requalification') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (34,'current institutional hierarchy parent evidence') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (35,'archived HTML interpretation requalification') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (36,'current independent grant lineage dependencies') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_hierarchy_grant_dependencies (
    grant_id TEXT NOT NULL, page_url TEXT NOT NULL, source_id TEXT NOT NULL,
    page_fingerprint TEXT NOT NULL, record_revision BIGINT NOT NULL,
    PRIMARY KEY(grant_id,page_url)
);
CREATE INDEX IF NOT EXISTS ingestion_hierarchy_grant_input
    ON ingestion_hierarchy_grant_dependencies(source_id,page_url,page_fingerprint,grant_id);
CREATE TABLE IF NOT EXISTS ingestion_hierarchy_grant_checks (
    grant_id TEXT PRIMARY KEY, record_revision BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_html_refresh_gaps (
    resource_key TEXT NOT NULL, grant_id TEXT NOT NULL, source_id TEXT NOT NULL, record_key TEXT NOT NULL,
    record_revision BIGINT NOT NULL, semantic_generation BIGINT NOT NULL, reason TEXT NOT NULL, updated_at BIGINT NOT NULL,
    PRIMARY KEY(resource_key,grant_id)
);
CREATE TABLE IF NOT EXISTS ingestion_html_refresh_recoveries (
    input_key TEXT PRIMARY KEY, failed_job_id TEXT NOT NULL, recovery_job_id TEXT
);
CREATE INDEX IF NOT EXISTS ingestion_html_refresh_gap_scope
    ON ingestion_html_refresh_gaps(source_id,record_key,record_revision,resource_key,grant_id);
CREATE TABLE IF NOT EXISTS ingestion_hierarchy_pages (
    source_id TEXT NOT NULL, page_url TEXT NOT NULL, reader_revision BIGINT NOT NULL,
    cycle_generation BIGINT NOT NULL, sha256 TEXT NOT NULL, archive_key TEXT NOT NULL,
    payload TEXT NOT NULL, updated_at BIGINT NOT NULL, generation BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY(source_id,page_url)
);
CREATE TABLE IF NOT EXISTS ingestion_hierarchy_dependencies (
    workspace_id TEXT NOT NULL, source_id TEXT NOT NULL, page_url TEXT NOT NULL, record_key TEXT NOT NULL,
    record_revision BIGINT NOT NULL, page_fingerprint TEXT NOT NULL,
    PRIMARY KEY(workspace_id,page_url)
);
CREATE INDEX IF NOT EXISTS ingestion_hierarchy_dependency_input
    ON ingestion_hierarchy_dependencies(source_id,page_url,page_fingerprint,workspace_id);
CREATE TABLE IF NOT EXISTS ingestion_hierarchy_invalidations (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, page_url TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL, cursor TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL CHECK(state IN ('pending','complete')), updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ingestion_hierarchy_invalidation_pending
    ON ingestion_hierarchy_invalidations(state,updated_at,id,source_id);
CREATE TABLE IF NOT EXISTS ingestion_hierarchy_projection_fences (
    workspace_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, generation BIGINT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ingestion_hierarchy_projection_source ON ingestion_hierarchy_projection_fences(source_id,workspace_id);
CREATE TABLE IF NOT EXISTS ingestion_hierarchy_publication_state (
    id BIGINT PRIMARY KEY CHECK(id=1), revision BIGINT NOT NULL
);
INSERT INTO ingestion_hierarchy_publication_state VALUES (1,0) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_container_refresh_gaps (
    scan_id TEXT NOT NULL REFERENCES ingestion_container_scans(id), source_id TEXT NOT NULL,
    record_key TEXT NOT NULL, record_revision BIGINT NOT NULL, reason TEXT NOT NULL, updated_at BIGINT NOT NULL,
    PRIMARY KEY(source_id,record_key,record_revision)
);
CREATE INDEX IF NOT EXISTS ingestion_container_refresh_gap_scope
    ON ingestion_container_refresh_gaps(source_id,record_key,record_revision,updated_at,scan_id);
CREATE TABLE IF NOT EXISTS ingestion_repair_cursors (
    kind TEXT PRIMARY KEY, cursor TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_resource_refresh_scans (
    source_id TEXT PRIMARY KEY, desired_generation BIGINT NOT NULL, applied_generation BIGINT NOT NULL,
    active_generation BIGINT NOT NULL, active_floor BIGINT NOT NULL, active_force INTEGER NOT NULL,
    cursor TEXT NOT NULL, payload TEXT NOT NULL,
    CHECK(desired_generation>=active_generation AND active_generation>=applied_generation)
);
CREATE TABLE IF NOT EXISTS ingestion_resource_refresh_gaps (
    source_id TEXT NOT NULL, resource_key TEXT NOT NULL, reason TEXT NOT NULL, updated_at BIGINT NOT NULL,
    PRIMARY KEY(source_id,resource_key)
);
CREATE TABLE IF NOT EXISTS ingestion_resource_refresh_seen (
    source_id TEXT NOT NULL, generation BIGINT NOT NULL, resource_key TEXT NOT NULL,
    outcome TEXT NOT NULL, PRIMARY KEY(source_id,generation,resource_key)
);
CREATE TABLE IF NOT EXISTS ingestion_inspection_evidence (
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, record_revision BIGINT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('fetched','verified','incomplete')), payload TEXT NOT NULL,
    updated_at BIGINT NOT NULL, PRIMARY KEY(source_id,record_key,record_revision)
);
CREATE TABLE IF NOT EXISTS ingestion_dispatch_blocks (
    source_id TEXT PRIMARY KEY, reason TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_edition_requests (
    id TEXT PRIMARY KEY, resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key),
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, record_revision BIGINT NOT NULL,
    partition_key TEXT NOT NULL, lane TEXT NOT NULL CHECK(lane IN ('current','historical')),
    payload TEXT NOT NULL, applied_raw BIGINT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ingestion_edition_resource ON ingestion_edition_requests(resource_key,id);
CREATE TABLE IF NOT EXISTS ingestion_listing_requests (
    source_id TEXT NOT NULL, lane TEXT NOT NULL CHECK(lane IN ('current','historical')),
    desired_generation BIGINT NOT NULL, applied_generation BIGINT NOT NULL DEFAULT 0,
    payload TEXT NOT NULL, cursor TEXT, state TEXT NOT NULL CHECK(state IN ('ready','running','idle','blocked','failed')),
    checked_at TEXT, reason TEXT, PRIMARY KEY(source_id,lane), CHECK(desired_generation>=applied_generation)
);
CREATE TABLE IF NOT EXISTS ingestion_routes (
    id TEXT PRIMARY KEY, mode TEXT NOT NULL CHECK(mode IN ('legacy','shadow','v2','paused')),
    epoch BIGINT NOT NULL CHECK(epoch>0), receipt TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_organizations (
    id TEXT PRIMARY KEY, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_channels (
    id TEXT PRIMARY KEY, organization_id TEXT REFERENCES ingestion_organizations(id),
    payload TEXT NOT NULL, reader_revision INTEGER NOT NULL CHECK(reader_revision>0)
);
CREATE TABLE IF NOT EXISTS ingestion_channel_aliases (
    source_id TEXT PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES ingestion_channels(id)
);
CREATE INDEX IF NOT EXISTS ingestion_alias_channel ON ingestion_channel_aliases(channel_id,source_id);
CREATE TABLE IF NOT EXISTS ingestion_channel_alias_claims (
    source_id TEXT NOT NULL, channel_id TEXT NOT NULL REFERENCES ingestion_channels(id),
    PRIMARY KEY(source_id,channel_id)
);
CREATE TABLE IF NOT EXISTS ingestion_reader_states (
    channel_id TEXT PRIMARY KEY REFERENCES ingestion_channels(id),
    reader_revision INTEGER NOT NULL CHECK(reader_revision>0),
    state TEXT NOT NULL CHECK(state IN ('unconfigured','navigation_only','enumeration_ready','broken','unsupported')),
    fingerprint TEXT NOT NULL, receipt TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_coverage (
    channel_id TEXT NOT NULL REFERENCES ingestion_channels(id), reader_revision INTEGER NOT NULL,
    scope_hash TEXT NOT NULL, window_key TEXT NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('listing_enumeration','edition_indexing','candidate_processing')),
    state TEXT NOT NULL CHECK(state IN ('unstarted','partial','bounded_complete','blocked')),
    payload TEXT NOT NULL, updated_at BIGINT NOT NULL,
    PRIMARY KEY(channel_id,reader_revision,scope_hash,window_key,stage)
);
CREATE TABLE IF NOT EXISTS ingestion_coverage_pages (
    channel_id TEXT NOT NULL REFERENCES ingestion_channels(id), reader_revision INTEGER NOT NULL,
    scope_hash TEXT NOT NULL, window_key TEXT NOT NULL, cursor_key TEXT NOT NULL,
    next_key TEXT, state TEXT NOT NULL CHECK(state IN ('complete','blocked')), payload TEXT NOT NULL,
    PRIMARY KEY(channel_id,reader_revision,scope_hash,window_key,cursor_key)
);
CREATE TABLE IF NOT EXISTS discovery_records (
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, revision BIGINT NOT NULL CHECK(revision>0),
    kind TEXT NOT NULL CHECK(kind IN ('navigation','listing','contest_candidate','publication','attachment','unresolved')),
    payload TEXT NOT NULL, outcome TEXT NOT NULL, budget TEXT NOT NULL,
    workspace_id TEXT REFERENCES contest_workspaces(id), updated_at BIGINT NOT NULL,
    PRIMARY KEY(source_id,record_key),
    CHECK(kind NOT IN ('navigation','listing') OR workspace_id IS NULL)
);
CREATE INDEX IF NOT EXISTS discovery_record_work ON discovery_records(outcome,updated_at,source_id,record_key);
CREATE INDEX IF NOT EXISTS discovery_record_workspace ON discovery_records(workspace_id,source_id,record_key);
CREATE INDEX IF NOT EXISTS discovery_organizer_pending ON discovery_records(source_id,record_key)
    WHERE workspace_id IS NULL AND outcome='inspection_incomplete' AND kind NOT IN ('navigation','listing');
CREATE TABLE IF NOT EXISTS discovery_record_versions (
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, revision BIGINT NOT NULL,
    payload TEXT NOT NULL, created_at BIGINT NOT NULL,
    PRIMARY KEY(source_id,record_key,revision)
);
CREATE TABLE IF NOT EXISTS discovery_record_observations (
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, revision BIGINT NOT NULL,
    observation_id BIGINT NOT NULL,
    PRIMARY KEY(source_id,record_key,revision,observation_id),
    FOREIGN KEY(source_id,record_key,revision) REFERENCES discovery_record_versions(source_id,record_key,revision)
);
CREATE INDEX IF NOT EXISTS discovery_record_evidence ON discovery_record_observations(source_id,record_key,revision);
CREATE TABLE IF NOT EXISTS workspace_identity_aliases (
    alias_key TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id),
    payload TEXT NOT NULL, created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_record_links (
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, revision BIGINT NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id),
    PRIMARY KEY(source_id,record_key,revision),
    FOREIGN KEY(source_id,record_key,revision) REFERENCES discovery_record_versions(source_id,record_key,revision)
);
CREATE INDEX IF NOT EXISTS workspace_record_owner ON workspace_record_links(workspace_id,source_id,record_key);
CREATE TABLE IF NOT EXISTS workspace_identity_conflicts (
    id TEXT PRIMARY KEY, left_id TEXT NOT NULL REFERENCES contest_workspaces(id),
    right_id TEXT NOT NULL REFERENCES contest_workspaces(id), payload TEXT NOT NULL, created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_authorizations (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id),
    institution_id TEXT, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS authorization_editions (
    authorization_id TEXT NOT NULL REFERENCES workspace_authorizations(id),
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id), scope_key TEXT NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(authorization_id,workspace_id,scope_key)
);
CREATE INDEX IF NOT EXISTS authorization_editions_workspace ON authorization_editions(workspace_id);
CREATE TABLE IF NOT EXISTS authorization_allocation_watches (
    workspace_id TEXT PRIMARY KEY REFERENCES contest_workspaces(id), next_check_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS authorization_allocation_due ON authorization_allocation_watches(next_check_at,workspace_id);
CREATE TABLE IF NOT EXISTS authorization_quantity_claims (
    organization_id TEXT NOT NULL, reference TEXT NOT NULL, source_id TEXT NOT NULL,
    record_key TEXT NOT NULL, record_revision BIGINT NOT NULL, inspection_sha256 TEXT NOT NULL,
    passage_sha256 TEXT NOT NULL, payload TEXT NOT NULL, observed_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY(organization_id,reference,source_id,record_key,record_revision,inspection_sha256,passage_sha256)
);
CREATE INDEX IF NOT EXISTS authorization_quantity_lookup ON authorization_quantity_claims(organization_id,reference,observed_at);
CREATE TABLE IF NOT EXISTS ingestion_inspection_policy (
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, payload TEXT NOT NULL
);
INSERT INTO ingestion_inspection_policy VALUES (1,1,
    '{"page_fetches":5,"depth":2,"file_previews":2,"active_seconds":120}') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_resource_state (
    resource_key TEXT PRIMARY KEY REFERENCES linked_resources(resource_key),
    raw_revision BIGINT NOT NULL DEFAULT 0 CHECK(raw_revision>=0),
    semantic_generation BIGINT NOT NULL DEFAULT 0 CHECK(semantic_generation>=0),
    desired_fetch BIGINT NOT NULL DEFAULT 0, completed_fetch BIGINT NOT NULL DEFAULT 0,
    freshness_floor BIGINT NOT NULL DEFAULT 0, checked_at BIGINT NOT NULL DEFAULT 0,
    fetch_input TEXT NOT NULL DEFAULT '{}', CHECK(desired_fetch>=completed_fetch)
);
CREATE TABLE IF NOT EXISTS resource_versions (
    resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key), revision BIGINT NOT NULL CHECK(revision>0),
    digest TEXT NOT NULL, archive_key TEXT NOT NULL, media_type TEXT NOT NULL,
    payload TEXT NOT NULL, created_at BIGINT NOT NULL, PRIMARY KEY(resource_key,revision)
);
CREATE INDEX IF NOT EXISTS resource_version_digest ON resource_versions(digest,resource_key,revision);
CREATE TABLE IF NOT EXISTS resource_semantics (
    resource_key TEXT NOT NULL, generation BIGINT NOT NULL CHECK(generation>0),
    raw_revision BIGINT NOT NULL, fingerprint TEXT NOT NULL, policy_version INTEGER NOT NULL CHECK(policy_version>0),
    payload TEXT NOT NULL, PRIMARY KEY(resource_key,generation),
    FOREIGN KEY(resource_key,raw_revision) REFERENCES resource_versions(resource_key,revision)
);
CREATE TABLE IF NOT EXISTS contest_resources (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id),
    resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key), unit_key TEXT NOT NULL,
    desired_generation BIGINT NOT NULL DEFAULT 0, applied_generation BIGINT NOT NULL DEFAULT 0,
    desired_input TEXT NOT NULL, input_fingerprint TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('idle','ready','running','waiting','failed','suppressed')),
    attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 5 CHECK(max_attempts BETWEEN 1 AND 20),
    result TEXT, reason TEXT, updated_at BIGINT NOT NULL,
    UNIQUE(workspace_id,resource_key,unit_key), CHECK(desired_generation>=applied_generation)
);
CREATE INDEX IF NOT EXISTS ingestion_projection_bootstrap_association ON contest_resources(workspace_id,id);
CREATE INDEX IF NOT EXISTS contest_resource_dirty ON contest_resources(state,updated_at,id);
CREATE TABLE IF NOT EXISTS resource_provenance (
    association_id TEXT NOT NULL REFERENCES contest_resources(id), edge_key TEXT NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(association_id,edge_key)
);
CREATE TABLE IF NOT EXISTS ingestion_executions (
    id TEXT PRIMARY KEY, association_id TEXT NOT NULL REFERENCES contest_resources(id),
    generation BIGINT NOT NULL, job_id TEXT NOT NULL REFERENCES worker_jobs(id), lease_token TEXT NOT NULL,
    input TEXT NOT NULL, routes TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('running','applied','superseded','failed')),
    created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_fetch_executions (
    id TEXT PRIMARY KEY, resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key),
    generation BIGINT NOT NULL, job_id TEXT NOT NULL REFERENCES worker_jobs(id), lease_token TEXT NOT NULL,
    input TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('running','applied','superseded')),
    created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_applications (
    association_id TEXT NOT NULL REFERENCES contest_resources(id), generation BIGINT NOT NULL,
    result TEXT NOT NULL, created_at BIGINT NOT NULL, PRIMARY KEY(association_id,generation)
);
CREATE TABLE IF NOT EXISTS ingestion_unit_page_refs (
    association_id TEXT NOT NULL REFERENCES contest_resources(id), generation BIGINT NOT NULL,
    page INTEGER NOT NULL, first_line INTEGER NOT NULL, last_line INTEGER NOT NULL,
    text_sha256 TEXT NOT NULL, PRIMARY KEY(association_id,generation,page),
    CHECK(page>0 AND first_line>0 AND last_line>=first_line)
);
CREATE TABLE IF NOT EXISTS ingestion_resource_grants (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id),
    resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key), unit_key TEXT NOT NULL,
    source_id TEXT NOT NULL, record_key TEXT NOT NULL, record_revision BIGINT NOT NULL,
    method TEXT NOT NULL CHECK(method IN ('container','isolated_act','document_identity')),
    payload TEXT NOT NULL, active INTEGER NOT NULL CHECK(active IN (0,1)), updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ingestion_grant_resource ON ingestion_resource_grants(resource_key,active,workspace_id);
CREATE INDEX IF NOT EXISTS ingestion_grant_resource_proof ON ingestion_resource_grants(resource_key,active,id);
CREATE INDEX IF NOT EXISTS ingestion_grant_source_resource ON ingestion_resource_grants(source_id,resource_key,id);
CREATE TABLE IF NOT EXISTS ingestion_resource_handoffs (
    resource_key TEXT PRIMARY KEY REFERENCES linked_resources(resource_key),
    desired_raw BIGINT NOT NULL, applied_raw BIGINT NOT NULL DEFAULT 0,
    cursor TEXT NOT NULL DEFAULT '', payload TEXT NOT NULL,
    CHECK(desired_raw>=applied_raw)
);
CREATE TABLE IF NOT EXISTS ingestion_handoff_semantics (
    resource_key TEXT PRIMARY KEY REFERENCES linked_resources(resource_key),
    desired_generation BIGINT NOT NULL, applied_generation BIGINT NOT NULL DEFAULT 0,
    CHECK(desired_generation>=applied_generation)
);
CREATE TABLE IF NOT EXISTS ingestion_projection_requests (
    workspace_id TEXT PRIMARY KEY REFERENCES contest_workspaces(id),
    desired_generation BIGINT NOT NULL, applied_generation BIGINT NOT NULL DEFAULT 0,
    CHECK(desired_generation>=applied_generation)
);
CREATE TABLE IF NOT EXISTS resource_link_scans (
    scan_key TEXT PRIMARY KEY, resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key),
    semantic_generation BIGINT NOT NULL, context TEXT NOT NULL, policy_version INTEGER NOT NULL,
    cursor TEXT, state TEXT NOT NULL CHECK(state IN ('ready','running','complete','blocked'))
);
CREATE TABLE IF NOT EXISTS gazette_indexing (
    id TEXT PRIMARY KEY, resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key),
    raw_revision BIGINT NOT NULL, policy_version INTEGER NOT NULL, partition_key TEXT NOT NULL,
    payload TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('ready','running','partial','complete','blocked')),
    UNIQUE(resource_key,raw_revision,policy_version,partition_key)
);
CREATE TABLE IF NOT EXISTS gazette_replay_events (
    index_id TEXT PRIMARY KEY REFERENCES gazette_indexing(id), source_id TEXT NOT NULL,
    generation BIGINT NOT NULL, publication_epoch BIGINT NOT NULL, owner_fence TEXT NOT NULL,
    round BIGINT NOT NULL CHECK(round>0), replay_allowed INTEGER NOT NULL CHECK(replay_allowed IN (0,1)), cursor TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL CHECK(state IN ('scanning','waiting','complete')),
    required_published_revision BIGINT, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS gazette_replay_projection_targets (
    index_id TEXT NOT NULL REFERENCES gazette_replay_events(index_id),
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id), target_generation BIGINT NOT NULL,
    round BIGINT NOT NULL CHECK(round>0), PRIMARY KEY(index_id,workspace_id)
);
CREATE INDEX IF NOT EXISTS gazette_replay_pending ON gazette_replay_events(state,source_id,index_id);
CREATE TABLE IF NOT EXISTS gazette_replay_groups (
    index_id TEXT PRIMARY KEY REFERENCES gazette_replay_events(index_id),
    phase TEXT NOT NULL CHECK(phase IN ('staging','staged','releasing','complete')),
    cursor TEXT NOT NULL DEFAULT '', updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS gazette_replay_group_members (
    index_id TEXT NOT NULL REFERENCES gazette_replay_groups(index_id),
    peer_id TEXT NOT NULL REFERENCES gazette_indexing(id), generation BIGINT NOT NULL CHECK(generation>0),
    replay_allowed INTEGER NOT NULL CHECK(replay_allowed IN (0,1)),
    PRIMARY KEY(index_id,peer_id)
);
CREATE TABLE IF NOT EXISTS ingestion_pdf_metadata (
    digest TEXT NOT NULL, policy_version INTEGER NOT NULL, total_pages INTEGER NOT NULL CHECK(total_pages>0),
    PRIMARY KEY(digest,policy_version)
);
CREATE TABLE IF NOT EXISTS gazette_index_lanes (
    index_id TEXT PRIMARY KEY REFERENCES gazette_indexing(id), source_id TEXT NOT NULL,
    partition_key TEXT NOT NULL, lane TEXT NOT NULL CHECK(lane IN ('current','historical')),
    published_at TEXT
);
CREATE INDEX IF NOT EXISTS ingestion_history_pending ON gazette_index_lanes(source_id,lane,partition_key,published_at,index_id);
CREATE TABLE IF NOT EXISTS ingestion_history_frontiers (
    source_id TEXT PRIMARY KEY, partition_key TEXT NOT NULL,
    index_id TEXT NOT NULL REFERENCES gazette_indexing(id), updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_history_dispatch (
    id INTEGER PRIMARY KEY CHECK(id=1), after_source TEXT NOT NULL
);
INSERT INTO ingestion_history_dispatch VALUES(1,'') ON CONFLICT DO NOTHING;
INSERT INTO ingestion_schema_versions VALUES (47,'versioned immutable gazette PDF links') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS gazette_pdf_link_pages (
    digest TEXT NOT NULL, page INTEGER NOT NULL CHECK(page>0), version INTEGER NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(digest,page,version)
);
CREATE TABLE IF NOT EXISTS gazette_index_pages (
    index_id TEXT NOT NULL REFERENCES gazette_indexing(id), page INTEGER NOT NULL CHECK(page>0),
    accepted INTEGER NOT NULL CHECK(accepted IN (0,1)), PRIMARY KEY(index_id,page)
);
CREATE TABLE IF NOT EXISTS gazette_index_policies (
    id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gazette_index_contexts (
    index_id TEXT NOT NULL REFERENCES gazette_indexing(id), generation INTEGER NOT NULL CHECK(generation>0),
    payload TEXT NOT NULL, PRIMARY KEY(index_id,generation)
);
CREATE TABLE IF NOT EXISTS gazette_index_acts (
    index_id TEXT NOT NULL REFERENCES gazette_indexing(id), unit_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('confirmed','unresolved')), payload TEXT NOT NULL,
    PRIMARY KEY(index_id,unit_key)
);
CREATE TABLE IF NOT EXISTS gazette_index_act_versions (
    index_id TEXT NOT NULL REFERENCES gazette_indexing(id), unit_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('confirmed','unresolved')),
    payload TEXT NOT NULL, recorded_at BIGINT NOT NULL,
    PRIMARY KEY(index_id,unit_key,fingerprint)
);
CREATE TABLE IF NOT EXISTS ingestion_processing_policy (
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, payload TEXT NOT NULL
);
INSERT INTO ingestion_processing_policy VALUES (1,1,
    '{"preview_pages":1,"preview_seconds":30,"native_pages":8,"layout_pages":2,"batch_seconds":120,"termination_grace":10,"slots":2}')
    ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_subjects (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('workspace','gazette','inspection')),
    reference_id TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('ready','running','waiting','finished','failed')),
    ready_order BIGINT NOT NULL, payload TEXT NOT NULL, reason TEXT,
    UNIQUE(kind,reference_id)
);
CREATE INDEX IF NOT EXISTS ingestion_subject_ready ON ingestion_subjects(state,ready_order,id);
CREATE TABLE IF NOT EXISTS processing_turns (
    id TEXT PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES ingestion_subjects(id),
    slot INTEGER NOT NULL CHECK(slot>=0), job_id TEXT REFERENCES worker_jobs(id),
    lease_token TEXT NOT NULL, lease_until BIGINT NOT NULL, deadline BIGINT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('running','stopping','finished','failed')),
    payload TEXT NOT NULL, process_receipt TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ingestion_executing_slot ON processing_turns(slot) WHERE state IN ('running','stopping');
CREATE UNIQUE INDEX IF NOT EXISTS ingestion_executing_subject ON processing_turns(subject_id) WHERE state IN ('running','stopping');
CREATE TABLE IF NOT EXISTS ingestion_dispatch_state (
    id INTEGER PRIMARY KEY CHECK(id=1), sequence BIGINT NOT NULL
);
INSERT INTO ingestion_dispatch_state VALUES(1,0) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_turn_inputs (
    turn_id TEXT PRIMARY KEY REFERENCES processing_turns(id), input_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('active','released'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ingestion_executing_input ON ingestion_turn_inputs(input_key) WHERE state='active';
CREATE TABLE IF NOT EXISTS ingestion_migrations (
    id TEXT PRIMARY KEY, cursor TEXT NOT NULL, counts TEXT NOT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_migration_items (
    migration_id TEXT NOT NULL REFERENCES ingestion_migrations(id), item_key TEXT NOT NULL,
    outcome TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(migration_id,item_key)
);
CREATE TABLE IF NOT EXISTS ingestion_retired_jobs (
    migration_id TEXT NOT NULL REFERENCES ingestion_migrations(id), job_id TEXT NOT NULL,
    previous_row TEXT NOT NULL, reason TEXT NOT NULL, recorded_at BIGINT NOT NULL,
    PRIMARY KEY(migration_id,job_id)
);
CREATE TABLE IF NOT EXISTS ingestion_retirement_plans (
    migration_id TEXT PRIMARY KEY REFERENCES ingestion_migrations(id),
    kinds TEXT NOT NULL, routes TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_catalog_checkpoints (
    id TEXT PRIMARY KEY, state TEXT NOT NULL CHECK(state IN ('captured','restored','resumed')),
    payload TEXT NOT NULL, restored_revision BIGINT, created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_catalog_checkpoint_items (
    checkpoint_id TEXT NOT NULL REFERENCES ingestion_catalog_checkpoints(id), workspace_id TEXT NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(checkpoint_id,workspace_id)
);
'''

from .ingestion_recovery_schema import SCHEMA as RECOVERY_SCHEMA
SCHEMA += RECOVERY_SCHEMA

from .page_validation_schema import SCHEMA as PAGE_VALIDATION_SCHEMA
SCHEMA += PAGE_VALIDATION_SCHEMA

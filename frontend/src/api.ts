import type { LifecycleStage } from './catalog-lifecycle';

export interface LifecycleEvidence {
  source_url: string; page: number | string | null; passage: string;
  value?: string; precision?: 'day' | 'minute';
}

export type LifecycleBasis = 'official_authorization' | 'official_opening_notice' | 'official_registration_dates' | 'official_registration_deadline' | 'official_registration_status' | 'reviewed_status' | 'elapsed_exam_date' | 'official_exam_completion' | 'official_final_homologation';

export interface ContestLifecycle {
  stage: LifecycleStage | 'exam_completed'; as_of: string; basis: LifecycleBasis; cancellation_confirmed?: boolean;
  registration_opens_at: string | null; registration_closes_at: string | null; exam_date: string | null;
  exam_dates?: string[];
  evidence?: { registration_opening: LifecycleEvidence[]; registration_deadline: LifecycleEvidence[]; exam_schedule: LifecycleEvidence[]; exam_completion: LifecycleEvidence[]; finalization: LifecycleEvidence[] };
  unknown_fields: string[];
  exam_completion_unconfirmed?: boolean;
  schedule_interrupted?: boolean;
  interruption_evidence?: LifecycleEvidence[];
  conflicts?: string[];
}

export interface LegacyNoticeDetails {
  ingestion_version?: undefined;
  processing_coverage?: { status: 'complete' | 'partial'; accepted_pages: number; total_pages: number };
  branch?: GovernmentBranch;
  geography?: { jurisdiction?: RegionalScope; state?: string | null; state_code?: string | null; municipality_id?: string | null };
  notice_id?: string | null; notice_url?: string; notice_sha256?: string | null;
  banca?: { name: string; source_url: string; page: number | string | null; passage: string } | null;
  it_roles?: { title: string; source_url: string; page: number | string | null; passage: string }[];
  diary_origin?: { source?: string; act_url?: string; edition_url?: string; published_at?: string; page?: number | string } | null;
}

/** A public document passage retained with its immutable byte and text identities. */
export interface IngestionV2RoleCitation {
  title: string; source_url: string; page: number; passage: string;
  sha256: string; text_sha256: string; unit_key: string;
}

/** Evidence references remain explicit when the opening document or banca is unknown. */
export interface IngestionV2NoticeDetails extends Omit<LegacyNoticeDetails, 'ingestion_version' | 'notice_id' | 'notice_url' | 'it_roles'> {
  ingestion_version: 2; workspace_id: string; institution_id: string | null;
  notice_id: string | null; notice_url?: string | null; original_published_at: string | null;
  identity_evidence: { source_id: string; registry_id: string; record_key: string; record_revision: number };
  it_roles: IngestionV2RoleCitation[];
}

export interface CatalogItem {
  catalog_included?: boolean;
  catalog_pending?: boolean;
  profile_analysis_allowed?: boolean;
  location_unconfirmed?: boolean;
  branch_unconfirmed?: boolean;
  branch?: GovernmentBranch;
  id: string;
  title: string;
  institution: string;
  jurisdiction: RegionalScope;
  status: string;
  role_status: string;
  workplace: string | null;
  regime: string | null;
  source_url: string;
  selection_kind?: string;
  revision?: number;
  registration_deadline?: string | null;
  history?: { title: string; status: string; registration_deadline: string | null; source_url: string; recorded_at: string }[];
  source_checked_at?: string | null;
  source_published_at?: string | null;
  source_location?: { page?: number | string; sheet?: string; row?: number | string; workbook_url?: string };
  verification?: string;
  category?: string;
  search_aliases?: string[];
  lifecycle?: ContestLifecycle;
  details?: LegacyNoticeDetails | IngestionV2NoticeDetails | null;
}

export interface ValidationProgress {
  state: 'extraction_pending' | 'validation_pending' | 'validation_unresolved' | 'validation_rejected' | 'boundary_unresolved' | 'projection_pending' | 'complete';
  accepted_pages: number; rejected_pages: number; unresolved_pages: number; pending_pages: number;
  queue_state: 'running' | 'queued' | 'dead' | 'idle'; scheduled_retry_at: number | null;
  total_pages: number; rejected_page_numbers: number[]; unresolved_page_numbers: number[]; revision: string; checked_at: number | null;
}

export interface Discovery {
  id: string; title: string; institution: string | null; institution_unconfirmed?: boolean; status: string; source_url: string; notice_id: string | null;
  ingestion_version?: number;
  processing_status: string; profile_analysis_allowed: false;
  document_counts: { inventoried: number; downloaded: number; inspected: number; processed: number };
  documents: { url: string; kind: string; priority: number; label?: string; title?: string;
    triage_status: string | null; extraction_status: string | null; analysis_on_demand: boolean;
    fetch?: { state: string; outcome: string; category: string | null; resolved_url?: string };
    validation_progress?: ValidationProgress;
    first_page?: { page: number; text: string; engine: string } }[];
  timeline?: { url: string; published_at: string | null; sort_date: string | null }[];
  unresolved_documents?: { total: number; items: { url: string; title: string; reason: string }[] };
}

export interface DiscoveryProgress { id: string; source_url: string; documents: { url: string; validation_progress: ValidationProgress }[]; content_available: false; profile_analysis_allowed: false }

export interface DiscoveryPage { items: Discovery[]; next_cursor: string | null }

/** Account-selected ingestion evidence; processing totals never certify complete coverage. */
export interface IngestionCoverage {
  selected_sources: number; configured_sources: number; national_coverage_verified: false; completeness_basis: string;
  sources: { source_id: string; label: string; channel_id: string | null; route_mode: string;
    reader: { revision: number | null; state: string; current: number };
    last_successful_listing_check: string | null;
    listing: { lane: string; state: string; desired_generation: number; applied_generation: number;
      checked_at: string | null; reason: string | null; window: { from_date: string; to_date: string } | null }[];
    coverage: { stage: string; state: string; reader_revision: number; scope_hash: string; window_key: string; updated_at: number }[];
    gazette_indexing: { by_state: Record<string, number>; basis: string; awaiting_index?: number | null; unaccepted_pages?: number | null; replay_blocked?: Record<string, number> | null } }[];
  gazette_indexing: { total: number; by_state: Record<string, number> };
  discovery_records: { total: number; by_kind: Record<string, number>; by_outcome: Record<string, number> };
  workspaces: { total: number; by_decision?: Record<string, number> };
  resources: { associations: number; distinct_files: number; downloaded_files: number; processing_pending: number;
    refresh_pending: number; by_state: Record<string, number>; file_count_basis: string };
  catalog_publication: { desired_generations: number; applied_generations: number; pending_workspaces: number;
    last_published_at: number | null; timestamp_scope: string; generation_basis: string };
}

export interface CollectionCoverage {
  ingestion_v2?: IngestionCoverage;
  legacy_metrics?: { basis: string };
  search_coverage?: { configured: number; checked: number; unchecked: number; listing_complete: number; failed: number; national_coverage_verified: boolean };
  discovery_health?: { targets: { status: string; targets: number }[];
    providers: { provider_key: string; next_allowed_at: number; last_status: number | null; last_error: string | null }[] };
  candidate_admission?: { action: string; reason: string; count: number }[];
  snapshot_ready?: boolean;
  snapshot_updated_at?: number;
  extraction?: { statuses: { status: string; documents: number; readable_pages: number | null; total_pages: number | null }[]; failed_jobs: number;
    semantic_indexing?: { state: string; documents: number }[];
    pipeline?: { state: string; documents: number }[];
    download_pressure?: { paused: boolean; reason: string | null; pending_documents: number; maximum_pending_documents: number; free_bytes: number; reserve_bytes: number } };
  catalog_revision?: string | null;
  configured_sources?: number;
  gaps?: { source_id: string; label: string; status: 'pending' | 'failed' | 'partial' | 'missing'; limitation: string }[];
  unique_publications: number; isolated_acts: number; unique_documents: number; extracted_documents: number;
  identified_contests: number; confirmed_it_leads: number; published_contests: number; pending_review_contests: number;
  review_reasons: Record<string, number>;
  sources: { source_id: string; unique_publications: number; unique_documents: number; extracted_documents: number;
    label?: string;
    pending_parents: number; last_checked_at: string | null;
    document_statuses?: Record<string, number>;
    pending_downloads?: number;
    search_window?: { start_date?: string; end_date?: string; listing_complete?: boolean; pages_processed?: number; failure?: string | null };
    backfill: { windows_completed?: number; windows_total?: number; complete?: boolean } | null }[];
}

export type RegionalScope = 'federal' | 'state' | 'municipal';
export type GovernmentBranch = 'executive' | 'legislative' | 'judiciary' | 'independent';

export interface RegionalState {
  code: string; name: string; cities: { id: string; name: string }[];
}

export interface RegionalPreferences {
  scopes: RegionalScope[]; states: RegionalState[]; branches: GovernmentBranch[];
  search_terms: string[]; role_terms: string[]; configured: boolean; updated_at: string | null;
}

export interface ResearchReference {
  label: string; generated_at: string; search_terms: string[]; role_terms: string[]; limitation: string;
  provenance: { label: string; url: string; sha256: string }[];
}

export interface SourceReference {
  generated_at: string;
  national_summary: { states: number; municipalities: number; sources: number; municipalities_with_discovered_sources: number; complete: boolean };
  items: { id: string; label: string; url: string; branch: GovernmentBranch; kind: string;
    provenance_url: string; status: string; collection_status: string; definition: SourceDefinition | null;
    authority_status?: string; protocol_validation?: { status: string; validator_version?: number } }[];
  coverage: { jurisdiction: RegionalScope; territory: string | null; branch: GovernmentBranch; status: string; source_count: number; verified_collection: boolean }[];
}

export interface StateDirectoryEntry { id: string; code: string; name: string }
export interface CityDirectoryEntry { id: string; name: string; state_code: string }

export interface OfficialDocument {
  processing_coverage?: { status: 'complete' | 'partial' | 'quarantined'; accepted_pages: number; total_pages: number };
  id: string; url: string; title: string; kind?: string; status: string; extracted_pages: number;
  relationship?: 'same_contest' | 'similar' | null;
  text_normalization?: { code: string; nul_replacements: number; unpaired_surrogate_replacements: number; surrogate_pairs_decoded: number };
  published_at?: string | null;
}

export interface SourceDefinition {
  registry_id?: string;
  id: string; label: string; url: string; adapter: 'html' | 'json' | 'spreadsheet' | 'form';
  jurisdiction: RegionalScope; branch: GovernmentBranch; role: 'gazette' | 'institution' | 'authorization' | 'organizer';
  geography: { jurisdiction: RegionalScope; state: string | null; municipality_id: string | null; state_name?: string };
  allowed_hosts: string[]; path_prefix: string; config: Record<string, unknown>; enabled: boolean; coverage?: string;
}

export interface StudyDocument {
  id: string;
  title: string;
  extracted_pages: number;
  status: string;
}

export interface ChatReply {
  answer: string;
  citations: { document_id: string; title: string; page: number | string | null; source_url?: string }[];
  context_notice?: string | null;
  unsupported_citations: boolean;
  retrieval_mode?: 'hybrid' | 'keyword';
  evidence?: { document_id: string; title: string; page: number | string | null; text: string;
    url?: string; text_sha256: string; extraction_method?: string }[];
}

export interface SourceRun {
  id: number; source_id: string; source: string; status: string; checked_at: string; url: string; sha256: string | null; limitation: string | null;
  sweep_complete?: boolean;
  resource_inventory?: { resources_observed: number; pending_downloads: number;
    listing_complete: boolean; collection_complete: boolean };
  search_batch?: { pages_processed: number; total_pages: number | null; listing_complete: boolean };
  document_batch?: { offset: number; processed: number; total_candidates: number; next_offset: number };
}

export interface SourceStatus {
  source_id: string;
  last_attempt: SourceRun | null;
  last_success: SourceRun | null;
  document_retries?: { url: string; attempts: number; next_retry_at: string }[];
}

export interface SourceChange {
  id: number; source_id: string; run_id: number; url: string; change: 'new' | 'changed';
  previous_sha256: string | null; sha256: string; checked_at: string;
}

export interface Observation {
  id: number; run_id: number; title: string; url: string; published_at: string | null; excerpt: string; page: number | null; institution: string | null;
  sheet?: string; row?: number | string; workbook_url?: string;
  documents?: { url: string; status: string; error?: string; text_normalization?: OfficialDocument['text_normalization']; evidence: { kind: string; page: number | null; passage: string }[] }[];
  document_errors?: { url: string; error: string }[];
  assessment?: { category: string; missing: string[]; fields: Record<string, unknown>; auto_publish: boolean };
}

export interface Catalog {
  items: CatalogItem[];
  catalog_pending?: boolean;
  last_published_at: string | null;
  catalog_revision?: string;
  catalog_window?: { years: number; from_date: string; as_of: string };
}

export interface RegistrySource {
  id: string; revision: number; label: string; url: string; provenance_url: string;
  authority_status: 'pending' | 'seeded' | 'approved' | 'rejected';
  jurisdiction: RegionalScope; branch: GovernmentBranch; location_name?: string; collector_ready?: boolean;
  geography: { jurisdiction: RegionalScope; state: string | null; municipality_id: string | null };
  definition: SourceDefinition | null; proposed_definition?: SourceDefinition;
  protocol_validation?: { status: string; reason?: string; validator_version?: number; checked_at?: number;
    historical_coverage_verified: boolean; listing_archive?: string; pages?: { url: string; archive_key: string }[];
    samples: { url: string; status: string; excerpt?: string; archive_key: string }[];
    errors: (string | { url: string; type: string; message?: string; http_status: number | null })[] };
  automatic_repair?: { status: string; model: string; checked_at: number; decision?: { reason: string };
    candidates: { url: string; label: string; observed_on: string }[];
    pages: { url: string; archive_key: string }[]; errors?: { type: string; message?: string }[] };
  discovery_evidence?: { official_link?: { url: string; archive_key: string }; website_lookup?: { url: string; provenance_url: string } };
  agent_assessment?: { model: string; official: boolean; scope_matches: boolean; reason: string; evidence_quote: string; observed_link: boolean; checked_at: number; evidence: { url: string; archive_key: string } };
  authority_review?: { reviewer: string; note: string; evidence_url: string; reviewed_at: string };
}

export interface SourceDecisionBody {
  expected_revision: number; action: 'approve' | 'reject'; note: string; institution?: string; evidence_url?: string;
  identity_confirmed?: boolean; jurisdiction?: RegionalScope; branch?: GovernmentBranch; state?: string | null; municipality_id?: string | null;
}

export interface RegistryPage {
  items: RegistrySource[]; next_cursor: string | null; summary: { authority_status: string; count: number }[];
}

function coverageObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function coverageCount(value: unknown): boolean { return Number.isSafeInteger(value) && (value as number) >= 0; }
function coverageCounts(value: unknown): boolean { return coverageObject(value) && Object.values(value).every(coverageCount); }
function coverageTime(value: unknown): boolean { return value === null || (typeof value === 'number' && Number.isFinite(value) && value >= 0); }

function coverageDate(value: unknown): boolean { return value === null || (typeof value === 'string' && Number.isFinite(Date.parse(value))); }

function validIngestionSource(value: unknown): boolean {
  if (!coverageObject(value) || typeof value.source_id !== 'string' || !value.source_id || typeof value.label !== 'string'
    || !(value.channel_id === null || typeof value.channel_id === 'string') || !['v2', 'shadow', 'paused'].includes(value.route_mode as string)
    || !coverageObject(value.reader) || !(value.reader.revision === null || coverageCount(value.reader.revision))
    || typeof value.reader.state !== 'string' || ![0, 1].includes(value.reader.current as number)
    || !coverageDate(value.last_successful_listing_check) || !coverageObject(value.gazette_indexing)
    || !coverageCounts(value.gazette_indexing.by_state) || typeof value.gazette_indexing.basis !== 'string'
    || (value.gazette_indexing.awaiting_index != null && !coverageCount(value.gazette_indexing.awaiting_index))
    || (value.gazette_indexing.unaccepted_pages != null && !coverageCount(value.gazette_indexing.unaccepted_pages))
    || (value.gazette_indexing.replay_blocked != null && !coverageCounts(value.gazette_indexing.replay_blocked))) return false;
  return Array.isArray(value.listing) && value.listing.every(item => coverageObject(item)
    && typeof item.lane === 'string' && typeof item.state === 'string' && coverageCount(item.desired_generation)
    && coverageCount(item.applied_generation) && coverageDate(item.checked_at) && (item.reason === null || typeof item.reason === 'string')
    && (item.window === null || (coverageObject(item.window) && typeof item.window.from_date === 'string' && typeof item.window.to_date === 'string')))
    && Array.isArray(value.coverage) && value.coverage.every(item => coverageObject(item) && typeof item.stage === 'string'
      && typeof item.state === 'string' && coverageCount(item.reader_revision) && typeof item.scope_hash === 'string'
      && typeof item.window_key === 'string' && coverageTime(item.updated_at) && item.updated_at !== null);
}

function validateCollectionCoverage(value: unknown): CollectionCoverage {
  if (!coverageObject(value)) throw new Error('Resumo da coleta inválido.');
  const v2 = value.ingestion_v2;
  if (v2 !== undefined) {
    if (!coverageObject(v2) || !coverageCount(v2.selected_sources) || !coverageCount(v2.configured_sources)
      || v2.national_coverage_verified !== false || typeof v2.completeness_basis !== 'string'
      || !Array.isArray(v2.sources) || !v2.sources.every(validIngestionSource) || v2.sources.length !== v2.selected_sources
      || !coverageObject(v2.gazette_indexing) || !coverageCount(v2.gazette_indexing.total) || !coverageCounts(v2.gazette_indexing.by_state)
      || !coverageObject(v2.discovery_records) || !coverageCount(v2.discovery_records.total)
      || !coverageCounts(v2.discovery_records.by_kind) || !coverageCounts(v2.discovery_records.by_outcome)
      || !coverageObject(v2.workspaces) || !coverageCount(v2.workspaces.total)
      || (v2.workspaces.by_decision !== undefined && (!coverageCounts(v2.workspaces.by_decision)
        || Object.values(v2.workspaces.by_decision as Record<string, number>).reduce((sum, count) => sum + count, 0) !== v2.workspaces.total))
      || !coverageObject(v2.resources)
      || !['associations', 'distinct_files', 'downloaded_files', 'processing_pending', 'refresh_pending'].every(key => coverageCount(v2.resources && (v2.resources as Record<string, unknown>)[key]))
      || !coverageCounts(v2.resources.by_state) || typeof v2.resources.file_count_basis !== 'string'
      || !coverageObject(v2.catalog_publication)
      || !['desired_generations', 'applied_generations', 'pending_workspaces'].every(key => coverageCount(v2.catalog_publication && (v2.catalog_publication as Record<string, unknown>)[key]))
      || !coverageTime(v2.catalog_publication.last_published_at)
      || typeof v2.catalog_publication.timestamp_scope !== 'string' || typeof v2.catalog_publication.generation_basis !== 'string') {
      throw new Error('Resumo da ingestão inválido.');
    }
  }
  return value as unknown as CollectionCoverage;
}

const base = import.meta.env.VITE_API_BASE_URL || '';

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${base}${path}`, { credentials: 'include', ...options });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body && typeof body.detail === 'string' ? body.detail : `Não foi possível concluir a operação (${response.status}).`;
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

function validateCatalog(value: unknown): Catalog {
  if (!value || typeof value !== 'object') throw new Error('Catálogo inválido.');
  const catalog = value as Record<string, unknown>;
  if (!Array.isArray(catalog.items) || !(catalog.last_published_at === null || typeof catalog.last_published_at === 'string')) {
    throw new Error('Catálogo inválido.');
  }
  if (catalog.catalog_revision !== undefined && typeof catalog.catalog_revision !== 'string') throw new Error('Revisão do catálogo inválida.');
  if (catalog.catalog_pending !== undefined && typeof catalog.catalog_pending !== 'boolean') throw new Error('Situação da publicação inválida.');
  if (catalog.catalog_window !== undefined) {
    const window = catalog.catalog_window as Record<string, unknown>;
    if (!window || typeof window !== 'object' || typeof window.years !== 'number' ||
        !Number.isInteger(window.years) || window.years < 1 ||
        typeof window.from_date !== 'string' || typeof window.as_of !== 'string') throw new Error('Período do catálogo inválido.');
  }
  for (const entry of catalog.items) {
    if (!entry || typeof entry !== 'object') throw new Error('Item de catálogo inválido.');
    const item = entry as Record<string, unknown>;
    for (const field of ['profile_analysis_allowed', 'location_unconfirmed', 'branch_unconfirmed']) {
      if (item[field] !== undefined && typeof item[field] !== 'boolean') throw new Error('Elegibilidade do concurso inválida.');
    }
    if (item.branch !== undefined && !['executive', 'legislative', 'judiciary', 'independent'].includes(String(item.branch))) throw new Error('Poder do concurso inválido.');
    if (!['id', 'title', 'institution', 'jurisdiction', 'status', 'role_status', 'source_url'].every(key => typeof item[key] === 'string') ||
        !['federal', 'state', 'municipal'].includes(String(item.jurisdiction)) || !['workplace', 'regime'].every(key => item[key] === null || typeof item[key] === 'string')) {
      throw new Error('Item de catálogo inválido.');
    }
    if (item.registration_deadline !== undefined && item.registration_deadline !== null && typeof item.registration_deadline !== 'string') throw new Error('Prazo inválido.');
    if (item.revision !== undefined && (!Number.isSafeInteger(item.revision) || (item.revision as number) < 0)) throw new Error('Revisão inválida.');
    if (item.history !== undefined && (!Array.isArray(item.history) || item.history.some(entry =>
      !entry || typeof entry !== 'object' || !['title', 'status', 'source_url', 'recorded_at'].every(key => typeof entry[key] === 'string') ||
      !(entry.registration_deadline === null || typeof entry.registration_deadline === 'string')))) throw new Error('Histórico inválido.');
    if (item.details !== undefined && item.details !== null) {
      validateNoticeDetails(item.details, item.id as string);
      if ((item.details as Record<string, unknown>).ingestion_version === 2 && !validV2Source(item.source_url)) throw new Error('Evidência de ingestão inválida.');
    }
    if (item.search_aliases !== undefined && (!Array.isArray(item.search_aliases) || item.search_aliases.some(alias => typeof alias !== 'string'))) throw new Error('Siglas de busca inválidas.');
    if (item.lifecycle !== undefined) validateLifecycle(item.lifecycle);
  }
  return value as Catalog;
}

function validSource(value: unknown): boolean {
  if (typeof value !== 'string') return false;
  try { return ['https:', 'http:'].includes(new URL(value).protocol); }
  catch { return false; }
}

function validateLifecycle(value: unknown): void {
  if (!value || typeof value !== 'object') throw new Error('Situação do concurso inválida.');
  const lifecycle = value as Record<string, unknown>;
  if (!['authorized', 'published', 'registration_open', 'registration_closed', 'exam_completed', 'finalized'].includes(String(lifecycle.stage)) ||
      typeof lifecycle.as_of !== 'string' || !['official_authorization', 'official_opening_notice', 'official_registration_dates', 'official_registration_deadline', 'official_registration_status', 'reviewed_status', 'elapsed_exam_date', 'official_exam_completion', 'official_final_homologation'].includes(String(lifecycle.basis)) ||
      !['registration_opens_at', 'registration_closes_at', 'exam_date'].every(key => lifecycle[key] === null || typeof lifecycle[key] === 'string') ||
      (lifecycle.exam_dates !== undefined && (!Array.isArray(lifecycle.exam_dates) || lifecycle.exam_dates.some(value => typeof value !== 'string'))) ||
      !Array.isArray(lifecycle.unknown_fields) || lifecycle.unknown_fields.some(field => typeof field !== 'string') ||
      (lifecycle.exam_completion_unconfirmed !== undefined && typeof lifecycle.exam_completion_unconfirmed !== 'boolean') ||
      (lifecycle.schedule_interrupted !== undefined && typeof lifecycle.schedule_interrupted !== 'boolean') ||
      (lifecycle.conflicts !== undefined && (!Array.isArray(lifecycle.conflicts) || lifecycle.conflicts.some(field => typeof field !== 'string')))) throw new Error('Situação do concurso inválida.');
  const groups: unknown[] = [];
  if (lifecycle.evidence !== undefined) {
    if (!lifecycle.evidence || typeof lifecycle.evidence !== 'object') throw new Error('Evidência da situação inválida.');
    const evidence = lifecycle.evidence as Record<string, unknown>;
    groups.push(...['registration_opening', 'registration_deadline', 'exam_schedule', 'exam_completion', 'finalization'].map(key => evidence[key]));
  }
  if (lifecycle.interruption_evidence !== undefined) groups.push(lifecycle.interruption_evidence);
  for (const passages of groups) {
    if (!Array.isArray(passages) || passages.some(passage => !passage || typeof passage !== 'object' ||
        !validSource(passage.source_url) || typeof passage.passage !== 'string' ||
        !(passage.page === null || typeof passage.page === 'number' || typeof passage.page === 'string') ||
        (passage.value !== undefined && typeof passage.value !== 'string') ||
        (passage.precision !== undefined && !['day', 'minute'].includes(passage.precision)))) throw new Error('Evidência da situação inválida.');
  }
}

function validateProcessingCoverage(value: unknown): void {
  if (!value || typeof value !== 'object') throw new Error('Cobertura do documento inválida.');
  const coverage = value as Record<string, unknown>;
  if (!['complete', 'partial', 'quarantined'].includes(String(coverage.status)) ||
      !Number.isSafeInteger(coverage.accepted_pages) || !Number.isSafeInteger(coverage.total_pages) ||
      (coverage.total_pages as number) < 1 || (coverage.accepted_pages as number) < 0 ||
      (coverage.accepted_pages as number) > (coverage.total_pages as number) ||
      (coverage.status === 'complete' && coverage.accepted_pages !== coverage.total_pages)) {
    throw new Error('Cobertura do documento inválida.');
  }
}

function validateArchiveRefreshIssues(value: unknown): void {
  if (value === undefined) return;
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Pendências de arquivos inválidas.');
  const issues = value as Record<string, unknown>;
  if (!Number.isSafeInteger(issues.total) || (issues.total as number) < 0 || !Array.isArray(issues.items) ||
      issues.items.length > 20 || issues.items.length > (issues.total as number) || issues.items.some(item =>
        !item || typeof item !== 'object' || Array.isArray(item) ||
        !['source_id', 'source_label', 'title'].every(key => typeof item[key] === 'string' && item[key].trim()) ||
        !validSource(item.url) || new URL(item.url).username || new URL(item.url).password ||
        item.reason !== 'archive_missing_or_corrupt' ||
        !Number.isSafeInteger(item.checked_at) || item.checked_at < 0)) throw new Error('Pendências de arquivos inválidas.');
}

function validateHierarchyInvalidations(value: unknown): void {
  if (value === undefined) return;
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Atualizações de fontes inválidas.');
  const issues = value as Record<string, unknown>;
  if (!Number.isSafeInteger(issues.total) || (issues.total as number) < 0 || !Array.isArray(issues.items) ||
      issues.items.length > 20 || issues.items.length > (issues.total as number) || issues.items.some(item =>
        !item || typeof item !== 'object' || Array.isArray(item) ||
        !['source_id', 'source_label'].every(key => typeof item[key] === 'string' && item[key].trim()) ||
        typeof item.url !== 'string' || !validSource(item.url) || new URL(item.url).username || new URL(item.url).password ||
        !['hierarchy_parent_changed', 'hierarchy_projection_pending'].includes(item.reason) ||
        !Number.isSafeInteger(item.checked_at) || item.checked_at < 0)) throw new Error('Atualizações de fontes inválidas.');
}

function validateNoticeDetails(value: unknown, itemId: string): void {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Evidência do edital inválida.');
  const details = value as Record<string, unknown>;
  if (details.branch !== undefined && !['executive', 'legislative', 'judiciary', 'independent'].includes(String(details.branch))) throw new Error('Poder do concurso inválido.');
  if (details.geography !== undefined) validateGeographicEvidence(details.geography);
  if (details.processing_coverage !== undefined) validateProcessingCoverage(details.processing_coverage);
  if (details.ingestion_version !== undefined) {
    validateV2NoticeDetails(details, itemId);
    return;
  }
  // Regional classification also exists before an opening notice has been published.
  if (!['notice_id', 'notice_url', 'notice_sha256', 'banca', 'it_roles', 'diary_origin'].some(field => field in details)) return;
  if (!(details.notice_id === null || typeof details.notice_id === 'string') || !validSource(details.notice_url) ||
      !Array.isArray(details.it_roles) || details.it_roles.some(role => !role || typeof role !== 'object' ||
        typeof role.title !== 'string' || !validSource(role.source_url))) throw new Error('Evidência do edital inválida.');
  if (details.banca !== null && (!details.banca || typeof details.banca !== 'object' ||
      typeof (details.banca as Record<string, unknown>).name !== 'string' ||
      !validSource((details.banca as Record<string, unknown>).source_url))) throw new Error('Banca inválida.');
  if (details.diary_origin !== null && (!details.diary_origin || typeof details.diary_origin !== 'object')) throw new Error('Origem no diário inválida.');
  const origin = details.diary_origin as Record<string, unknown> | null;
  if (origin?.act_url !== undefined && !validSource(origin.act_url)) throw new Error('Origem no diário inválida.');
}

function validV2Source(value: unknown): boolean {
  if (!validSource(value)) return false;
  const url = new URL(value as string);
  return url.protocol === 'https:' && !url.username && !url.password;
}

function validEvidenceIdentifier(value: unknown): boolean {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= 240;
}

function validateV2NoticeDetails(details: Record<string, unknown>, itemId: string): void {
  const identity = details.identity_evidence as Record<string, unknown> | null;
  if (details.ingestion_version !== 2 || details.workspace_id !== itemId || !validEvidenceIdentifier(details.workspace_id) ||
      !(details.notice_id === null || typeof details.notice_id === 'string' && /^\d+\/(?:19|20)\d{2}$/.test(details.notice_id)) ||
      !(details.institution_id === null || validEvidenceIdentifier(details.institution_id)) ||
      !(details.original_published_at === null || typeof details.original_published_at === 'string' && Number.isFinite(Date.parse(details.original_published_at))) ||
      !identity || typeof identity !== 'object' || Array.isArray(identity) ||
      !['source_id', 'registry_id', 'record_key'].every(key => validEvidenceIdentifier(identity[key])) ||
      !Number.isSafeInteger(identity.record_revision) || (identity.record_revision as number) < 1 ||
      !Array.isArray(details.it_roles) || details.it_roles.length > 10000 || details.it_roles.some(role =>
        !role || typeof role !== 'object' || Array.isArray(role) ||
        typeof role.title !== 'string' || !role.title.trim() || typeof role.passage !== 'string' || !role.passage.trim() ||
        !validV2Source(role.source_url) || !Number.isSafeInteger(role.page) || role.page < 1 ||
        !validEvidenceIdentifier(role.unit_key) || !['sha256', 'text_sha256'].every(key =>
          typeof role[key] === 'string' && /^[a-f0-9]{64}$/.test(role[key])))) throw new Error('Evidência de ingestão inválida.');
  if (details.notice_url !== undefined && details.notice_url !== null && !validV2Source(details.notice_url)) throw new Error('Evidência do edital inválida.');
  if (details.banca !== undefined && details.banca !== null) {
    const banca = details.banca as Record<string, unknown>;
    if (!banca || typeof banca !== 'object' || Array.isArray(banca) || typeof banca.name !== 'string' ||
        !banca.name.trim() || !validV2Source(banca.source_url)) throw new Error('Banca inválida.');
  }
  if (details.diary_origin !== undefined && details.diary_origin !== null) {
    const origin = details.diary_origin as Record<string, unknown>;
    if (!origin || typeof origin !== 'object' || Array.isArray(origin) ||
        ['act_url', 'edition_url'].some(key => origin[key] !== undefined && !validV2Source(origin[key]))) throw new Error('Origem no diário inválida.');
  }
}

function validateGeographicEvidence(value: unknown): void {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Geografia do concurso inválida.');
  const geography = value as Record<string, unknown>;
  if (geography.jurisdiction !== undefined && !['federal', 'state', 'municipal'].includes(String(geography.jurisdiction))) throw new Error('Geografia do concurso inválida.');
  for (const field of ['state', 'state_code']) {
    const code = geography[field];
    if (code !== undefined && code !== null && (typeof code !== 'string' || !/^[A-Z]{2}$/.test(code))) throw new Error('Geografia do concurso inválida.');
  }
  const municipality = geography.municipality_id;
  if (municipality !== undefined && municipality !== null && (typeof municipality !== 'string' || !/^\d{7}$/.test(municipality))) throw new Error('Geografia do concurso inválida.');
}

function validateRegions(value: unknown): RegionalPreferences {
  if (!value || typeof value !== 'object') throw new Error('Configuração regional inválida.');
  const preferences = value as Record<string, unknown>;
  if (!Array.isArray(preferences.scopes) || preferences.scopes.some(scope => !['federal', 'state', 'municipal'].includes(String(scope))) ||
      new Set(preferences.scopes).size !== preferences.scopes.length || !Array.isArray(preferences.states) || preferences.states.length > 3 ||
      typeof preferences.configured !== 'boolean' || !(preferences.updated_at === null || typeof preferences.updated_at === 'string')) throw new Error('Configuração regional inválida.');
  if (!Array.isArray(preferences.branches) || preferences.branches.some(branch => !['executive', 'legislative', 'judiciary', 'independent'].includes(String(branch))) ||
      new Set(preferences.branches).size !== preferences.branches.length ||
      !['search_terms', 'role_terms'].every(field => Array.isArray(preferences[field]) &&
        (preferences[field] as unknown[]).every(term => typeof term === 'string' && term.trim().length > 0))) throw new Error('Configuração de pesquisa inválida.');
  for (const entry of preferences.states) {
    if (!entry || typeof entry !== 'object' || !/^[A-Z]{2}$/.test(entry.code) || typeof entry.name !== 'string' ||
        !Array.isArray(entry.cities) || entry.cities.length > 3 || entry.cities.some((city: { id?: unknown; name?: unknown } | null) =>
          !city || typeof city.id !== 'string' || !/^\d{7}$/.test(city.id) || typeof city.name !== 'string')) throw new Error('Configuração regional inválida.');
  }
  return value as RegionalPreferences;
}

function validateSources(value: unknown): { items: SourceDefinition[] } {
  if (!value || typeof value !== 'object' || !Array.isArray((value as { items?: unknown }).items)) throw new Error('Fontes de pesquisa inválidas.');
  for (const source of (value as { items: Record<string, unknown>[] }).items) {
    if (!source || typeof source !== 'object' || !['id', 'label', 'path_prefix'].every(field => typeof source[field] === 'string') || !validSource(source.url) ||
        !['html', 'json', 'spreadsheet', 'form'].includes(String(source.adapter)) || !['federal', 'state', 'municipal'].includes(String(source.jurisdiction)) ||
        !['executive', 'legislative', 'judiciary', 'independent'].includes(String(source.branch)) || !['gazette', 'institution', 'authorization', 'organizer'].includes(String(source.role)) ||
        typeof source.enabled !== 'boolean' || !Array.isArray(source.allowed_hosts) || source.allowed_hosts.some(host => typeof host !== 'string') ||
        !source.config || typeof source.config !== 'object' || Array.isArray(source.config)) throw new Error('Fonte de pesquisa inválida.');
    validateGeographicEvidence(source.geography);
    const geography = source.geography as Record<string, unknown>;
    if (geography.jurisdiction !== source.jurisdiction || !('state' in geography) || !('municipality_id' in geography)) throw new Error('Geografia da fonte inválida.');
  }
  return value as { items: SourceDefinition[] };
}

function validateResearchReference(value: unknown): ResearchReference {
  if (!value || typeof value !== 'object') throw new Error('Vocabulário de referência inválido.');
  const data = value as Record<string, unknown>;
  if (!['label', 'generated_at', 'limitation'].every(key => typeof data[key] === 'string') ||
      !['search_terms', 'role_terms'].every(key => Array.isArray(data[key]) && (data[key] as unknown[]).every(term => typeof term === 'string' && term.trim())) ||
      !Array.isArray(data.provenance) || data.provenance.some(item => !item || typeof item !== 'object' ||
        typeof item.label !== 'string' || !validSource(item.url) || typeof item.sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(item.sha256))) throw new Error('Vocabulário de referência inválido.');
  return value as ResearchReference;
}

function validateSourceReference(value: unknown): SourceReference {
  if (!value || typeof value !== 'object') throw new Error('Inventário de referência inválido.');
  const data = value as Record<string, unknown>;
  if (!Array.isArray(data.items) || !Array.isArray(data.coverage) || !data.national_summary || typeof data.national_summary !== 'object' || typeof data.generated_at !== 'string') throw new Error('Inventário de referência inválido.');
  for (const item of data.items) {
    if (!item || typeof item !== 'object' || !['id', 'label', 'url', 'kind', 'branch', 'collection_status'].every(key => typeof item[key] === 'string') ||
        !/^https?:\/\//.test(item.url) || !validSource(item.provenance_url)) throw new Error('Canal de referência inválido.');
    if (item.definition !== null) validateSources({ items: [item.definition] });
  }
  return value as SourceReference;
}

function validValidationProgress(value: unknown): boolean {
  if (!value || typeof value !== 'object') return false;
  const progress = value as Record<string, unknown>;
  const counts = ['accepted_pages', 'rejected_pages', 'unresolved_pages', 'pending_pages'];
  if (![...counts, 'total_pages'].every(key => Number.isSafeInteger(progress[key]) && Number(progress[key]) >= 0) ||
      counts.reduce((sum, key) => sum + Number(progress[key]), 0) !== progress.total_pages ||
      !['complete', 'extraction_pending', 'validation_pending', 'validation_unresolved', 'validation_rejected', 'boundary_unresolved', 'projection_pending'].includes(String(progress.state)) ||
      !['running', 'queued', 'dead', 'idle'].includes(String(progress.queue_state)) ||
      !(progress.scheduled_retry_at === null || typeof progress.scheduled_retry_at === 'number' && Number.isFinite(progress.scheduled_retry_at) && progress.scheduled_retry_at >= 0) ||
      typeof progress.revision !== 'string' || !/^[a-f0-9]{64}$/.test(progress.revision) ||
      !(progress.checked_at === null || typeof progress.checked_at === 'number' && Number.isFinite(progress.checked_at) && progress.checked_at >= 0)) return false;
  return ['rejected', 'unresolved'].every(outcome => {
    const pages = progress[`${outcome}_page_numbers`];
    return Array.isArray(pages) && pages.length === progress[`${outcome}_pages`] && new Set(pages).size === pages.length &&
      pages.every(page => Number.isSafeInteger(page) && page > 0);
  });
}

function validateDiscovery(value: unknown): Discovery {
  if (!value || typeof value !== 'object') throw new Error('Descoberta inválida.');
  const item = value as Record<string, unknown>;
  if (!['id', 'title', 'status', 'processing_status'].every(key => typeof item[key] === 'string') ||
      !(item.institution === null || typeof item.institution === 'string') ||
      !validSource(item.source_url) || item.profile_analysis_allowed !== false || !Array.isArray(item.documents) ||
      !item.document_counts || typeof item.document_counts !== 'object') throw new Error('Descoberta inválida.');
  const counts = item.document_counts as Record<string, unknown>;
  if (!['inventoried', 'downloaded', 'inspected', 'processed'].every(key => Number.isSafeInteger(counts[key]) && Number(counts[key]) >= 0)) throw new Error('Progresso da descoberta inválido.');
  if (item.documents.some(document => !document || typeof document !== 'object' || !validSource(document.url) ||
      typeof document.kind !== 'string' || typeof document.analysis_on_demand !== 'boolean' ||
      document.validation_progress !== undefined && !validValidationProgress(document.validation_progress) ||
      document.fetch !== undefined && (!document.fetch || typeof document.fetch !== 'object' ||
        typeof document.fetch.state !== 'string' || typeof document.fetch.outcome !== 'string' ||
        document.fetch.resolved_url !== undefined && !validSource(document.fetch.resolved_url)))) throw new Error('Documento da descoberta inválido.');
  if (item.timeline !== undefined && (!Array.isArray(item.timeline) || item.timeline.some(entry =>
      !entry || !validSource(entry.url) || entry.sort_date !== null && typeof entry.sort_date !== 'string'))) throw new Error('Cronologia inválida.');
  return item as unknown as Discovery;
}

export const api = {
  discoveries: async (after = '') => {
    const result = await request<unknown>(`/api/discoveries?after=${encodeURIComponent(after)}`, { cache: 'no-store' });
    if (!result || typeof result !== 'object') throw new Error('Lista de descobertas inválida.');
    const page = result as Record<string, unknown>;
    if (!Array.isArray(page.items) || page.next_cursor !== null && typeof page.next_cursor !== 'string') throw new Error('Lista de descobertas inválida.');
    return { items: page.items.map(validateDiscovery), next_cursor: page.next_cursor as string | null };
  },
  discovery: async (id: string) => validateDiscovery(await request<unknown>(`/api/discoveries/${encodeURIComponent(id)}`, { cache: 'no-store' })),
  discoveryProgress: async (id: string): Promise<DiscoveryProgress> => {
    const result = await request<DiscoveryProgress>(`/api/discoveries/${encodeURIComponent(id)}/progress`, { cache: 'no-store' });
    if (!result || result.id !== id || !validSource(result.source_url) || result.content_available !== false ||
        result.profile_analysis_allowed !== false || !Array.isArray(result.documents) || result.documents.some(document =>
          !document || !validSource(document.url) || !validValidationProgress(document.validation_progress))) throw new Error('Andamento inválido.');
    return result;
  },
  runtime: () => request<{ agent_enabled: boolean; contest_first: boolean }>('/api/runtime'),
  registryPage: async (authority: string, validation: string, after: string | null, query: string) => {
    const params = new URLSearchParams({ authority, validation, q: query });
    if (after !== null) params.set('after', after);
    const value = await request<RegistryPage>('/api/admin/registry?' + params);
    if (!value || !Array.isArray(value.items) || !Array.isArray(value.summary) || !(value.next_cursor === null || typeof value.next_cursor === 'string') ||
      value.items.some(item => !item || typeof item.id !== 'string' || typeof item.revision !== 'number' || typeof item.url !== 'string' || !item.geography)) throw new Error('Resposta de revisão de fontes inválida.');
    return value;
  },
  decideSource: (id: string, decision: SourceDecisionBody) => request<RegistrySource>(`/api/admin/registry/${encodeURIComponent(id)}/decision`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(decision),
  }),
  revalidateSource: (id: string) => request<{ queued: boolean; message: string }>(`/api/admin/registry/${encodeURIComponent(id)}/revalidate`, { method: 'POST' }),
  sourceEvidenceUrl: (id: string, key: string) => `${base}/api/admin/registry/${encodeURIComponent(id)}/evidence?${new URLSearchParams({ key })}`,
  coverage: async () => validateCollectionCoverage(await request<unknown>('/api/coverage')),
  developmentLogin: () => request<{ username: string }>('/api/auth/development', { method: 'POST' }),
  researchStatus: async () => {
    const value = await request<{ state: string; source_count: number; pending_sources: number; unreadable_sources: number; last_error: string | null; updated_at: number | null;
    ingestion_blocks?: { source_id: string; label: string; url: string; category: string; checked_at: number }[];
    ingestion_issues?: { inspections: { total: number; items: { source_id: string; source_label: string; title: string; url: string; reason: string; checked_at: number }[] };
      container_refreshes?: { total: number; items: { source_id: string; source_label: string; title: string; url: string; reason: 'archive_missing_or_corrupt'; checked_at: number }[] };
      hierarchy_invalidations?: { total: number; items: { source_id: string; source_label: string; url: string;
        reason: 'hierarchy_parent_changed' | 'hierarchy_projection_pending'; checked_at: number }[] };
      file_refreshes: { total: number; items: { source_id: string; source_label: string; url: string; reason: string; checked_at: number }[] } } }>('/api/collection/status');
    validateArchiveRefreshIssues(value.ingestion_issues?.container_refreshes);
    validateHierarchyInvalidations(value.ingestion_issues?.hierarchy_invalidations);
    return value;
  },
  refreshRegions: () => request<{ queued: boolean; source_count: number }>('/api/collection/refresh', { method: 'POST' }),
  catalog: async (view: 'active' | 'followed' | 'history' = 'active') => validateCatalog(await request<unknown>(`/api/catalog?view=${view}`, { cache: 'no-store' })),
  regions: async () => validateRegions(await request<unknown>('/api/preferences/regions')),
  saveRegions: async (preferences: Pick<RegionalPreferences, 'scopes' | 'states' | 'branches'>) => validateRegions(
    await request<unknown>('/api/preferences/regions', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scopes: preferences.scopes, branches: preferences.branches,
        states: preferences.states.map(state => ({ code: state.code, cities: state.cities.map(city => ({ id: city.id })) })) }) })),
  researchSources: async () => validateSources(await request<unknown>('/api/preferences/sources')),
  researchReference: async () => validateResearchReference(await request<unknown>('/api/reference/research')),
  sourceReference: async () => validateSourceReference(await request<unknown>('/api/reference/sources')),
  saveResearchSources: async (items: SourceDefinition[]) => validateSources(await request<unknown>('/api/preferences/sources', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items }),
  })),
  states: async () => {
    const value = await request<{ items: unknown[] }>('/api/regions/states');
    if (!Array.isArray(value?.items) || value.items.some(entry => !entry || typeof entry !== 'object' ||
      !['id', 'code', 'name'].every(key => typeof (entry as Record<string, unknown>)[key] === 'string'))) throw new Error('Lista de estados inválida.');
    return value as { items: StateDirectoryEntry[] };
  },
  cities: async (state: string) => {
    const value = await request<{ items: unknown[] }>(`/api/regions/states/${encodeURIComponent(state)}/cities`);
    if (!Array.isArray(value?.items) || value.items.some(entry => !entry || typeof entry !== 'object' ||
      !['id', 'name', 'state_code'].every(key => typeof (entry as Record<string, unknown>)[key] === 'string'))) throw new Error('Lista de cidades inválida.');
    return value as { items: CityDirectoryEntry[] };
  },
  detail: async (id: string) => validateCatalog({ items: [await request<unknown>(`/api/catalog/${encodeURIComponent(id)}`, { cache: 'no-store' })], last_published_at: null }).items[0],
  officialDocuments: async (id: string) => {
    const result = await request<{ items: OfficialDocument[]; partial?: boolean; evidence_revision?: string }>(`/api/catalog/${encodeURIComponent(id)}/documents`);
    if (!result || !Array.isArray(result.items)) throw new Error('Documentos oficiais inválidos.');
    if (result.evidence_revision !== undefined && (typeof result.evidence_revision !== 'string' || !/^[a-f0-9]{64}$/.test(result.evidence_revision))) throw new Error('Versão das evidências inválida.');
    if (result.partial !== undefined && typeof result.partial !== 'boolean') throw new Error('Cobertura do acervo inválida.');
    for (const document of result.items) {
      if (document.processing_coverage !== undefined) validateProcessingCoverage(document.processing_coverage);
    }
    return result;
  },
  saved: async () => {
    const value = await request<unknown>('/api/saved');
    if (!value || typeof value !== 'object' || !Array.isArray((value as { items?: unknown }).items) ||
        (value as { items: unknown[] }).items.some(item => typeof item !== 'string')) throw new Error('Concursos acompanhados inválidos.');
    return value as { items: string[] };
  },
  save: (opportunity_id: string) => request<{ ok: boolean }>('/api/saved', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ opportunity_id }),
  }),
  unsave: (opportunity_id: string) => request<{ ok: boolean }>(`/api/saved/${encodeURIComponent(opportunity_id)}`, { method: 'DELETE' }),
  fetchHistory: (opportunity_id: string) => request<{ queued: boolean; limitation: string }>('/api/admin/history', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ opportunity_id }),
  }),
  login: (username: string, password: string) => request<{ username: string }>('/api/auth/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password }),
  }),
  logout: () => request<unknown>('/api/auth/logout', { method: 'POST' }),
  sourceRuns: () => request<{ items: SourceRun[] }>('/api/admin/source-runs'),
  sources: () => request<{ items: SourceDefinition[] }>('/api/admin/sources'),
  sourceStatus: () => request<{ items: SourceStatus[] }>('/api/admin/source-status'),
  sourceChanges: () => request<{ items: SourceChange[] }>('/api/admin/source-changes'),
  observations: (before_id?: number) => request<{ items: Observation[]; next_cursor: number | null }>(
    '/api/admin/observations' + (before_id === undefined ? '' : `?before_id=${before_id}`)),
  reviewTargets: () => request<{ items: CatalogItem[] }>('/api/admin/opportunities'),
  review: (data: { observation_id: number; evidence_document_url: string; opportunity_id?: string; expected_revision?: number; title: string; institution: string; jurisdiction: string; state_code?: string | null; municipality_id?: string | null; status: string; role_status: string; workplace: string | null; regime: string; selection_kind: string; registration_deadline?: string | null }) => request<CatalogItem>('/api/admin/review', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  }),
  refresh: (source_id: string, lookback_days = 7) => request<{ queued: boolean; limitation: string }>('/api/admin/refresh', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source_id, lookback_days }),
  }),
  me: () => request<{ username: string }>('/api/auth/me'),
  profile: () => request<{ profile_text: string }>('/api/profile'),
  documents: () => request<{ items: StudyDocument[] }>('/api/documents'),
  upload: (file: File) => request<StudyDocument & { status: string }>('/api/documents', {
    method: 'POST', headers: { 'Content-Type': 'application/pdf', 'X-Document-Title': encodeURIComponent(file.name) }, body: file,
  }),
  extract: (id: string) => request<{ id: string; status: string; extracted_pages: number }>(`/api/documents/${encodeURIComponent(id)}/extract`, { method: 'POST' }),
  deleteDocument: (id: string) => request<{ ok: boolean }>(`/api/documents/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  chat: (question: string, document_ids: string[], include_profile: boolean, opportunity_id: string | null, official_document_ids: string[] | null = null) => request<ChatReply>('/api/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, document_ids, include_profile, opportunity_id, official_document_ids }),
  }),
  chatWorkspace: (question: string, workspace_id: string, document_ids: string[]) => request<ChatReply>('/api/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, workspace_id, document_ids, include_profile: false }),
  }),
  saveProfile: (profile_text: string) => request<{ profile_text: string }>('/api/profile', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profile_text }),
  }),
};

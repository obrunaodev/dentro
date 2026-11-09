import React, { useEffect, useRef, useState } from 'react';
import { api, type CollectionCoverage as Coverage, type RegionalPreferences } from './api';
import { IngestionCoverage } from './ingestion-coverage';
import { governmentBranches, regionalScopes } from './regions';

/** Show the actual collection funnel separately from the number of eligible contests. */
export function CollectionCoverage({ onCatalogChange, catalogRevision, preferences }: {
  onCatalogChange: () => void; catalogRevision?: string | null; preferences?: RegionalPreferences | null;
}) {
  const [coverage, setCoverage] = useState<Coverage | null>(null);
  const [error, setError] = useState(false);
  const previousRevision = useRef<string | null | undefined>(catalogRevision);
  const catalogChanged = useRef(onCatalogChange);
  catalogChanged.current = onCatalogChange;
  useEffect(() => {
    let active = true;
    let pending = false;
    async function update() {
      if (pending) return;
      pending = true;
      try {
        const result = await api.coverage();
        if (!active) return;
        if (catalogRevisionChanged(previousRevision.current, result.catalog_revision)) catalogChanged.current();
        previousRevision.current = result.catalog_revision;
        setCoverage(result); setError(false);
      } catch { if (active) setError(true); }
      finally { pending = false; }
    }
    void update();
    const timer = setInterval(() => void update(), 30000);
    return () => { active = false; clearInterval(timer); };
  }, []);
  if (error && !coverage) return <p className="detail-note" role="status">Situação da coleta temporariamente indisponível.</p>;
  if (!coverage) return <p className="detail-note" role="status">Consultando cobertura das fontes…</p>;
  if (coverage.snapshot_ready === false) return <p className="detail-note" role="status">Preparando o resumo da coleta em segundo plano. O catálogo continua disponível.</p>;
  const backfills = coverage.sources.flatMap(source => source.backfill ? [source.backfill] : []);
  const total = backfills.reduce((sum, progress) => sum + (progress.windows_total || 0), 0);
  const done = backfills.reduce((sum, progress) => sum + (progress.windows_completed || 0), 0);
  return <section className="collection-coverage" aria-label="Cobertura da coleta">
    {coverage.ingestion_v2 && <IngestionCoverage coverage={coverage.ingestion_v2} />}
    <details open={!(coverage.ingestion_v2 && coverage.ingestion_v2.selected_sources > 0)}><summary>{coverage.ingestion_v2 ? 'Coleta anterior · contagens separadas da ingestão atual' : 'Do diário oficial ao edital'}</summary>
    <div className="eyebrow">{coverage.ingestion_v2 ? 'ACERVO DO FLUXO ANTERIOR' : 'DO DIÁRIO OFICIAL AO EDITAL'}</div>
    <div className="coverage-counts">
      <div><strong>{coverage.unique_publications}</strong><span>PUBLICAÇÕES ÚNICAS</span></div>
      <div><strong>{coverage.unique_documents}</strong><span>DOCUMENTOS COLETADOS</span></div>
      <div><strong>{coverage.confirmed_it_leads}</strong><span>PUBLICAÇÕES COM CARGOS IDENTIFICADOS</span></div>
      <div><strong>{coverage.published_contests}</strong><span>CONCURSOS NO CATÁLOGO</span></div>
    </div>
    <p>A coleta consulta suas fontes cadastradas e os links oficiais observados nelas. Cada concurso reúne as evidências confirmadas nas fontes; os números não comprovam cobertura de todos os órgãos.</p>
    {coverage.search_coverage && <p>Busca nas fontes configuradas: {coverage.search_coverage.checked} de {coverage.search_coverage.configured} com consulta registrada · {coverage.search_coverage.listing_complete} com paginação concluída na última consulta · {coverage.search_coverage.unchecked} ainda sem consulta · {coverage.search_coverage.failed} com falha. Isso não comprova cobertura nacional.</p>}
    {coverage.discovery_health?.providers.filter(provider => provider.last_status === 429).map(provider => <p role="status" key={provider.provider_key}>Descoberta de sites limitada pelo provedor {provider.provider_key}: HTTP 429. Nova tentativa permitida a partir de {new Date(provider.next_allowed_at * 1000).toLocaleString('pt-BR')}; a descoberta pelos portais oficiais conhecidos continua.</p>)}
    {coverage.snapshot_updated_at !== undefined && <p>Resumo de cobertura atualizado em {new Date(coverage.snapshot_updated_at * 1000).toLocaleString('pt-BR')}. A leitura dos PDFs é acompanhada separadamente.</p>}
    {coverage.candidate_admission && <p>Triagem do acervo compartilhado: {coverage.candidate_admission.filter(item => item.action === 'exclude').reduce((sum, item) => sum + item.count, 0)} registros dispensaram expansão de documentos por prazo, situação ou data. Metadados incompletos continuam para inspeção; esses números não representam concursos ativos.</p>}
    {coverage.extraction && <div aria-label="Processamento de PDFs">
      <p>PDFs oficiais do acervo compartilhado: {coverage.extraction.statuses.filter(item => item.status === 'extracted').reduce((sum, item) => sum + item.documents, 0)} com leitura concluída · {coverage.extraction.statuses.filter(item => item.status !== 'extracted').reduce((sum, item) => sum + item.documents, 0)} com processamento pendente ou incompleto.</p>
      {coverage.extraction.failed_jobs > 0 && <p role="status">{coverage.extraction.failed_jobs} documentos atingiram o limite de tentativas. A extração precisa de correção técnica; não serão tratados como totalmente lidos.</p>}
      <DocumentProcessingNotices extraction={coverage.extraction} />
      {!!coverage.extraction.semantic_indexing?.length && <p>Busca por significado: {coverage.extraction.semantic_indexing.filter(item => item.state === 'succeeded').reduce((sum, item) => sum + item.documents, 0)} documentos preparados · {coverage.extraction.semantic_indexing.filter(item => item.state === 'queued' || item.state === 'running').reduce((sum, item) => sum + item.documents, 0)} aguardando ou em processamento · {coverage.extraction.semantic_indexing.filter(item => item.state === 'dead').reduce((sum, item) => sum + item.documents, 0)} com falha. A busca por termos continua disponível.</p>}
    </div>}
    <details><summary>Períodos consultados e leitura por fonte</summary>
      <p>O período informa a busca executada, não comprova que todas as edições existentes foram encontradas.</p>
      {coverage.sources.map(source => <div className="run-row" key={source.source_id}>
        <strong>{source.label || source.source_id}</strong>
        <span>{source.search_window?.start_date ? `${source.search_window.start_date} a ${source.search_window.end_date}` : 'Período não informado pela fonte'}</span>
        <p>{source.search_window?.listing_complete === true ? 'Paginação da busca concluída' : 'Conclusão da busca ainda não comprovada'} · {source.extracted_documents}/{source.unique_documents} documentos com texto completo · {source.pending_parents} publicações aguardando conclusão da coleta · {source.pending_downloads ?? 0} downloads para repetir.</p>
      </div>)}
    </details>
    {coverage.configured_sources !== undefined && <p>{coverage.configured_sources} fontes configuradas para sua pesquisa. As contagens de publicações e documentos representam o acervo coletado.</p>}
    {!!coverage.gaps?.length && <details className="coverage-gaps"><summary>Fontes pendentes ou incompletas · {coverage.gaps.length}</summary>
      <p>A coleta retoma páginas e documentos pendentes automaticamente. Falhas são repetidas com intervalos; fontes indisponíveis continuam visíveis até a recuperação.</p>
      {coverage.gaps.map(gap => <div className="run-row" key={gap.source_id}><strong>{gap.status === 'missing' ? missingSourceLabel(gap.source_id, preferences) : gap.label}</strong>
        <span>{gap.status === 'missing' ? 'Fonte não cadastrada' : gap.status === 'pending' ? 'Coleta pendente' : gap.status === 'failed' ? 'Falha na última coleta · recuperação automática' : 'Coleta em andamento · retomada automática'}</span><p>{gap.limitation}</p></div>)}</details>}
    {total > 0 && <p role="status">Histórico: {done} de {total} períodos com busca concluída{backfills.some(progress => !progress.complete) ? ' · busca em andamento' : ''}. A leitura dos documentos continua separadamente; os cargos de TI são identificados após a extração completa.</p>}
    </details>
  </section>;
}

/** Explain retained failures and resource waits without describing them as completed extraction. */
export function DocumentProcessingNotices({ extraction }: { extraction: NonNullable<Coverage['extraction']> }) {
  return <>
    {!!extraction.pipeline?.some(item => item.state === 'quarantined') && <p role="status">{extraction.pipeline.filter(item => item.state === 'quarantined').reduce((sum, item) => sum + item.documents, 0)} arquivos preservados para investigação: os métodos de extração não passaram na validação automática. Esses arquivos não são publicados como leitura concluída.</p>}
    {!!extraction.pipeline?.some(item => item.state === 'waiting_vision') && <p>Aguardando leitura visual: {extraction.pipeline.filter(item => item.state === 'waiting_vision').reduce((sum, item) => sum + item.documents, 0)} documentos. O processamento dos demais arquivos continua.</p>}
    {extraction.download_pressure?.paused && <p role="status">Downloads de documentos pausados por limite de armazenamento ou de documentos pendentes. A extração continua. Com espaço disponível, a busca de publicações e metadados continua independentemente da fila de PDFs.</p>}
  </>;
}

/** Describe an uncovered user-selected region and power without exposing internal enum labels. */
export function missingSourceLabel(sourceId: string, preferences?: RegionalPreferences | null): string {
  const [, scope, branch, stateCode, cityId] = sourceId.split(':');
  const state = preferences?.states.find(entry => entry.code === stateCode);
  const city = state?.cities.find(entry => entry.id === cityId);
  return [regionalScopes.find(entry => entry.value === scope)?.label, governmentBranches.find(entry => entry.value === branch)?.label,
    state?.name || stateCode, city?.name || cityId].filter(Boolean).join(' · ');
}

/** Refresh catalog data only after a published snapshot revision changes. */
export function catalogRevisionChanged(previous: string | null | undefined, current: string | null | undefined): boolean {
  return previous !== undefined && current !== undefined && previous !== current;
}


/** Identify a retained publication while newer evidence is still awaiting verification. */
export function CatalogPublicationStatus({ pending }: { pending?: boolean }) {
  if (pending !== true) return null;
  return <p className="notice" role="status">Atualização do catálogo pendente. Você está vendo a última publicação; os concursos podem mudar após a verificação das fontes. Alguns podem ficar temporariamente ocultos durante a revalidação.</p>;
}

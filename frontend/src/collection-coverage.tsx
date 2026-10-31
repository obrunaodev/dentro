import React, { useEffect, useRef, useState } from 'react';
import { api, type CollectionCoverage as Coverage, type RegionalPreferences } from './api';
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
  const backfills = coverage.sources.flatMap(source => source.backfill ? [source.backfill] : []);
  const total = backfills.reduce((sum, progress) => sum + (progress.windows_total || 0), 0);
  const done = backfills.reduce((sum, progress) => sum + (progress.windows_completed || 0), 0);
  return <section className="collection-coverage" aria-label="Cobertura da coleta">
    <div className="eyebrow">DO DIÁRIO OFICIAL AO EDITAL</div>
    <div className="coverage-counts">
      <div><strong>{coverage.unique_publications}</strong><span>PUBLICAÇÕES ÚNICAS</span></div>
      <div><strong>{coverage.unique_documents}</strong><span>DOCUMENTOS COLETADOS</span></div>
      <div><strong>{coverage.confirmed_it_leads}</strong><span>PUBLICAÇÕES COM CARGOS IDENTIFICADOS</span></div>
      <div><strong>{coverage.published_contests}</strong><span>CONCURSOS NO CATÁLOGO</span></div>
    </div>
    <p>A coleta consulta suas fontes cadastradas e os links oficiais observados nelas. Cada concurso reúne as evidências confirmadas nas fontes; os números não comprovam cobertura de todos os órgãos.</p>
    {coverage.configured_sources !== undefined && <p>{coverage.configured_sources} fontes configuradas para sua pesquisa. As contagens de publicações e documentos representam o acervo coletado.</p>}
    {!!coverage.gaps?.length && <details className="coverage-gaps"><summary>Fontes pendentes ou incompletas · {coverage.gaps.length}</summary>
      <p>Uma fonte pendente ou incompleta não confirma ausência de concursos na região.</p>
      {coverage.gaps.map(gap => <div className="run-row" key={gap.source_id}><strong>{gap.status === 'missing' ? missingSourceLabel(gap.source_id, preferences) : gap.label}</strong>
        <span>{gap.status === 'missing' ? 'Fonte não cadastrada' : gap.status === 'pending' ? 'Coleta pendente' : gap.status === 'failed' ? 'Falha na última coleta' : 'Coleta parcial'}</span><p>{gap.limitation}</p></div>)}</details>}
    {total > 0 && <p role="status">Histórico: {done} de {total} períodos concluídos{backfills.some(progress => !progress.complete) ? ' · coleta em andamento' : ''}.</p>}
  </section>;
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

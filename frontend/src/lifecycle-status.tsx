import React from 'react';
import type { CatalogItem, LifecycleBasis } from './api';
import { lifecycleCounts, lifecycleStage, lifecycleStages, type LifecycleFilter } from './catalog-lifecycle';

const basisDescriptions: Record<LifecycleBasis, string> = {
  official_authorization: 'Ato oficial de autorização publicado. O edital ainda não foi identificado.',
  official_opening_notice: 'Situação baseada no edital oficial de abertura.',
  official_registration_dates: 'Situação calculada pelo período de inscrição informado na fonte oficial.',
  official_registration_deadline: 'Situação baseada no prazo oficial de encerramento das inscrições.',
  official_registration_status: 'A página oficial informa que as inscrições estão encerradas.',
  reviewed_status: 'Situação registrada na revisão administrativa do concurso.',
  elapsed_exam_date: 'As datas de prova identificadas no cronograma oficial já passaram.',
  official_exam_completion: 'Publicação oficial confirma que a prova foi aplicada.',
  official_final_homologation: 'Homologação do concurso identificada em publicação oficial.',
};

/** Display an accessible, numbered stage with its own restrained visual treatment. */
export function LifecycleBadge({ item }: { item: CatalogItem }) {
  const stage = lifecycleStage(item);
  const presentation = item.lifecycle?.cancellation_confirmed ? { icon: '×', label: 'Cancelado' } : lifecycleStages.find(entry => entry.stage === stage)!;
  const warning = item.lifecycle?.schedule_interrupted ? 'Cronograma interrompido' : item.lifecycle?.conflicts?.length ? 'Datas divergentes' : null;
  return <><span className={`lifecycle-badge lifecycle-${stage}`}>
    <span className="lifecycle-symbol" aria-hidden="true">{presentation.icon}</span>{presentation.label}
  </span>{warning && <span className="lifecycle-warning"><span aria-hidden="true">!</span>{warning}</span>}</>;
}

/** Filter the complete catalog by its current lifecycle stage. */
export function LifecycleFilters({ items, selected, onChange, activeOnly = false }: {
  items: CatalogItem[]; activeOnly?: boolean; selected: LifecycleFilter; onChange: (stage: LifecycleFilter) => void;
}) {
  const counts = lifecycleCounts(items);
  return <section className="lifecycle-filters" aria-label="Filtrar por situação do concurso">
    <div className="lifecycle-heading"><span className="eyebrow">SITUAÇÃO DO CONCURSO</span>
      <button className="text-button" aria-pressed={selected === 'all'} onClick={() => onChange('all')}>Todas as situações · {items.length}</button></div>
    <div className="lifecycle-grid">{lifecycleStages.filter(entry => !activeOnly || !['registration_closed', 'finalized'].includes(entry.stage)).map(({ stage, label, description, icon }) =>
      <button key={stage} className={`lifecycle-filter lifecycle-${stage} ${selected === stage ? 'selected' : ''}`}
        aria-pressed={selected === stage} onClick={() => onChange(stage)} title={description}>
        <span className="lifecycle-filter-top"><span className="lifecycle-symbol" aria-hidden="true">{icon}</span><strong>{counts[stage]}</strong></span>
        <span>{label}</span>
      </button>)}</div>
    <p>{selected === 'authorized' ? 'Autorizações podem ter os cargos de interesse ainda não confirmados.' : 'As contagens consideram todo o catálogo. A situação de cada concurso segue as datas e publicações oficiais.'}</p>
  </section>;
}

/** Show the official dates and citations supporting the displayed lifecycle stage. */
export function LifecycleDetail({ item }: { item: CatalogItem }) {
  const lifecycle = item.lifecycle;
  const deadlines: { label: string; value?: string | null; alternatives?: string[] }[] = lifecycle ? [
    { label: 'ABERTURA DAS INSCRIÇÕES', value: lifecycle.registration_opens_at },
    { label: 'ENCERRAMENTO DAS INSCRIÇÕES', value: lifecycle.registration_closes_at },
    { label: 'DATA DA PROVA', value: lifecycle.exam_date, alternatives: lifecycle.exam_dates },
  ] : [{ label: 'ENCERRAMENTO DAS INSCRIÇÕES', value: item.registration_deadline }];
  const evidence = lifecycle?.evidence;
  const citations = evidence ? [...evidence.registration_opening, ...evidence.registration_deadline,
    ...evidence.exam_schedule, ...evidence.exam_completion, ...evidence.finalization] : [];
  if (lifecycle?.interruption_evidence) citations.push(...lifecycle.interruption_evidence);
  return <div className="lifecycle-detail">
    <LifecycleBadge item={item} />
    {lifecycle && <p>{basisDescriptions[lifecycle.basis]}</p>}
    {lifecycle?.schedule_interrupted && <p>O cronograma foi suspenso, cancelado ou adiado em publicação oficial. A fase atual e as datas exigem revisão.</p>}
    {!!lifecycle?.conflicts?.length && <p>Há datas oficiais divergentes; consulte os documentos para conferir o cronograma.</p>}
    {lifecycle?.stage === 'finalized' && <p>A homologação do resultado final não implica o fim da validade do concurso ou das nomeações.</p>}
    <div className="lifecycle-dates">{deadlines.map(({ label, value, alternatives }) => <div key={label}>
      <span>{label}</span><strong>{value ? lifecycleDate(value) : alternatives?.length ? alternatives.map(lifecycleDate).join(' · ') : 'Não confirmado'}</strong>
    </div>)}</div>
    {citations.length > 0 && <details className="lifecycle-citations"><summary>Conferir evidências das datas e da situação</summary>
      {citations.map((citation, index) => <div className="evidence-passage" key={`${citation.source_url}-${citation.page}-${index}`}>
        <a href={citation.source_url} target="_blank" rel="noreferrer">Consultar documento oficial{citation.page != null ? ` · página ${citation.page}` : ''} ↗</a>
        <p>{citation.passage}</p>
      </div>)}</details>}
  </div>;
}

function lifecycleDate(value: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value.split('-').reverse().join('/');
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return 'Data indisponível';
  return new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'America/Sao_Paulo' }).format(parsed);
}

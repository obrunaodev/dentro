import React, {useEffect, useState} from 'react';
import {CatalogFilters, readFilters, type Filters} from './CatalogFilters';
import {formatDay} from './HistoricalReference';

const stages = {
  preparatory: 'Em preparação',
  authorized: 'Autorizado',
  committee_formed: 'Comissão formada',
  banca_selected: 'Banca definida',
  edital_published: 'Edital publicado',
  registration_open: 'Abertura de inscrições',
  registration_closed: 'Inscrições encerradas',
  suspended: 'Suspenso',
  cancelled: 'Cancelado',
  finalized: 'Homologado',
  verification_pending: 'Etapa a confirmar',
};
const pendingLabels = {career: 'cargo ou especialidade', territory: 'localidade', scope: 'esfera ou poder'};
const itLabels = {eligible: 'Cargo de TI confirmado', ineligible: 'Sem cargo de TI no edital', unresolved: 'Cargo de TI a confirmar'};
const actKinds: Record<string, string> = {
  portaria: 'Portaria', resolucao: 'Resolução', resolucao_administrativa: 'Resolução administrativa',
  decreto: 'Decreto', edital: 'Edital', edital_abertura: 'Edital', retificacao: 'Retificação',
};

type Act = {act_id: string; kind: string; identifier: string; stage: keyof typeof stages | null; published_on: string; source_url: string};
type Contest = {
  contest_id: string; institution: string; lifecycle: keyof typeof stages; acts: Act[];
  history_it?: {role_title: string; exam_year: number; source_url: string}[];
  it_status?: 'eligible' | 'ineligible' | 'unresolved';
  availability: {observed_on: string; source_url: string} | null;
  selection_eligible: false; match: 'confirmed' | 'unresolved'; pending: (keyof typeof pendingLabels)[]; offering_id: string | null;
};
type Page = {items: Contest[]; next_cursor: string | null; scope: 'pilot' | 'personal'};
export type ScopeEntry = {label: string; value: string; powers?: string[]};

function ActLinks({acts}: {acts: Act[]}) {
  return <ul className="act-links">{acts.map(act => <li key={act.act_id}>
    <a href={act.source_url}>{actKinds[act.kind.toLowerCase()] ?? 'Ato oficial'} {act.identifier}</a>
    <time dateTime={act.published_on}>{formatDay(act.published_on)}</time>
  </li>)}</ul>;
}

function ContestCard({contest}: {contest: Contest}) {
  return <article className="contest-row">
    <div className="row-meta">
      <p className="stage" data-stage={contest.lifecycle}>{stages[contest.lifecycle]}</p>
      {contest.it_status && <p>{itLabels[contest.it_status]}</p>}
    </div>
    <div className="row-content">
      <h3>{contest.institution}</h3>
      {contest.availability && <p className="availability-note">
        Em andamento · verificado em <time dateTime={contest.availability.observed_on}>{formatDay(contest.availability.observed_on)}</time>
        {' · '}<a href={contest.availability.source_url}>Fonte do status</a>
      </p>}
      {contest.pending.length > 0 && <p className="pending-text">A confirmar: {contest.pending.map(field => pendingLabels[field]).join(', ')}</p>}
      {!!contest.history_it?.length && <section className="contest-history-it" aria-label="TI em concursos anteriores">
        <h4>TI em concursos anteriores</h4>
        <ul>{contest.history_it.map(({role_title, exam_year, source_url}) =>
          <li key={`${exam_year}:${role_title}:${source_url}`}>
            <span>{role_title} · {exam_year}</span> <a href={source_url}>Fonte oficial</a>
          </li>)}</ul>
        {contest.it_status === 'unresolved' && <p>Vagas atuais de TI a confirmar.</p>}
      </section>}
      {contest.offering_id && <p><a href={`/?referencia=${encodeURIComponent(contest.offering_id)}`}>Consultar edital e cargo</a></p>}
      {contest.acts.length === 1 ? <ActLinks acts={contest.acts} /> : <details>
        <summary>Publicações oficiais</summary>
        <ActLinks acts={contest.acts} />
      </details>}
    </div>
  </article>;
}

async function loadCatalog(query: URLSearchParams, all: boolean, signal: AbortSignal): Promise<Page> {
  const items: Contest[] = [];
  const cursors = new Set<string>();
  if (all) query.set('limit', '100');
  for (let index = 0; index < 20; index++) {
    const response = await fetch(`/api/catalog/concursos?${query}`, {signal, credentials: 'same-origin', cache: 'no-store'});
    if (!response.ok) throw new Error('Catálogo indisponível');
    const page: Page = await response.json();
    if (!all) return page;
    items.push(...page.items);
    if (page.next_cursor === null) return {...page, items};
    if (cursors.has(page.next_cursor)) break;
    cursors.add(page.next_cursor);
    query.set('after', page.next_cursor);
  }
  throw new Error('Limite da consulta');
}

const fold = (value: string) => value.normalize('NFD').replace(/\p{Mark}/gu, '').toLocaleLowerCase('pt-BR');
const latest = (contest: Contest) => contest.acts.reduce((day, act) => act.published_on > day ? act.published_on : day, '');

function matching(items: Contest[], filters: Filters) {
  const terms = fold(filters.q.trim()).split(/\s+/).filter(Boolean);
  const rows = items.filter(row => {
    if (filters.etapa && row.lifecycle !== filters.etapa || filters.ti && row.it_status !== filters.ti) return false;
    if (!terms.length) return true;
    const text = fold([row.institution, ...row.acts.flatMap(act => [act.identifier, actKinds[act.kind] ?? act.kind]),
      ...row.history_it?.map(role => role.role_title) ?? []].join(' '));
    return terms.every(term => text.includes(term));
  });
  if (filters.ordem === 'recentes') rows.sort((a, b) => latest(b).localeCompare(latest(a)));
  if (filters.ordem === 'orgao') rows.sort((a, b) => a.institution.localeCompare(b.institution, 'pt-BR'));
  return rows;
}

export function CurrentContests({after, history, allAreas, pilotScope}: {
  after: string | null; history: boolean; allAreas: boolean; pilotScope?: ScopeEntry[];
}) {
  const [page, setPage] = useState<Page | null>(null);
  const [status, setStatus] = useState('Consultando concursos oficiais…');

  const [filters, setFilters] = useState(readFilters);
  const filtering = Object.values(filters).some(Boolean);
  const [complete, setComplete] = useState(false);

  function updateFilters(value: Filters) {
    const url = new URL(location.href);
    Object.entries(value).forEach(([key, text]) => text ? url.searchParams.set(key, text) : url.searchParams.delete(key));
    window.history.replaceState(null, '', url);
    setFilters(value);
  }

  useEffect(() => {
    let active: AbortController | null = null;
    function refresh() {
      if (active) return;
      const controller = new AbortController();
      active = controller;
      const query = new URLSearchParams({history: history ? '1' : '0'});
      if (after && !filtering) query.set('after', after);
      if (allAreas) query.set('area', 'todas');
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(filtering ? 20_000 : 5000)]);
      void loadCatalog(query, filtering, signal)
        .then(next => {
          if (controller.signal.aborted) return;
          setPage(next);
          setComplete(filtering);
          setStatus('');
        }).catch(() => {
          if (controller.signal.aborted) return;
          setStatus('Não foi possível carregar a consulta completa.');
        }).finally(() => {
          active = null;
        });
    }
    function refreshVisible() {
      if (!document.hidden) refresh();
    }
    refresh();
    const timer = window.setInterval(refreshVisible, 60_000);
    window.addEventListener('focus', refreshVisible);
    window.addEventListener('pageshow', refreshVisible);
    document.addEventListener('visibilitychange', refreshVisible);
    return () => {
      active?.abort();
      window.clearInterval(timer);
      window.removeEventListener('focus', refreshVisible);
      window.removeEventListener('pageshow', refreshVisible);
      document.removeEventListener('visibilitychange', refreshVisible);
    };
  }, [after, history, allAreas, filtering]);

  const pagePath = history ? '/?encerrados=1' : allAreas && page?.scope === 'pilot' ? '/?area=todas' : '/';
  const ready = page && complete === filtering;
  const rows = ready ? matching(page.items, filters) : [];
  const confirmed = rows.filter(contest => contest.match === 'confirmed');
  const pending = rows.filter(contest => contest.match === 'unresolved');
  const availableStages = Object.fromEntries(Object.entries(stages)
    .filter(([key]) => history ? ['cancelled', 'finalized'].includes(key) : !['cancelled', 'finalized'].includes(key)));
  const areaPath = (all: boolean) => {
    const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
    if (all) query.set('area', 'todas');
    return query.size ? `/?${query}` : '/';
  };
  const showPilot = pilotScope && page?.scope !== 'personal';
  return <div className="catalog-layout">
    <aside className="catalog-scope">
      <CatalogFilters value={filters} stages={availableStages} itLabels={itLabels} onChange={updateFilters} />
      <details className="scope-details"><summary>Recorte da consulta</summary>
      {showPilot ? <dl>{pilotScope.map(({label, value, powers}) =>
        <div key={label}><dt>{label}</dt><dd>{!powers && allAreas ? 'Todas as áreas' : value}</dd>
          {powers && <dd className="scope-powers">{powers.join(' · ')}</dd>}</div>)}</dl> :
        <a href="/?conta=1">Preferências da conta</a>}</details>
    </aside>
    <div className="catalog-main">
      {page?.scope === 'pilot' && !history && <nav className="area-switch" aria-label="Área dos concursos">
        <a href={areaPath(false)} aria-current={allAreas ? undefined : 'page'}>Meu recorte de TI</a>
        <a href={areaPath(true)} aria-current={allAreas ? 'page' : undefined}>Todas as áreas</a>
      </nav>}
      {status && <p role="status" className="catalog-message">{status}</p>}
      {!ready && page && !status && <p className="catalog-message" role="status">Carregando resultados…</p>}
      {ready && <p className="result-count" aria-live="polite">{rows.length} {rows.length === 1 ? 'concurso' : 'concursos'}{!filtering && page.next_cursor ? ' nesta página' : ''}</p>}
      {ready && (confirmed.length > 0 || !pending.length) && <section aria-labelledby="catalog-matches">
        <h2 id="catalog-matches" className="section-title">{history ? 'Encerrados no recorte' : 'Compatíveis com o recorte'}</h2>
        {confirmed.length ? confirmed.map(contest => <ContestCard key={contest.contest_id} contest={contest} />)
          : <p className="catalog-message">Nenhum concurso encontrado. Ajuste os filtros ou altere a área da consulta.</p>}
      </section>}
      {pending.length > 0 && <section aria-labelledby="contest-pending" className="pending-section">
        <h2 id="contest-pending" className="section-title">A confirmar</h2>
        {pending.map(contest => <ContestCard key={contest.contest_id} contest={contest} />)}
      </section>}
      {(!filtering && (after || page?.next_cursor)) && <nav className="pagination" aria-label="Páginas de concursos">
        {after && <a href={pagePath}>Primeira página</a>}
        {page?.next_cursor && <a href={`${pagePath}${pagePath.includes('?') ? '&' : '?'}depois=${encodeURIComponent(page.next_cursor)}`}>Próxima página →</a>}
      </nav>}
    </div>
  </div>;
}

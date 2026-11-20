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
  organizer_selection: 'Publicação da banca',
};

type Act = {act_id: string; reader?: boolean; kind: string; identifier: string; stage: keyof typeof stages | null; published_on: string; source_url: string};
type Contest = {
  contest_id: string; institution: string; lifecycle: keyof typeof stages; acts: Act[];
  lotation_match?: 'confirmed' | 'unresolved' | null;
  role_homologation?: {verified: number; total: number; complete: boolean} | null;
  authorization_members?: {authorization: {issuer_id: string; identifier: string; signed_on: string};
    beneficiary: {name: string} | null; lifecycle: keyof typeof stages | null;
    evidence?: {scope: 'employer' | 'multiple' | 'responsible'; organs: string[]; url: string} | null}[];
  history_it?: {role_title: string; exam_year: number; source_url: string}[];
  it_status?: 'eligible' | 'ineligible' | 'unresolved';
  organizer?: {
    name: string; stage: 'organizer_selected' | 'contract_signed'; source_url: string;
    roles?: {title: string; vacancies: number}[]; scope_source_url?: string;
  } | null;
  availability: {observed_on: string; source_url: string} | null;
  selection_eligible: false; match: 'confirmed' | 'unresolved'; pending: (keyof typeof pendingLabels | 'lotation')[]; offering_id: string | null;
};
type Page = {items: Contest[]; next_cursor: string | null; scope: 'pilot' | 'personal'};
export type ScopeEntry = {label: string; value: string; powers?: string[]};

function ActLinks({acts, contestId}: {acts: Act[]; contestId: string}) {
  return <ul className="act-links">{acts.map(act => <li key={act.act_id}>
    <span>{act.reader && <><a href={`/?edital=${contestId}/${act.act_id}`} target="_blank" rel="noopener">Ler edital {act.identifier}</a>
      {' · '}</>}
      <a href={act.source_url}>{act.reader ? 'Original oficial' : actKinds[act.kind.toLowerCase()] ?? 'Ato oficial'}
        {!act.reader && act.kind !== 'organizer_selection' && ` ${act.identifier}`}</a></span>
    <time dateTime={act.published_on}>{formatDay(act.published_on)}</time>
  </li>)}</ul>;
}

function ContestCard({contest}: {contest: Contest}) {
  const lead = contest.acts.find(act => act.stage === 'edital_published')
    ?? contest.acts.find(act => act.kind !== 'organizer_selection');
  const lastPublished = latest(contest);
  return <article className="contest-row">
    <div className="row-meta">
      <p className="stage" data-stage={contest.lifecycle}>{stages[contest.lifecycle]}</p>
      {contest.it_status && <p>{itLabels[contest.it_status]}</p>}
    </div>
    <div className="row-content">
      <h4>{lead ? `${actKinds[lead.kind.toLowerCase()] ?? "Ato oficial"} ${lead.identifier}` : "Publicação oficial"}</h4>
      {contest.organizer && <p>Banca <a href={contest.organizer.source_url}>{contest.organizer.name}</a>
        {contest.organizer.roles?.length ? <> · {contest.organizer.roles.map(role =>
          `${role.title} (${role.vacancies})`).join(', ')}</> : null}</p>}
      {lastPublished && <p className="publication-date">
        Última publicação <time dateTime={lastPublished}>{formatDay(lastPublished)}</time>
      </p>}
      {contest.availability && <p className="availability-note">
        Em andamento · verificado em <time dateTime={contest.availability.observed_on}>{formatDay(contest.availability.observed_on)}</time>
        {' · '}<a href={contest.availability.source_url}>Fonte do status</a>
      </p>}
      {contest.lotation_match && <p className="pending-text">
        {contest.lotation_match === 'confirmed' ? 'Cidade de lotação confirmada' : 'Cidade de lotação a confirmar'}
      </p>}
      {contest.pending.some(field => field !== 'lotation') && <p className="pending-text">
        A confirmar: {contest.pending.flatMap(field => field === 'lotation' ? [] : [pendingLabels[field]]).join(', ')}
      </p>}
      {!!contest.history_it?.length && <section className="contest-history-it" aria-label="TI em concursos anteriores">
        <h4>TI em concursos anteriores</h4>
        <ul>{contest.history_it.map(({role_title, exam_year, source_url}) =>
          <li key={`${exam_year}:${role_title}:${source_url}`}>
            <span>{role_title} · {exam_year}</span> <a href={source_url}>Fonte oficial</a>
          </li>)}</ul>
        {contest.it_status === 'unresolved' && <p>Vagas atuais de TI a confirmar.</p>}
      </section>}
      {contest.offering_id && <p><a href={`/?referencia=${encodeURIComponent(contest.offering_id)}`}>Consultar edital e cargo</a></p>}
      {contest.role_homologation && <p>
        Homologação por cargo · {contest.role_homologation.verified} de {contest.role_homologation.total} alocações verificadas
      </p>}
      {!!contest.authorization_members?.length && <details>
        <summary>Autorizações vinculadas</summary>
        <ul className="act-links">{contest.authorization_members.map(member => <li
          key={[member.authorization.issuer_id, member.authorization.identifier, member.authorization.signed_on].join('/')}>
          <span>{member.evidence ? <a href={member.evidence.url}>Portaria {member.authorization.identifier}</a>
            : `Portaria ${member.authorization.identifier}`}
            {' · '}{member.evidence?.scope === 'responsible' ? 'Órgão responsável · ' : ''}
            {member.evidence?.organs.join('; ') ?? member.beneficiary?.name ?? 'Órgão a confirmar'}</span>
          <span>{member.lifecycle && member.lifecycle !== 'authorized' ? stages[member.lifecycle]
            : member.evidence ? 'Incorporada ao edital' : member.lifecycle ? stages[member.lifecycle] : 'Situação a confirmar'}</span>
        </li>)}</ul>
      </details>}
      {contest.acts.length === 1 ? <ActLinks acts={contest.acts} contestId={contest.contest_id} /> : <details>
        <summary>Publicações oficiais</summary>
        <ActLinks acts={contest.acts} contestId={contest.contest_id} />
      </details>}
    </div>
  </article>;
}

async function loadCatalog(query: URLSearchParams, signal: AbortSignal): Promise<Page> {
  const items: Contest[] = [];
  const cursors = new Set<string>();
  query.set('limit', '100');
  for (let index = 0; index < 20; index++) {
    const response = await fetch(`/api/catalog/concursos?${query}`, {signal, credentials: 'same-origin', cache: 'no-store'});
    if (!response.ok) throw new Error('Catálogo indisponível');
    const page: Page = await response.json();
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

function InstitutionGroup({name, entries, index}: {name: string; entries: Contest[]; index: number}) {
  const preview = entries.slice(0, 2);
  const remaining = entries.slice(preview.length);
  const confirmed = entries.filter(item => item.it_status === 'eligible').length;
  return <section className="institution-group" aria-labelledby={`institution-${index}`}>
    <header className="institution-heading">
      <h2 id={`institution-${index}`}>{name}</h2>
      <span>{entries.length} {entries.length === 1 ? 'concurso' : 'concursos'}
        {confirmed > 0 && ` · ${confirmed} com TI confirmado`}</span>
    </header>
    {preview.map(contest => <ContestCard key={contest.contest_id} contest={contest} />)}
    {remaining.length > 0 && <details className="institution-more">
      <summary><span className="when-closed">Mostrar mais {remaining.length} {remaining.length === 1 ? 'concurso' : 'concursos'}</span>
        <span className="when-open">Recolher concursos</span></summary>
      {remaining.map(contest => <ContestCard key={contest.contest_id} contest={contest} />)}
    </details>}
  </section>;
}

function byInstitution(rows: Contest[]) {
  const groups = new Map<string, Contest[]>();
  for (const row of rows) {
    const name = row.institution.normalize('NFC').trim();
    const group = groups.get(name);
    if (group) group.push(row);
    else groups.set(name, [row]);
  }
  for (const entries of groups.values()) entries.sort((a, b) =>
    latest(b).localeCompare(latest(a)) ||
    (a.acts[0]?.identifier ?? '').localeCompare(b.acts[0]?.identifier ?? '', 'pt-BR', {numeric: true}));
  return [...groups.entries()];
}

export function CurrentContests({history, allAreas, pilotScope}: {
  history: boolean; allAreas: boolean; pilotScope?: ScopeEntry[];
}) {
  const [page, setPage] = useState<Page | null>(null);
  const [status, setStatus] = useState('Consultando concursos oficiais…');

  const [filters, setFilters] = useState(readFilters);

  function updateFilters(value: Filters) {
    const url = new URL(location.href);
    Object.entries(value).forEach(([key, text]) => text ? url.searchParams.set(key, text) : url.searchParams.delete(key));
    window.history.replaceState(null, '', url);
    setFilters(value);
  }

  useEffect(() => {
    setPage(null);
    setStatus('Consultando concursos oficiais…');
    let active: AbortController | null = null;
    function refresh() {
      if (active) return;
      const controller = new AbortController();
      active = controller;
      const query = new URLSearchParams({history: history ? '1' : '0'});
      if (filters.lotacao) query.set('lotacao', filters.lotacao);
      if (allAreas) query.set('area', 'todas');
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(20_000)]);
      void loadCatalog(query, signal)
        .then(next => {
          if (controller.signal.aborted) return;
          setPage(next);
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
  }, [history, allAreas, filters.lotacao]);

  const rows = page ? matching(page.items, filters) : [];
  const groups = byInstitution(rows);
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
      {page && <p className="result-count" aria-live="polite">
        {rows.length} {rows.length === 1 ? 'concurso' : 'concursos'} · {groups.length} {groups.length === 1 ? 'órgão' : 'órgãos'}
      </p>}
      {page && !rows.length && <p className="catalog-message">Nenhum concurso encontrado. Ajuste os filtros ou altere a área da consulta.</p>}
      {groups.map(([name, entries], index) =>
        <InstitutionGroup key={name} name={name} entries={entries} index={index} />)}
    </div>
  </div>;
}

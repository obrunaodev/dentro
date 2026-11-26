import React, {useEffect, useState} from 'react';
import {CatalogFilters, readFilters, type Filters} from './CatalogFilters';
import {ContestBrief} from './ContestBrief';
import {formatDay} from './HistoricalReference';
import {publicScopeLink} from './catalogScope';

const stages = {
  preparatory: 'Em preparação',
  authorized: 'Autorizado',
  committee_formed: 'Comissão formada',
  banca_selected: 'Banca definida',
  edital_published: 'Edital publicado',
  registration_open: 'Abertura de inscrições publicada',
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

export type Act = {act_id: string; reader?: boolean; kind: string; identifier: string; stage: keyof typeof stages | null; published_on: string; source_url: string};
export type Contest = {
  contest_id: string; revision: number; institution: string; lifecycle: keyof typeof stages; acts: Act[];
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
type Page = {items: Contest[]; next_cursor: string | null; scope: 'pilot' | 'personal' | 'nationwide'};
export type ScopeEntry = {label: string; value: string; powers?: string[]};

function ActLinks({acts, contestId}: {acts: Act[]; contestId: string}) {
  return <ul className="act-links">{acts.map(act => <li key={act.act_id}>
    <span>{act.reader && <><a href={publicScopeLink(`/?edital=${contestId}/${act.act_id}`)} target="_blank" rel="noopener">{actTitle(act)} · Ler no Dentro</a>
      {' · '}</>}
      <a href={act.source_url}>{act.reader ? 'Fonte oficial' : actKinds[act.kind.toLowerCase()] ?? 'Ato oficial'}
        {!act.reader && act.kind !== 'organizer_selection' && ` ${act.identifier}`}</a></span>
    <time dateTime={act.published_on}>{formatDay(act.published_on)}</time>
  </li>)}</ul>;
}

function openingAct(contest: Contest) {
  const chronological = [...contest.acts].sort((a, b) => a.published_on.localeCompare(b.published_on));
  return chronological.find(act => act.kind === 'edital_abertura')
    ?? chronological.find(act => act.stage === 'edital_published' && act.kind === 'edital')
    ?? chronological.find(act => act.kind !== 'organizer_selection');
}

function actTitle(act: Act | undefined) {
  return act ? `${actKinds[act.kind.toLowerCase()] ?? 'Ato oficial'} ${act.identifier}` : 'Publicação oficial';
}

function briefHref(id: string | null) {
  const url = new URL(location.href);
  if (id === null) url.searchParams.delete('concurso');
  else url.searchParams.set('concurso', id);
  return url.pathname + url.search;
}

type BriefNavigation = (event: React.MouseEvent<HTMLAnchorElement>, id: string | null) => void;

function ContestCard({contest, navigate}: {contest: Contest; navigate: BriefNavigation}) {
  const lead = openingAct(contest);
  const lastPublished = latest(contest);
  return <article className="contest-row">
    <div className="row-meta">
      <p className="stage" data-stage={contest.lifecycle}>{stages[contest.lifecycle]}</p>
      {lastPublished && <span>Último ato <time dateTime={lastPublished}>{formatDay(lastPublished)}</time></span>}
    </div>
    <div className="row-content">
      <h4>{actTitle(lead)}</h4>
      <a className="brief-link" id={'ficha-' + contest.contest_id} href={briefHref(contest.contest_id)}
        aria-label={'Abrir ficha · ' + actTitle(lead)} onClick={event => navigate(event, contest.contest_id)}>
        Ver ficha do concurso <span aria-hidden="true">→</span></a>
      {contest.it_status && <p className="career-note">{itLabels[contest.it_status]}</p>}
      <dl className="brief-facts">
        <div><dt>Inscrição</dt><dd>{contest.lifecycle === 'registration_closed' ? 'Encerrada' :
          ['finalized','cancelled'].includes(contest.lifecycle) ? stages[contest.lifecycle] : 'Prazo a confirmar'}</dd></div>
        <div><dt>Banca</dt><dd>{contest.organizer ? <a href={contest.organizer.source_url}>{contest.organizer.name}</a> :
          lead?.reader && lead.kind === 'edital' ? <a href={briefHref(contest.contest_id)} onClick={event => navigate(event, contest.contest_id)}>Consultar na ficha</a> : 'A confirmar'}</dd></div>
      </dl>
      {contest.organizer?.roles?.length ? <p>Cargos no contrato da banca · {contest.organizer.roles.map(role =>
        `${role.title} (${role.vacancies})`).join(', ')}</p> : null}
      {contest.availability && <p className="availability-note">
        Em andamento · verificado em <time dateTime={contest.availability.observed_on}>{formatDay(contest.availability.observed_on)}</time>
        {' · '}<a href={contest.availability.source_url}>Fonte do status</a>
      </p>}
      {contest.lotation_match && <p className="pending-text">
        {contest.lotation_match === 'confirmed' ? 'Cidade de lotação confirmada' : 'Cidade de lotação a confirmar'}
      </p>}
      <p className="summary-source">Consultar {contest.lotation_match === 'confirmed' ? 'cargo e remuneração' : 'cargo, remuneração e cidade'}{' '}
        {lead ? <a href={lead.reader ? publicScopeLink(`/?edital=${contest.contest_id}/${lead.act_id}`) : lead.source_url}>na publicação oficial</a> : 'nas publicações do órgão'}.</p>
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
      <details className="contest-timeline">
        <summary>Publicações oficiais <span>({contest.acts.length})</span></summary>
        <ActLinks acts={contest.acts} contestId={contest.contest_id} />
      </details>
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
    if (page.scope === 'nationwide') return page;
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

function InstitutionGroup({name, entries, first, navigate}: {name: string; entries: Contest[]; first: boolean; navigate: BriefNavigation}) {
  const [open, setOpen] = useState(first);
  const [showAll, setShowAll] = useState(false);
  const initialCount = 2;
  const remaining = entries.length - initialCount;
  return <details className="institution-group" open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="institution-heading"><h3>{name}</h3>
      <span>{entries.length} {entries.length === 1 ? 'concurso' : 'concursos'}</span></summary>
    {open && <>
      {(showAll ? entries : entries.slice(0, initialCount)).map(contest =>
        <ContestCard key={contest.contest_id} contest={contest} navigate={navigate} />)}
      {remaining > 0 && <button className="group-more" aria-expanded={showAll} onClick={() => setShowAll(!showAll)}>
        {showAll ? 'Mostrar menos' : `Mostrar mais ${remaining} ${remaining === 1 ? 'concurso' : 'concursos'}`}
      </button>}
    </>}
  </details>;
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

function RegistrationGuide({rows, filter, select}: {rows: Contest[]; filter: string; select: () => void}) {
  const announced = rows.filter(row => row.lifecycle === 'registration_open').length;
  return <section className="registration-guide" aria-label="Inscrições hoje">
    <h2>Onde posso me inscrever hoje?</h2>
    {announced ? <>
      <p>{announced === 1 ? 'Um concurso tem' : `${announced} concursos têm`} aviso de abertura de inscrições nesta lista.
        {' '}Confira o prazo no edital e nas retificações.</p>
      {filter !== 'registration_open' && <button type="button" className="text-button" onClick={select}>Ver avisos de inscrição</button>}
    </> : <p>Nenhuma inscrição com prazo vigente confirmado nesta lista. O edital e as retificações são as fontes para conferir as datas.</p>}
  </section>;
}

export function CurrentContests({history, allAreas, pilotScope}: {
  history: boolean; allAreas: boolean; pilotScope?: ScopeEntry[];
}) {
  const [snapshot, setSnapshot] = useState<{scopeKey: string; page: Page} | null>(null);
  const [status, setStatus] = useState('Consultando concursos oficiais…');

  const [filters, setFilters] = useState(readFilters);
  const [pending, setPending] = useState(new URLSearchParams(location.search).get('lista') === 'pendentes');
  const [brief, setBrief] = useState(() => new URLSearchParams(location.search).get('concurso'));
  const locationQuery = new URLSearchParams(location.search);
  const nationwide = locationQuery.get('abrangencia') === 'brasil';
  const cursor = nationwide ? locationQuery.get('apos') : null;
  const nationalFilters = nationwide ? JSON.stringify([filters.q, filters.etapa, filters.ti]) : '';
  const scopeKey = JSON.stringify([history, allAreas, filters.lotacao, nationwide, cursor, nationalFilters]);
  const page = snapshot?.scopeKey === scopeKey ? snapshot.page : null;

  useEffect(() => {
    function restore() {
      const query = new URLSearchParams(location.search);
      setBrief(query.get('concurso'));
      setFilters(readFilters());
      setPending(query.get('lista') === 'pendentes');
    }
    window.addEventListener('popstate', restore);
    return () => window.removeEventListener('popstate', restore);
  }, []);

  const navigate: BriefNavigation = (event, id) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (id === null && window.history.state?.dentroBrief === brief) window.history.back();
    else {
      const href = briefHref(id);
      if (id === null) window.history.replaceState(null, '', href);
      else window.history.pushState({dentroBrief: id}, '', href);
      setBrief(id);
    }
    if (id === null && brief) requestAnimationFrame(() => document.getElementById('ficha-' + brief)?.focus());
  };

  function updateFilters(value: Filters) {
    const url = new URL(location.href);
    url.searchParams.delete('apos');
    Object.entries(value).forEach(([key, text]) => text ? url.searchParams.set(key, text) : url.searchParams.delete(key));
    window.history.replaceState(null, '', url);
    setFilters(value);
  }

  useEffect(() => {
    setSnapshot(null);
    setStatus('Consultando concursos oficiais…');
    let active: AbortController | null = null;
    function refresh() {
      if (active) return;
      const controller = new AbortController();
      active = controller;
      const query = new URLSearchParams({history: history ? '1' : '0'});
      if (filters.lotacao) query.set('lotacao', filters.lotacao);
      if (allAreas) query.set('area', 'todas');
      if (nationwide) {
        query.set('abrangencia', 'brasil');
        if (cursor) query.set('after', cursor);
        for (const key of ['q','etapa','ti'] as const) if (filters[key]) query.set(key, filters[key]);
      }
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(20_000)]);
      void loadCatalog(query, signal)
        .then(next => {
          if (controller.signal.aborted) return;
          setSnapshot({scopeKey, page: next});
          setStatus('');
        }).catch(() => {
          if (controller.signal.aborted) return;
          setSnapshot(null);
          setStatus('Não foi possível carregar a consulta completa.');
        }).finally(() => {
          active = null;
        });
    }
    function refreshVisible() {
      if (!document.hidden) refresh();
    }
    const first = window.setTimeout(refresh, nationwide && filters.q ? 200 : 0);
    const timer = window.setInterval(refreshVisible, 60_000);
    window.addEventListener('focus', refreshVisible);
    function restorePage(event: PageTransitionEvent) {
      if (event.persisted) setSnapshot(null);
      refreshVisible();
    }
    window.addEventListener('pageshow', restorePage);
    document.addEventListener('visibilitychange', refreshVisible);
    return () => {
      active?.abort();
      window.clearTimeout(first);
      window.clearInterval(timer);
      window.removeEventListener('focus', refreshVisible);
      window.removeEventListener('pageshow', restorePage);
      document.removeEventListener('visibilitychange', refreshVisible);
    };
  }, [history, allAreas, filters.lotacao, scopeKey, cursor, nationwide, nationalFilters]);

  const rows = page ? matching(page.items, filters) : [];
  const separate = !history;
  const confirmedRows = rows.filter(row => row.match === 'confirmed');
  const pendingRows = rows.filter(row => row.match === 'unresolved');
  const visible = separate ? (pending ? pendingRows : confirmedRows) : rows;
  const groups = byInstitution(visible);
  function chooseList(value: boolean) {
    const url = new URL(location.href);
    if (value) url.searchParams.set('lista','pendentes');
    else url.searchParams.delete('lista');
    window.history.replaceState(null, '', url);
    setPending(value);
  }
  const availableStages = Object.fromEntries(Object.entries(stages)
    .filter(([key]) => history ? ['cancelled', 'finalized'].includes(key) : !['cancelled', 'finalized'].includes(key)));
  const areaPath = (all: boolean) => {
    const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
    if (history) query.set('encerrados', '1');
    if (nationwide) query.set('abrangencia', 'brasil');
    if (all) query.set('area', 'todas');
    if (pending && !history) query.set('lista','pendentes');
    return query.size ? `/?${query}` : '/';
  };
  const showPilot = pilotScope && page?.scope !== 'personal' && !nationwide;
  function browsePath(national: boolean, after?: string) {
    const query = new URLSearchParams(location.search);
    for (const key of ['abrangencia','apos','concurso']) query.delete(key);
    if (national) query.set('abrangencia', 'brasil');
    if (after) query.set('apos', after);
    return query.size ? '/?' + query : '/';
  }
  // A shared brief remains addressable in its authorized recorte if its match changes after publication.
  const current = brief === null ? undefined : rows.find(contest => contest.contest_id === brief);
  return <>
    {brief !== null && <section className="contest-brief" aria-label="Ficha do concurso">
      <a className="brief-back" href={briefHref(null)} onClick={event => navigate(event, null)}>← Voltar à lista</a>
      {current ? <ContestBrief contest={current} cities={filters.lotacao} title={actTitle(openingAct(current))}
        stage={stages[current.lifecycle]} actTitle={actTitle} /> :
        <p role="status">{page ? 'Esta ficha não está disponível neste recorte.' : status || 'Consultando concurso…'}</p>}
    </section>}
    <div hidden={brief !== null}><div className="catalog-layout">
    <aside className="catalog-scope">
      <nav className="area-switch" aria-label="Abrangência do catálogo">
        <a href={browsePath(false)} aria-current={nationwide ? undefined : 'page'}>Meu recorte</a>
        <a href={browsePath(true)} aria-current={nationwide ? 'page' : undefined}>Brasil</a>
      </nav>
      <CatalogFilters value={filters} stages={availableStages} itLabels={itLabels} onChange={updateFilters} />
      <details className="scope-details"><summary>Recorte da consulta</summary>
      {nationwide ? <p>Publicações verificadas em todas as regiões. <a href="/?cobertura=1">Ver cobertura por localidade</a></p> :
        showPilot ? <dl>{pilotScope.map(({label, value, powers}) =>
        <div key={label}><dt>{label}</dt><dd>{!powers && allAreas ? 'Todas as áreas' : value}</dd>
          {powers && <dd className="scope-powers">{powers.join(' · ')}</dd>}</div>)}</dl> :
        <a href="/?conta=1">Preferências da conta</a>}</details>
    </aside>
    <div className="catalog-main">
      {(page?.scope === 'pilot' || page?.scope === 'nationwide') && <nav className="area-switch" aria-label="Área dos concursos">
        <a href={areaPath(false)} aria-current={allAreas ? undefined : 'page'}>Tecnologia da informação</a>
        <a href={areaPath(true)} aria-current={allAreas ? 'page' : undefined}>Todas as áreas</a>
      </nav>}
      {status && <p role="status" className="catalog-message">{status}</p>}
      {page && !history && <RegistrationGuide rows={visible} filter={filters.etapa}
        select={() => updateFilters({...filters, etapa: 'registration_open'})} />}
      {page && separate && <div className="match-switch" role="group" aria-label="Correspondência com o recorte">
        <button type="button" aria-pressed={!pending} onClick={() => chooseList(false)}>{nationwide ? 'Confirmados' : 'No seu recorte'} <b>{confirmedRows.length}</b></button>
        <button type="button" aria-pressed={pending} onClick={() => chooseList(true)}>A confirmar <b>{pendingRows.length}</b></button>
      </div>}
      {page && <p className="result-count" aria-live="polite">
        {visible.length} {visible.length === 1 ? 'concurso' : 'concursos'} em {groups.length} {groups.length === 1 ? 'órgão' : 'órgãos'}
        {nationwide && (cursor || page.next_cursor) ? ' nesta página' : ''}
      </p>}
      {page && !visible.length && <p className="catalog-message">Nenhum concurso nesta lista com os filtros atuais.
        {separate && !!(pending ? confirmedRows : pendingRows).length && <button type="button" className="text-button"
          onClick={() => chooseList(!pending)}>{pending ? 'Ver correspondências confirmadas' : 'Ver concursos a confirmar'}</button>}</p>}
      {groups.map(([name, entries], index) =>
        <InstitutionGroup key={name} name={name} entries={entries} first={index === 0} navigate={navigate} />)}
      {nationwide && page && (cursor || page.next_cursor) && <nav className="area-switch" aria-label="Páginas do catálogo nacional">
        {cursor && <a href={browsePath(true)}>Primeira página</a>}
        {page.next_cursor && <a href={browsePath(true, page.next_cursor)}>Próxima página</a>}
      </nav>}
    </div>
  </div></div></>;
}

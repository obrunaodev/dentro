import React, {useEffect, useState} from 'react';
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
const actKinds: Record<string, string> = {
  portaria: 'Portaria', resolucao: 'Resolução', resolucao_administrativa: 'Resolução administrativa',
  decreto: 'Decreto', edital: 'Edital', edital_abertura: 'Edital', retificacao: 'Retificação',
};

type Act = {act_id: string; kind: string; identifier: string; stage: keyof typeof stages | null; published_on: string; source_url: string};
type Contest = {
  contest_id: string; institution: string; lifecycle: keyof typeof stages; acts: Act[];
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
      <p>Última etapa documentada</p>
      <p className="stage">{stages[contest.lifecycle]}</p>
    </div>
    <div className="row-content">
      <h3>{contest.institution}</h3>
      {contest.pending.length > 0 && <p className="pending-text">A confirmar: {contest.pending.map(field => pendingLabels[field]).join(', ')}</p>}
      {contest.offering_id && <p><a href={`/?referencia=${encodeURIComponent(contest.offering_id)}`}>Consultar edital e cargo</a></p>}
      {contest.acts.length === 1 ? <ActLinks acts={contest.acts} /> : <details>
        <summary>Publicações oficiais</summary>
        <ActLinks acts={contest.acts} />
      </details>}
    </div>
  </article>;
}

export function CurrentContests({after, history, pilotScope}: {
  after: string | null; history: boolean; pilotScope?: ScopeEntry[];
}) {
  const [page, setPage] = useState<Page | null>(null);
  const [status, setStatus] = useState('Consultando concursos oficiais…');

  useEffect(() => {
    let active: AbortController | null = null;
    function refresh() {
      if (document.hidden) return;
      active?.abort();
      const controller = new AbortController();
      active = controller;
      const query = new URLSearchParams({history: history ? '1' : '0'});
      if (after) query.set('after', after);
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
      void fetch(`/api/catalog/concursos?${query}`, {signal, credentials: 'same-origin', cache: 'no-store'})
        .then(async response => {
          if (!response.ok) throw new Error('Contest catalog unavailable');
          const next: Page = await response.json();
          if (controller.signal.aborted) return;
          setPage(next);
          setStatus('');
        }).catch(() => {
          if (controller.signal.aborted) return;
          setPage(null);
          setStatus('Não foi possível consultar os concursos oficiais.');
        });
    }
    refresh();
    const timer = window.setInterval(refresh, 60_000);
    window.addEventListener('focus', refresh);
    window.addEventListener('pageshow', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      active?.abort();
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('pageshow', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [after, history]);

  const pagePath = history ? '/?encerrados=1' : '/';
  const confirmed = page?.items.filter(contest => contest.match === 'confirmed') ?? [];
  const pending = page?.items.filter(contest => contest.match === 'unresolved') ?? [];
  const showPilot = pilotScope && page?.scope !== 'personal';
  return <div className="catalog-layout">
    <aside className="catalog-scope">
      <h2>Recorte da consulta</h2>
      {showPilot ? <dl>{pilotScope.map(({label, value, powers}) =>
        <div key={label}><dt>{label}</dt><dd>{value}</dd>
          {powers && <dd className="scope-powers">{powers.join(' · ')}</dd>}</div>)}</dl> :
        <a href="/?conta=1">Preferências da conta</a>}
    </aside>
    <div className="catalog-main">
      {status && <p role="status" className="catalog-message">{status}</p>}
      {page && <section aria-labelledby="catalog-matches">
        <h2 id="catalog-matches" className="section-title">{history ? 'Encerrados no recorte' : 'Compatíveis com o recorte'}</h2>
        {confirmed.length ? confirmed.map(contest => <ContestCard key={contest.contest_id} contest={contest} />)
          : <p className="catalog-message">Nenhum concurso com todos os critérios confirmados nesta página.</p>}
      </section>}
      {pending.length > 0 && <section aria-labelledby="contest-pending" className="pending-section">
        <h2 id="contest-pending" className="section-title">A confirmar</h2>
        {pending.map(contest => <ContestCard key={contest.contest_id} contest={contest} />)}
      </section>}
      {(after || page?.next_cursor) && <nav className="pagination" aria-label="Páginas de concursos">
        {after && <a href={pagePath}>Primeira página</a>}
        {page?.next_cursor && <a href={`${pagePath}${history ? '&' : '?'}depois=${encodeURIComponent(page.next_cursor)}`}>Próxima página →</a>}
      </nav>}
    </div>
  </div>;
}

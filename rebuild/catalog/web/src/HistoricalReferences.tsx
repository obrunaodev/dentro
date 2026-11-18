import React, {useEffect, useRef, useState} from 'react';
import {formatDay, formatTime, HistoricalItStatus, issuerLabels, sourcePublisher, type Reference} from './HistoricalReference';

const pageSize = 30;
const refreshInterval = 60_000;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
type Page = {items: Reference[]; next_cursor: string | null; limit: number};

async function loadPage(after: string | null, signal: AbortSignal): Promise<Page> {
  const query = new URLSearchParams({limit: String(pageSize)});
  if (after !== null) query.set('after', after);
  const response = await fetch(`/api/catalog/references?${query}`, {signal, credentials: 'same-origin', cache: 'no-store'});
  if (!response.ok) throw new Error('Reference page unavailable');
  const page: Page = await response.json();
  if (page?.limit !== pageSize || !Array.isArray(page.items) || page.items.length > pageSize
      || !page.items.every(item => item?.kind === 'historical_reference' && item.selection_eligible === false
        && typeof item.offering_id === 'string' && uuid.test(item.offering_id)
        && typeof item.offering?.title === 'string'
        && (item.offering.specialty === null || typeof item.offering.specialty === 'string')
        && Number.isSafeInteger(item.opening?.number) && Number.isFinite(Date.parse(item.source?.published_on))
        && Number.isFinite(Date.parse(item.synchronized_at)))
      || (page.next_cursor !== null && (page.items.length !== pageSize || page.next_cursor !== page.items.at(-1)?.offering_id))) {
    throw new Error('Invalid historical reference page');
  }
  return page;
}

export function HistoricalReferences({after}: {after: string | null}) {
  const [page, setPage] = useState<Page | null>(null);
  const [status, setStatus] = useState('Consultando referências históricas…');
  const [check, setCheck] = useState(0);
  const active = useRef<AbortController>(null);

  function refresh() {
    // Keep keyed links mounted until this check can confirm or replace the current page.
    active.current?.abort();
    setStatus('Consultando referências históricas…');
    setCheck(previous => previous + 1);
  }

  useEffect(() => {
    const restored = (event: PageTransitionEvent) => { if (event.persisted) refresh(); };
    const timer = window.setInterval(() => { if (!document.hidden) refresh(); }, refreshInterval);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    window.addEventListener('pageshow', restored);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('pageshow', restored);
    };
  }, []);

  useEffect(() => {
    if (document.hidden) return;
    const controller = new AbortController();
    active.current = controller;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
    void loadPage(after, signal).then(next => {
      if (controller.signal.aborted) return;
      setPage(next);
      setStatus(next.items.length ? '' : 'Nenhuma referência histórica disponível nesta página.');
    }).catch(() => {
      if (controller.signal.aborted) return;
      setPage(null);
      setStatus('Não foi possível consultar o histórico.');
    });
    return () => controller.abort();
  }, [after, check]);

  return <section aria-label="Histórico de referências">
    {status && !page?.items.length && <p role="status">{status}</p>}
    {page && <div className="catalog">{page.items.map(reference => <article key={reference.offering_id}>
      <h2><a href={`/?referencia=${encodeURIComponent(reference.offering_id)}`}>{reference.offering.title}</a></h2>
      {reference.offering.specialty && <p>{reference.offering.specialty}</p>}
      {reference.opening.issuers && <p>{issuerLabels(reference.opening.issuers)}</p>}
      <HistoricalItStatus status={reference.it_status} />
      {reference.current_status === 'unverified' && <p>Situação atual a confirmar</p>}
      <p>Edital nº {reference.opening.number}{reference.opening.edition_year && `/${reference.opening.edition_year}`}
        {' · publicado em '}{formatDay(reference.source.published_on)}</p>
      {'kind' in reference.source && <p>{sourcePublisher(reference.source)}</p>}
      <p>Sincronizado em {formatTime(reference.synchronized_at)}</p>
    </article>)}</div>}
    {(after !== null || page?.next_cursor) && <nav aria-label="Páginas do histórico">
      {after !== null && <a href="/?historico=1">Primeira página</a>}
      {page?.next_cursor && <a href={`/?historico=1&depois=${encodeURIComponent(page.next_cursor)}`}>Próxima página</a>}
    </nav>}
    <button type="button" onClick={refresh}>Reverificar histórico</button>
  </section>;
}

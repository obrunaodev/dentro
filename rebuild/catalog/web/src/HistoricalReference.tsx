import React, { useEffect, useRef, useState } from 'react';

export type Reference = {
  kind: 'historical_reference'; offering_id: string; revision: number;
  selection_eligible: false; synchronized_at: string; source_checked_at: string;
  opening: {number: number; signed_on: string};
  offering: {title: string; code: number; area: string | null; specialty: string};
  source: {published_on: string; section: number; printed_page: number; source_url: string};
};

export const formatDay = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString('pt-BR', {timeZone: 'UTC'});
export const formatTime = (instant: string) => new Date(instant).toLocaleString('pt-BR');
const refreshInterval = 60_000;

async function loadReference(offeringId: string, signal: AbortSignal): Promise<Reference | null> {
  const result = await fetch(`/api/catalog/references/${encodeURIComponent(offeringId)}`, {
    signal, credentials: 'same-origin', cache: 'no-store',
  });
  if (result.status === 404) return null;
  if (!result.ok) throw new Error('Reference request failed');
  const item: Reference = await result.json();
  if (item.kind !== 'historical_reference' || item.offering_id !== offeringId || item.selection_eligible !== false) {
    throw new Error('Invalid historical reference');
  }
  return item;
}

export function HistoricalReference({offeringId}: {offeringId: string}) {
  const [reference, setReference] = useState<Reference | null>(null);
  const [status, setStatus] = useState('Carregando referência oficial.');
  const [check, setCheck] = useState(0);
  const active = useRef<AbortController>(null);

  function refresh(clear = true) {
    active.current?.abort();
    if (clear) {
      setReference(null);
      setStatus('Verificando referência oficial.');
    }
    setCheck(previous => previous + 1);
  }

  useEffect(() => {
    const verify = () => { if (!document.hidden) refresh(); };
    const restored = (event: PageTransitionEvent) => { if (event.persisted) verify(); };
    const timer = window.setInterval(() => { if (!document.hidden) refresh(false); }, refreshInterval);
    window.addEventListener('focus', verify);
    window.addEventListener('pageshow', restored);
    document.addEventListener('visibilitychange', verify);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', verify);
      window.removeEventListener('pageshow', restored);
      document.removeEventListener('visibilitychange', verify);
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    active.current = controller;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
    void loadReference(offeringId, signal).then(item => {
      if (controller.signal.aborted) return;
      setReference(item);
      if (!item) setStatus('Referência indisponível.');
    }).catch(() => {
      if (controller.signal.aborted) return;
      setReference(null);
      setStatus('Não foi possível consultar a referência.');
    });
    return () => controller.abort();
  }, [offeringId, check]);

  return <section aria-label="Consulta da referência">
    {reference ? <ReferenceDetails reference={reference} /> : <p role="status">{status}</p>}
    <button type="button" onClick={() => refresh()}>Reverificar referência</button>
  </section>;
}

function ReferenceDetails({reference}: {reference: Reference}) {
  const {offering, opening, source} = reference;
  return <article aria-label="Referência histórica oficial">
    <p className="eyebrow">Referência histórica · seleção indisponível</p>
    <h2>{offering.title}</h2>
    <p>Cargo {offering.code}{offering.area && ` · ${offering.area}`} · {offering.specialty}</p>
    <dl>
      <dt>Edital de abertura</dt><dd>Nº {opening.number} · assinado em {formatDay(opening.signed_on)}</dd>
      <dt>Publicação oficial</dt><dd>{formatDay(source.published_on)} · seção {source.section} · página {source.printed_page}</dd>
      <dt>Fonte consultada</dt><dd>{formatTime(reference.source_checked_at)}</dd>
      <dt>Última sincronização local</dt><dd>{formatTime(reference.synchronized_at)} · revisão {reference.revision}</dd>
    </dl>
    <a href={source.source_url}>Abrir publicação no Diário Oficial da União</a>
  </article>;
}

import React, { useEffect, useRef, useState } from 'react';

const publisherNames = {
  diario_oficial_da_uniao: 'Diário Oficial da União',
  jornal_minas_gerais: 'Jornal Minas Gerais',
  dom_belo_horizonte: 'Diário Oficial do Município de Belo Horizonte',
};

type Source = {published_on: string; source_url: string} & (
  {section: number; printed_page: number} |
  ({kind: keyof typeof publisherNames; publication_id: string} & (
    {page_count: number; opening_page: number; offering_page: number} |
    {publisher: Body; original_url: string}
  ))
);
type Body = {name: string; acronym: string};

export type Reference = {
  kind: 'historical_reference'; offering_id: string; contest_id?: string; revision: number;
  selection_eligible: false; synchronized_at: string; source_checked_at: string;
  it_status?: 'eligible' | 'ineligible' | 'unresolved'; // Older preview APIs can omit this additive field.
  current_status?: 'unverified';
  opening: {number: number; issuers?: Body[]} & ({signed_on: string; edition_year?: number} | {signed_on: null; edition_year: number});
  offering: {title: string; code: number | null; area: string | null; specialty: string | null};
  source: Source;
};

export const formatDay = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString('pt-BR', {timeZone: 'UTC'});
export const formatTime = (instant: string) => new Date(instant).toLocaleString('pt-BR');
export const sourcePublisher = (source: Source) => 'kind' in source ? publisherNames[source.kind] : publisherNames.diario_oficial_da_uniao;
export const issuerLabels = (issuers: Body[]) => issuers.map(({name, acronym}) => `${name} (${acronym})`).join(' · ');
const refreshInterval = 60_000;

export function HistoricalItStatus({status}: {status: Reference['it_status']}) {
  const labels = {eligible: 'Cargo de TI confirmado', ineligible: 'Cargo fora de TI',
                  unresolved: 'Classificação de TI a confirmar'};
  return status ? <p>{labels[status]}</p> : null;
}

/** Read one synchronized offering using the same access rules as its evidence page. */
export async function loadReference(offeringId: string, signal: AbortSignal): Promise<Reference | null> {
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
  const publisher = sourcePublisher(source);
  const role = [offering.code === null ? null : `Cargo ${offering.code}`, offering.area, offering.specialty].filter(Boolean);
  return <article aria-label="Referência histórica oficial">
    <p className="eyebrow">Referência histórica · seleção indisponível</p>
    <h2>{offering.title}</h2>
    {role.length > 0 && <p>{role.join(' · ')}</p>}
    <HistoricalItStatus status={reference.it_status} />
    {reference.current_status === 'unverified' && <p>Situação atual a confirmar</p>}
    <dl>
      <dt>Edital de abertura</dt><dd>Nº {opening.number}{opening.edition_year && `/${opening.edition_year}`}
        {opening.signed_on !== null && ` · assinado em ${formatDay(opening.signed_on)}`}</dd>
      {opening.issuers && <><dt>Órgãos emissores</dt><dd>{issuerLabels(opening.issuers)}</dd></>}
      <dt>Publicação oficial</dt><dd>{formatDay(source.published_on)} · {'kind' in source
        ? publisher : `seção ${source.section} · página ${source.printed_page}`}</dd>
      {'publisher' in source && <><dt>Órgão publicador</dt><dd>{issuerLabels([source.publisher])}</dd></>}
      {'page_count' in source && <>
        <dt>Páginas no arquivo oficial</dt><dd>Edital na página {source.opening_page} · cargo na página {source.offering_page} · {source.page_count} no total</dd>
      </>}
      <dt>Fonte consultada</dt><dd>{formatTime(reference.source_checked_at)}</dd>
      <dt>Última sincronização local</dt><dd>{formatTime(reference.synchronized_at)} · revisão {reference.revision}</dd>
    </dl>
    <a href={source.source_url}>Abrir publicação no {publisher}</a>
    {'original_url' in source && <p><a href={source.original_url}>Abrir edital original (PDF)</a></p>}
  </article>;
}

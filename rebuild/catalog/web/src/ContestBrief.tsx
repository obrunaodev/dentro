import React, {useEffect, useRef, useState} from 'react';
import {publicScopeLink} from './catalogScope';
import {ContestConsultation} from './ContestConsultation';
import {useCatalogRead} from './OfficialDocument';
import type {Act, Contest} from './CurrentContests';
import {formatDay, loadReference, type Reference} from './HistoricalReference';

function OpeningRole({contest}: {contest: Contest}) {
  const [evidence, setEvidence] = useState<{contest: Contest; reference: Reference} | null>(null);
  useEffect(() => {
    if (!contest.offering_id) return;
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
    void loadReference(contest.offering_id, signal).then(reference => {
      if (!signal.aborted && reference?.contest_id === contest.contest_id && reference.offering?.title) {
        setEvidence({contest, reference});
      }
    }).catch(() => { /* Keep the current catalog facts available if the offering has been withdrawn. */ });
    return () => controller.abort();
  }, [contest]);
  // An offered role describes the cited opening, even when a later act has closed registration.
  const reference = evidence?.contest === contest ? evidence.reference : null;
  if (reference) return <>
    <strong>{[reference.offering.title, reference.offering.area, reference.offering.specialty].filter(Boolean).join(' · ')}</strong>
    {' · '}<a href={reference.source.source_url}>Fonte do cargo na abertura</a>
    {' · '}<a href={'/?referencia=' + encodeURIComponent(reference.offering_id)}>Ver referência completa</a>
  </>;
  return <>
    {contest.it_status === 'eligible' ? 'Vaga de TI confirmada. ' : contest.it_status === 'ineligible' ? 'Edital sem vaga específica de TI. ' : ''}
    Cargo e especialidade por vaga a confirmar.
    {contest.offering_id && <> <a href={'/?referencia=' + encodeURIComponent(contest.offering_id)}>Consultar referência do edital</a></>}
  </>;
}

function OpeningExecutor({contest}: {contest: Contest}) {
  const openings = contest.acts.filter(act => act.reader && act.kind === 'edital' &&
    ['edital_published', 'registration_open', 'registration_closed'].includes(act.stage ?? ''));
  const locator = openings.length === 1 ? contest.contest_id + '/' + openings[0].act_id : null;
  const url = locator && !contest.organizer ? publicScopeLink('/api/catalog/document/' + locator + '/executor?revision=' + contest.revision) : null;
  const result = useCatalogRead<{executor: {name: string; event_url: string; page: number; version: string} | null}>(url);
  if (contest.organizer) return <a href={contest.organizer.source_url}>{contest.organizer.name}</a>;
  const executor = result?.value?.executor;
  if (!locator || !executor) return <>A confirmar em ato oficial.</>;
  const citation = new URLSearchParams({edital: locator, pagina: String(executor.page), versao: executor.version});
  return <><a href={executor.event_url}>{executor.name}</a>{' · '}
    <a href={publicScopeLink('/?' + citation)}>Edital, página {executor.page}</a></>;
}

function Workplace({cities, match}: {cities: string; match: Contest['lotation_match']}) {
  const single = match === 'confirmed' && /^\d{7}$/.test(cities) ? cities : '';
  const [label, setLabel] = useState<{id: string; name: string} | null>(null);
  useEffect(() => {
    if (!single) return;
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
    void fetch('/api/catalog/lotacoes?uf=' + single.slice(0, 2), {signal}).then(async response => {
      if (!response.ok) return;
      const items: unknown = (await response.json()).items;
      const row = Array.isArray(items) && items.find(item => item?.id === single);
      if (!controller.signal.aborted && row && typeof row.name === 'string') setLabel({id: single, name: row.name});
    }).catch(() => { /* The match remains valid when the IBGE display name is unavailable. */ });
    return () => controller.abort();
  }, [single]);
  if (match !== 'confirmed' || !cities) return <>A confirmar no quadro de vagas vigente.</>;
  if (!single) return <>Há vaga compatível em pelo menos uma das cidades selecionadas. A distribuição por vaga está a confirmar.</>;
  return <>Há vaga compatível em <strong>{label?.id === single ? label.name : `município IBGE ${single}`}</strong>. A lotação individual depende da distribuição de vagas.</>;
}

function Deadline({stage}: {stage: Contest['lifecycle']}) {
  if (stage === 'registration_closed') return <>Inscrições encerradas. Data-limite a confirmar no edital.</>;
  if (stage === 'registration_open') return <>Abertura publicada. Confira a data de encerramento no edital e nas retificações.</>;
  if (stage === 'suspended') return <>Concurso suspenso. Aguarde ato de retomada e confirmação dos prazos.</>;
  if (stage === 'cancelled') return <>Concurso cancelado.</>;
  if (stage === 'finalized') return <>Concurso homologado.</>;
  return <>Data-limite a confirmar no edital e nas retificações.</>;
}

function Timeline({acts, contestId, actTitle}: {acts: Act[]; contestId: string; actTitle: (act: Act) => string}) {
  return <section className="brief-timeline"><h3>Publicações oficiais</h3>
    {acts.length ? <ol>{acts.map(act => <li key={act.act_id}>
      <time dateTime={act.published_on}>{formatDay(act.published_on)}</time>
      <a href={act.reader ? publicScopeLink(`/?edital=${contestId}/${act.act_id}`) : act.source_url}>{actTitle(act)}</a>
      {act.reader && <a href={act.source_url} target="_blank" rel="noopener noreferrer">Fonte oficial</a>}
    </li>)}</ol> : <p>Nenhuma publicação disponível nesta consulta.</p>}
  </section>;
}

/** Summarize only the evidence available for the contest in the current catalog scope. */
export function ContestBrief({contest, cities, title, stage, actTitle}: {
  contest: Contest; cities: string; title: string; stage: string; actTitle: (act: Act) => string;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, [contest.contest_id]);
  const acts = [...contest.acts].sort((a, b) => b.published_on.localeCompare(a.published_on));
  const latest = acts[0];
  const organizer = contest.organizer;
  return <article>
    <header className="brief-head">
      <p>{contest.institution}</p><h2 ref={heading} tabIndex={-1}>{title}</h2>
      <span className="stage" data-stage={contest.lifecycle}>{stage}</span>
    </header>
    <dl className="brief-grid">
      <div><dt>Inscrições</dt><dd><Deadline stage={contest.lifecycle} /></dd></div>
      <div><dt>Cargo e especialidade</dt><dd><OpeningRole contest={contest} /></dd></div>
      <div><dt>Remuneração garantida</dt><dd>Valor por cargo a confirmar na tabela de remuneração vigente.</dd></div>
      <div><dt>Cidade de lotação</dt><dd><Workplace cities={cities} match={contest.lotation_match} /></dd></div>
      <div><dt>Banca organizadora</dt><dd><OpeningExecutor contest={contest} /></dd></div>
    </dl>
    {!!organizer?.roles?.length && <p>Cargos citados no contrato da banca · {organizer.roles.map(role => role.title).join(', ')}.
      {' '}Consulte o edital para verificar as vagas abertas.{organizer.scope_source_url && <> <a href={organizer.scope_source_url}>Fonte do contrato</a></>}</p>}
    {contest.role_homologation && <p>Homologação por cargo · {contest.role_homologation.verified} de {contest.role_homologation.total} alocações verificadas.</p>}
    {latest && <section className="brief-latest"><h3>Última publicação</h3>
      <p><a href={latest.reader ? publicScopeLink(`/?edital=${contest.contest_id}/${latest.act_id}`) : latest.source_url}>{actTitle(latest)}</a> · <time dateTime={latest.published_on}>{formatDay(latest.published_on)}</time></p>
    </section>}
    <Timeline acts={acts} contestId={contest.contest_id} actTitle={actTitle} />
    <ContestConsultation key={contest.contest_id} contestId={contest.contest_id} />
  </article>;
}

import React, {useEffect, useState} from 'react';

type Row = {
  title: string; workplace: string; weekly_hours: number; salary_brl_cents: number;
  vacancies: {total: number; open: number; pcd: number; ppp: number};
};
type Citation = {source_url: string; pages: Record<string, number>};
type Review = {
  offering_id: string; issuer_name: string; opening_number: string;
  offering: {code: number; regime: string; previous: Row; replacement: Row};
  amendment: {ordinal: string; published_on: string};
  citations: Record<'opening' | 'annex' | 'employer' | 'organizer', Citation>;
  authority_expires_at: string; source_checked_at: string; revision: number;
  selection_eligible: false; lifecycle: 'verification_pending';
};

const formatCurrency = new Intl.NumberFormat('pt-BR', {style:'currency', currency:'BRL'});
const formatCheck = new Intl.DateTimeFormat('pt-BR', {dateStyle:'short', timeStyle:'short'});
const citationKinds = ['opening', 'annex', 'employer', 'organizer'] as const;
const refreshInterval = 60_000;

function validRow(row: Row | undefined) {
  return typeof row?.title === 'string' && typeof row.workplace === 'string' &&
    Number.isSafeInteger(row.weekly_hours) && Number.isSafeInteger(row.salary_brl_cents) &&
    !!row.vacancies && [row.vacancies.total, row.vacancies.open, row.vacancies.pcd, row.vacancies.ppp]
      .every(Number.isSafeInteger);
}

function validReview(review: Review) {
  return review?.selection_eligible === false && review.lifecycle === 'verification_pending' &&
    typeof review.issuer_name === 'string' && typeof review.opening_number === 'string' &&
    typeof review.offering_id === 'string' && Number.isSafeInteger(review.offering?.code) &&
    typeof review.authority_expires_at === 'string' && Number.isFinite(Date.parse(review.authority_expires_at)) &&
    typeof review.source_checked_at === 'string' && Number.isFinite(Date.parse(review.source_checked_at)) &&
    Number.isSafeInteger(review.revision) && review.revision > 0 &&
    typeof review.amendment?.ordinal === 'string' && validRow(review.offering?.previous) &&
    validRow(review.offering?.replacement) && citationKinds.every(kind => {
      const citation = review.citations?.[kind];
      return typeof citation?.source_url === 'string' && citation.pages && typeof citation.pages === 'object' &&
        Object.values(citation.pages).every(Number.isSafeInteger);
    });
}

function currentReviews(reviews: Review[]) {
  const now = Date.now();
  const current = reviews.filter(review => Date.parse(review.authority_expires_at) > now);
  return current.length === reviews.length ? reviews : current;
}

function VacancyRow({version, row}: {version: string; row: Row}) {
  const places = row.vacancies;
  return <tr>
    <th scope="row">{version}</th>
    <td>{row.title}</td><td>{row.workplace}</td><td>{row.weekly_hours} h</td>
    <td>{formatCurrency.format(row.salary_brl_cents / 100)}</td>
    <td>{places.total}</td><td>{places.open}</td><td>{places.pcd}</td><td>{places.ppp}</td>
  </tr>;
}

function CitationLink({citation, label}: {citation: Citation; label: string}) {
  const url = URL.parse(citation.source_url);
  if (!url || url.protocol !== 'https:' || url.username || url.password) return null;
  return <li><a href={url.href} target="_blank" rel="noreferrer">{label}</a>
    {' · p. '}{Array.from(new Set(Object.values(citation.pages))).sort((a,b) => a-b).join(', ')}</li>;
}

function ReviewedCard({review}: {review: Review}) {
  const offering = review.offering;
  return <article className="reviewed-card">
    <p className="eyebrow">{review.issuer_name} · Edital {review.opening_number}</p>
    <h3>{offering.replacement.title} · {offering.replacement.workplace}</h3>
    <p>Cargo {offering.code} · {offering.regime} · Situação do concurso em verificação</p>
    <p>Fontes consultadas em <time dateTime={review.source_checked_at}>{formatCheck.format(new Date(review.source_checked_at))}</time> · Revisão {review.revision}</p>
    <div className="reviewed-table">
      <table>
        <caption>Vagas no edital e na {review.amendment.ordinal} retificação</caption>
        <thead><tr>{['Versão','Cargo','Local','Jornada','Remuneração','Total','AC','PcD','PPP'].map(
          title => <th key={title} scope="col">{title}</th>)}</tr></thead>
        <tbody><VacancyRow row={offering.previous} version="Antes da retificação" />
          <VacancyRow row={offering.replacement} version="Quadro republicado" /></tbody>
      </table>
    </div>
    <ul aria-label="Fontes oficiais">
      <CitationLink citation={review.citations.opening} label="Edital original" />
      <CitationLink citation={review.citations.annex} label="Anexo de códigos" />
      <CitationLink citation={review.citations.employer} label="Retificação no órgão" />
      <CitationLink citation={review.citations.organizer} label="Retificação na banca" />
    </ul>
  </article>;
}

export function ReviewedReplacements() {
  const [reviews,setReviews] = useState<Review[]>([]);
  const [status,setStatus] = useState('Consultando vagas verificadas…');
  useEffect(() => {
    if (!reviews.length) return;
    const expires = Math.min(...reviews.map(review => Date.parse(review.authority_expires_at)));
    const timer = window.setTimeout(() => setReviews(currentReviews), Math.max(0, expires-Date.now()));
    return () => window.clearTimeout(timer);
  }, [reviews]);

  useEffect(() => {
    const controller = new AbortController();
    let loading = false;
    async function load() {
      setReviews(currentReviews);
      if (loading || document.hidden) return;
      loading = true;
      try {
        const response = await fetch('/api/catalog/reviewed', {cache:'no-store', credentials:'same-origin',
          signal:AbortSignal.any([controller.signal,AbortSignal.timeout(5000)])});
        if (controller.signal.aborted) return;
        if (response.status===404) {
          setReviews([]);
          setStatus('');
          return;
        }
        if (!response.ok) throw new Error('Catálogo oficial temporariamente indisponível.');
        const value = await response.json();
        if (!Array.isArray(value.items) || value.items.length>30 || !value.items.every(validReview)) {
          throw new Error('Resposta inválida do catálogo oficial.');
        }
        if (controller.signal.aborted) return;
        const current = currentReviews(value.items);
        setReviews(current);
        setStatus(current.length ? '' : 'Nenhuma vaga verificada disponível nesta prévia.');
      } catch (error) {
        if (controller.signal.aborted) return;
        // A failed read cannot establish that the previous revision is still current.
        setReviews([]);
        setStatus(error instanceof Error && error.name==='Error' ? error.message : 'Catálogo oficial temporariamente indisponível.');
      } finally {
        loading = false;
      }
    }
    void load();
    const timer = window.setInterval(load, refreshInterval);
    document.addEventListener('visibilitychange', load);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', load);
    };
  }, []);

  if (!reviews.length && !status) return null;
  return <section aria-labelledby="reviewed-catalog-title">
    <h2 id="reviewed-catalog-title">Concursos com vagas verificadas</h2>
    {status && <p role="status">{status}</p>}
    {reviews.map(review => <ReviewedCard key={review.offering_id} review={review}/>)}
  </section>;
}

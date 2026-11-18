import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import { AccountPanel } from './AccountPanel';
import { HistoricalReference } from './HistoricalReference';
import { HistoricalReferences } from './HistoricalReferences';
import { ReviewedReplacements } from './ReviewedReplacements';

type Item = { id: string; demonstration: string; synchronized_at: string; snapshot: {
  revision: number; source_checked_at: number;
  facts: {fact_id: string; value: string; evidence_id: string}[];
  evidence: {evidence_id: string; document_digest: string; page: number}[];
}};
type Page = {items: Item[]; next_cursor: string | null; fixture_only: boolean};

function App() {
  const query = new URLSearchParams(window.location.search);
  const referenceId = query.get('referencia');
  const historical = query.get('historico') === '1';
  const [signedIn, setSignedIn] = useState(false);
  const [items, setItems] = useState<Item[]>([]);
  const [cursor, setCursor] = useState<string | null>('');
  const [state, setState] = useState('Carregando catálogo');
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);

  async function load(after: string) {
    setBusy(true);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(`/api/catalog?limit=30&after=${encodeURIComponent(after)}`, {
        signal: controller.signal, cache: 'no-store',
      });
      if (!response.ok) throw new Error('Catálogo indisponível');
      const page: Page = await response.json();
      if (page.fixture_only !== true || !Array.isArray(page.items)) throw new Error('Resposta inválida');
      setItems(previous => after ? [...previous, ...page.items] : page.items);
      setCursor(page.next_cursor);
      setReady(true);
      setState('Catálogo sincronizado · demonstração');
    } catch {
      setItems([]);
      setCursor(null);
      setReady(false);
      setState('Catálogo indisponível. Recarregue para tentar novamente.');
    } finally {
      clearTimeout(timer);
      setBusy(false);
    }
  }

  useEffect(() => { if (referenceId === null && !historical) void load(''); }, [referenceId, historical]);

  if (referenceId !== null) return <main>
    <header><a href="/" aria-label="Dentro, início">dentro<span>↗</span></a><span>PRÉVIA LOCAL</span></header>
    <section className="intro"><h1>Referência<br/>histórica.</h1>
      <p className="description">Consulte uma publicação oficial sincronizada no ambiente de teste.</p>
    </section>
    {signedIn && <nav aria-label="Catálogo"><a href="/?historico=1">Histórico</a></nav>}
    {signedIn && <HistoricalReference key={referenceId} offeringId={referenceId} />}
    <AccountPanel onSessionChange={setSignedIn} />
  </main>;

  if (historical) return <main>
    <header><a href="/" aria-label="Dentro, início">dentro<span>↗</span></a><span>PRÉVIA LOCAL</span></header>
    <section className="intro"><h1>Referências<br/>históricas.</h1>
      <p className="description">Publicações oficiais sincronizadas nesta prévia. A seleção está indisponível.</p>
    </section>
    <nav aria-label="Catálogo"><a href="/">Todos</a><strong aria-current="page">Histórico</strong></nav>
    {signedIn && <HistoricalReferences after={query.get('depois')} />}
    <AccountPanel onSessionChange={setSignedIn} />
  </main>;

  return <main>
    <header><a href="/" aria-label="Dentro, início">dentro<span>↗</span></a><span>DEMONSTRAÇÃO LOCAL · B2.1</span></header>
    <section className="intro">
      <p className="eyebrow">CONCURSOS PÚBLICOS</p><h1>Catálogo de<br/>concursos.</h1>
      <p className="description">Consulte publicações verificadas ao entrar. A seção de demonstração usa registros simulados.</p>
    </section>
    <nav aria-label="Catálogo"><strong>Todos</strong>{signedIn && <a href="/?historico=1">Histórico</a>}
      <span>Catálogo compartilhado de demonstração.</span></nav>
    {signedIn && <ReviewedReplacements />}
    <AccountPanel onSessionChange={setSignedIn} />
    <p role="status" aria-live="polite">{state}</p>
    <section aria-label="Concursos" className="catalog">
      {items.map(item => <article key={item.id}>
        <p className="eyebrow">{item.demonstration}</p>
        <h2>{item.snapshot.facts[0]?.value}</h2>
        {item.snapshot.facts.slice(1).map(fact => <p key={fact.fact_id}>{fact.value}</p>)}
        <dl><dt>Origem da evidência</dt><dd>Documento simulado reconhecido pelo publicador; sem fonte oficial ou link oficial.</dd>
          <dt>Verificação da simulação</dt><dd>{new Date(item.snapshot.source_checked_at * 1000).toLocaleString('pt-BR')}</dd>
          <dt>Sincronizado no catálogo</dt><dd>{new Date(item.synchronized_at).toLocaleString('pt-BR')}</dd>
          <dt>Revisão</dt><dd>{item.snapshot.revision}</dd></dl>
        <details><summary>Referência da simulação</summary>{item.snapshot.evidence.map(evidence => <p key={evidence.evidence_id}>
          Evidência {evidence.evidence_id} · página {evidence.page}<br/>SHA-256: <code>{evidence.document_digest}</code></p>)}</details>
      </article>)}
    </section>
    {cursor !== null && <button disabled={busy} onClick={() => void load(cursor)}>Carregar mais</button>}
    {!busy && ready && items.length === 0 && <p>Nenhum registro disponível.</p>}
    <footer>Ambiente local de verificação</footer>
  </main>;
}

createRoot(document.getElementById('root')!).render(<App/>);

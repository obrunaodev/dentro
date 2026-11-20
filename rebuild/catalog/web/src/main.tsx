import React, {useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {AccountPanel} from './AccountPanel';
import {CurrentContests, type ScopeEntry} from './CurrentContests';
import {OfficialDocument} from './OfficialDocument';
import {HistoricalReference} from './HistoricalReference';
import {HistoricalReferences} from './HistoricalReferences';
import {ReviewedReplacements} from './ReviewedReplacements';
import './style.css';

type Access = {access: 'pilot'; scope: ScopeEntry[]} | {access: 'account' | 'closed'};
type View = 'catalog' | 'closed' | 'history' | 'reference' | 'account' | 'document';

const pageHeadings: Record<View, [string, string?]> = {
  catalog: ['Concursos oficiais', 'Acompanhe os atos publicados, da preparação à homologação.'],
  closed: ['Concursos encerrados', 'Atos oficiais de homologação e cancelamento.'],
  history: ['Histórico', 'Consulte editais e cargos preservados com suas fontes oficiais.'],
  reference: ['Referência histórica'],
  document: ['Leitura do edital'],
  account: ['Área pessoal', 'Entre para editar suas preferências ou consultar seus documentos.'],
};

function pageView(query: URLSearchParams): View {
  if (query.has('edital')) return 'document';
  if (query.has('referencia')) return 'reference';
  if (query.get('historico') === '1') return 'history';
  if (query.get('encerrados') === '1') return 'closed';
  if (query.get('conta') === '1') return 'account';
  return 'catalog';
}

function Masthead({view, mode}: {view: View; mode: Access['access'] | undefined}) {
  const links = [
    {view: 'catalog', path: '/', label: 'Catálogo'},
    {view: 'history', path: '/?historico=1', label: 'Histórico'},
    {view: 'closed', path: '/?encerrados=1', label: 'Encerrados'},
    {view: 'account', path: '/?conta=1', label: 'Área pessoal'},
  ];
  return <header className="masthead">
    <a className="wordmark" href="/" aria-label="Dentro, início">dentro<span>.</span></a>
    <nav aria-label="Catálogo" className="masthead-nav">
      {links.map(link => <a key={link.view} href={link.path}
        aria-current={view === link.view || (view === 'reference' && link.view === 'history') ? 'page' : undefined}>
        {link.label}
      </a>)}
    </nav>
    {mode === 'pilot' && <span className="edition-label">Consulta piloto</span>}
  </header>;
}

function App() {
  const query = new URLSearchParams(window.location.search);
  const view = pageView(query);
  const [heading, description] = pageHeadings[view];
  const [access, setAccess] = useState<Access | null>(null);
  const [signedIn, setSignedIn] = useState(false);
  const [accessError, setAccessError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
    void fetch('/api/catalog/access', {cache: 'no-store', signal}).then(async response => {
      if (!response.ok) throw new Error('Catalog access unavailable');
      setAccess(await response.json());
    }).catch(() => { if (!controller.signal.aborted) setAccessError(true); });
    void fetch('/api/account', {cache: 'no-store', credentials: 'same-origin', signal})
      .then(response => { if (!controller.signal.aborted) setSignedIn(response.ok); })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const canRead = access?.access === 'pilot' || access?.access === 'account' && signedIn;
  const showAccount = view === 'account' || access?.access === 'account' && !signedIn;
  return <main className="publication">
    <a className="skip-link" href="#conteudo">Ir ao conteúdo</a>
    <Masthead view={view} mode={access?.access} />
    <section className="page-heading" aria-labelledby="page-title" id="conteudo">
      <p className="page-section">{view === 'account' ? 'Conta' : view === 'reference' ? 'Histórico' : 'Concursos públicos'}</p>
      <h1 id="page-title">{heading}</h1>
      {description && <p className="deck">{description}</p>}
      {access?.access === 'pilot' && !signedIn && view !== 'account' && <p className="coverage-note">
        <strong>Cobertura parcial</strong> <span>O catálogo reúne atos verificados em parte das fontes oficiais do recorte.</span>
      </p>}
    </section>
    {!access && view !== 'account' && <p role="status">{accessError ? 'Catálogo indisponível.' : 'Consultando catálogo…'}</p>}
    {access?.access === 'closed' && view !== 'account' && <p role="status">Catálogo indisponível neste ambiente.</p>}
    {canRead && (view === 'catalog' || view === 'closed') &&
      <CurrentContests history={view === 'closed'}
        allAreas={view === 'catalog' && query.get('area') === 'todas'}
        pilotScope={access?.access === 'pilot' ? access.scope : undefined} />}
    {canRead && view === 'document' && <OfficialDocument locator={query.get('edital')!} page={query.get('pagina')} />}
    {canRead && view === 'history' && <HistoricalReferences after={query.get('depois')} />}
    {canRead && view === 'reference' && <HistoricalReference offeringId={query.get('referencia')!} />}
    {showAccount && <AccountPanel onSessionChange={setSignedIn} />}
    {view === 'account' && signedIn && <ReviewedReplacements />}
    <footer className="colophon">
      <a href="/" aria-label="Dentro, início">dentro<span>.</span></a>
      <span>Concursos públicos · Evidência oficial</span>
    </footer>
  </main>;
}

createRoot(document.getElementById('root')!).render(<App/>);

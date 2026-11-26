import React, {useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {AccountPanel} from './AccountPanel';
import {CurrentContests, type ScopeEntry} from './CurrentContests';
import {Coverage} from './Coverage';
import {catalogNavigation} from './catalogScope';
import {OfficialDocument} from './OfficialDocument';
import {HistoricalReference} from './HistoricalReference';
import {HistoricalReferences} from './HistoricalReferences';
import {ReviewedReplacements} from './ReviewedReplacements';
import './style.css';

type Access = {access: 'pilot'; scope: ScopeEntry[]} | {access: 'account' | 'closed'};
type View = 'catalog' | 'closed' | 'history' | 'reference' | 'account' | 'document' | 'coverage';

const pageHeadings: Record<View, [string, string?]> = {
  catalog: ['Guia de concursos', 'Consulte as oportunidades do seu recorte e acompanhe as publicações de cada órgão.'],
  closed: ['Concursos encerrados', 'Concursos com homologação final ou cancelamento publicado.'],
  history: ['Editais históricos', 'Editais e cargos preservados para consulta.'],
  reference: ['Edital histórico'],
  coverage: ['Cobertura das fontes', 'Consulte a situação dos Diários Oficiais por localidade, esfera e poder.'],
  document: ['Acervo do concurso'],
  account: ['Área pessoal', 'Entre para editar suas preferências ou consultar seus documentos.'],
};

function pageView(query: URLSearchParams): View {
  if (query.get('cobertura') === '1') return 'coverage';
  if (query.has('edital')) return 'document';
  if (query.has('referencia')) return 'reference';
  if (query.get('historico') === '1') return 'history';
  if (query.get('encerrados') === '1') return 'closed';
  if (query.get('conta') === '1') return 'account';
  return 'catalog';
}

function Masthead({view, mode}: {view: View; mode: Access['access'] | undefined}) {
  const links = [
    {view: 'catalog', path: '/', label: 'Oportunidades'},
    {view: 'closed', path: '/?encerrados=1', label: 'Arquivo'},
    {view: 'coverage', path: '/?cobertura=1', label: 'Cobertura'},
    {view: 'account', path: '/?conta=1', label: 'Área pessoal'},
  ];
  return <header className="masthead">
    <a className="wordmark" href="/" aria-label="Dentro, início"><span className="brand-symbol" aria-hidden="true" />Dentro</a>
    <nav aria-label="Catálogo" className="masthead-nav">
      {links.map(link => <a key={link.view} href={link.view === 'catalog' || link.view === 'closed' ? catalogNavigation(link.path) : link.path}
        aria-current={view === link.view || (['reference','history'].includes(view) && link.view === 'closed') ? 'page' : undefined}>
        {link.label}
      </a>)}
    </nav>
    {mode === 'pilot' && <span className="edition-label">Edição piloto</span>}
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
  const showAccount = view === 'account' || view !== 'coverage' && access?.access === 'account' && !signedIn;
  return <main className="publication">
    <a className="skip-link" href="#conteudo">Ir ao conteúdo</a>
    <Masthead view={view} mode={access?.access} />
    <section className="page-heading" aria-labelledby="page-title" id="conteudo">
      <div className="heading-copy">
      <h1 id="page-title">{heading}</h1>
      {description && <p className="deck">{description}</p>}
      </div>
      {view === 'catalog' && <a className="coverage-note" href="/?cobertura=1">
        <strong>Cobertura parcial</strong><span>Consultar fontes por localidade <span aria-hidden="true">↗</span></span>
      </a>}
    </section>
    {!access && view !== 'account' && view !== 'coverage' && <p role="status">{accessError ? 'Catálogo indisponível.' : 'Consultando catálogo…'}</p>}
    {access?.access === 'closed' && view !== 'account' && view !== 'coverage' && <p role="status">Catálogo indisponível neste ambiente.</p>}
    {view === 'coverage' && <Coverage />}
    {canRead && ['closed', 'history', 'reference'].includes(view) && <nav className="area-switch archive-switch" aria-label="Coleções do arquivo">
      <a href="/?encerrados=1" aria-current={view === 'closed' ? 'page' : undefined}>Concursos encerrados</a>
      <a href="/?historico=1" aria-current={view !== 'closed' ? 'page' : undefined}>Editais históricos</a>
    </nav>}
    {canRead && (view === 'catalog' || view === 'closed') &&
      <CurrentContests history={view === 'closed'}
        allAreas={query.get('area') === 'todas'}
        pilotScope={access?.access === 'pilot' ? access.scope : undefined} />}
    {canRead && view === 'document' && <OfficialDocument locator={query.get('edital')!} page={query.get('pagina')} attachment={query.get('attachment')} version={query.get('versao')} />}
    {canRead && view === 'history' && <HistoricalReferences after={query.get('depois')} />}
    {canRead && view === 'reference' && <HistoricalReference offeringId={query.get('referencia')!} />}
    {showAccount && <AccountPanel onSessionChange={setSignedIn} />}
    {view === 'account' && signedIn && <ReviewedReplacements />}
    <footer className="colophon">
      <a href="/" aria-label="Dentro, início">Dentro</a>
      <span>Concursos públicos · Evidência oficial</span>
    </footer>
  </main>;
}

createRoot(document.getElementById('root')!).render(<App/>);

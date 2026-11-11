import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, type Catalog, type CatalogItem, type StudyDocument, type ChatReply, type SourceRun, type SourceStatus, type SourceChange, type Observation, type SourceDefinition, type RegionalPreferences } from './api';
import './style.css';
import { OfficialLibrary } from './official-library';
import { CatalogPublicationStatus, CollectionCoverage } from './collection-coverage';
import { ContestEvidence } from './contest-evidence';
import { allowsProfileAnalysis, filterCatalog, type LifecycleFilter } from './catalog-lifecycle';
import { LifecycleBadge, LifecycleFilters, LifecycleDetail } from './lifecycle-status';
import { RegionalSettings } from './regional-settings';
import { regionalSummary } from './regions';
import { ProfileContext } from './profile-context';
import { GovernmentBranchLabel } from './government-branch';
import { SourceRegistryReview } from './source-review';
import { AnswerEvidence } from './answer-evidence';
import { Discoveries } from './discoveries';

type Section = 'catalog' | 'profile' | 'materials' | 'chat' | 'admin';

const sections: { key: Section; number: string; name: string; short: string }[] = [
  { key: 'catalog', number: '01', name: 'Concursos', short: 'Catálogo' },
  { key: 'profile', number: '02', name: 'Meu perfil', short: 'Perfil' },
  { key: 'materials', number: '03', name: 'Materiais', short: 'PDFs' },
  { key: 'chat', number: '04', name: 'Assistente', short: 'Chat' },
  { key: 'admin', number: '05', name: 'Administração', short: 'Admin' },
];



function readable(value: string | null | undefined) {
  if (!value) return 'Não informado';
  const labels: Record<string, string> = {
    authorized: 'Autorizado', published: 'Edital publicado', open: 'Inscrições abertas',
    closed: 'Inscrições encerradas', confirmed_it: 'Cargo compatível', unconfirmed: 'Cargo não confirmado',
    federal: 'Federal', state: 'Estadual', municipal: 'Municipal', statutory: 'Estatutário', clt: 'CLT', unknown: 'Não confirmado',
  };
  return labels[value.toLowerCase()] || value.replaceAll('_', ' ');
}

function date(value: string | null) {
  if (!value) return 'Ainda não publicada';
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [year, month, day] = value.split('-');
    return `${day}/${month}/${year}`;
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? 'Data indisponível' : new Intl.DateTimeFormat('pt-BR', { dateStyle: 'medium', timeStyle: 'short' }).format(parsed);
}

function sourceLocation(item: CatalogItem) {
  const location = item.source_location;
  if (!location) return null;
  return [location.page != null ? `Página ${location.page}` : '', location.sheet ? `Aba ${location.sheet}` : '', location.row != null ? `linha ${location.row}` : ''].filter(Boolean).join(' · ') || null;
}

function runStatus(status: string) {
  const labels: Record<string, string> = { partial: 'Consulta parcial', failed: 'Falhou', success: 'Concluída' };
  return labels[status] || status;
}

function SourceProgress({ run }: { run: SourceRun | null | undefined }) {
  if (!run || run.status === 'failed') return null;
  return <>{run.search_batch && <span>Páginas da busca: {run.search_batch.pages_processed} de {run.search_batch.total_pages ?? 'total desconhecido'}</span>}
    {run.document_batch && <span>Lote atual: {run.document_batch.processed} publicações · posição {run.document_batch.offset + run.document_batch.processed} de {run.document_batch.total_candidates}</span>}
    {run.resource_inventory && <span>Inventário deste lote: {run.resource_inventory.resources_observed} recursos observados · {run.resource_inventory.pending_downloads} arquivos aguardando download</span>}
    {run.sweep_complete === false && <span>Coleta em andamento · continuação automática agendada</span>}</>;
}

function sourceUrl(value: string) {
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : undefined;
  } catch {
    return undefined;
  }
}

function App() {
  const [section, setSection] = useState<Section>('catalog');
  const [catalogView, setCatalogView] = useState<'active' | 'followed' | 'history'>('active');
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [catalogError, setCatalogError] = useState('');
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [lifecycleFilter, setLifecycleFilter] = useState<LifecycleFilter>('all');
  const [selected, setSelected] = useState<CatalogItem | null>(null);
  const detailRequest = useRef(0);
  const [selectedOpportunity, setSelectedOpportunity] = useState<CatalogItem | null>(null);
  const [detailError, setDetailError] = useState('');
  const [detailLoading, setDetailLoading] = useState(false);
  const [user, setUser] = useState('');
  const [profile, setProfile] = useState('');
  const [profileState, setProfileState] = useState('');
  const [loginError, setLoginError] = useState('');
  const [loginPending, setLoginPending] = useState(false);
  const [checkingSession, setCheckingSession] = useState(true);
  const [regions, setRegions] = useState<RegionalPreferences | null>(null);
  const [regionsError, setRegionsError] = useState('');
  const [regionsVersion, setRegionsVersion] = useState(0);
  const [configurationVersion, setConfigurationVersion] = useState(0);
  const catalogRequests = useRef({ version: 0, loaded: false });

  const loadCatalog = useCallback(async (quiet = false) => {
    const version = ++catalogRequests.current.version;
    const blocking = !quiet || !catalogRequests.current.loaded;
    if (blocking) { setLoading(true); setCatalogError(''); }
    try {
      const next = await api.catalog(catalogView);
      if (version !== catalogRequests.current.version) return;
      catalogRequests.current.loaded = true;
      setCatalog(next);
      setSelected(current => current ? next.items.find(item => item.id === current.id) || null : null);
      setSelectedOpportunity(current => current ? next.items.find(item => item.id === current.id) || null : null);
    }
    catch { if (version === catalogRequests.current.version && blocking) setCatalogError('Não foi possível carregar o catálogo. Verifique a conexão e tente novamente.'); }
    finally { if (version === catalogRequests.current.version) setLoading(false); }
  }, [catalogView]);

  useEffect(() => { void loadCatalog(); }, [loadCatalog]);

  const refreshCatalogQuietly = useCallback(() => { void loadCatalog(true); }, [loadCatalog]);

  useEffect(() => {
    void loadCatalog();
    void api.me().catch(() => api.developmentLogin()).then(async account => {
      setUser(account.username);
      const saved = await api.profile();
      setProfile(saved.profile_text);
      await loadCatalog(true);
    }).catch(() => {}).finally(() => setCheckingSession(false));
  }, []);

  useEffect(() => {
    if (!user) return;
    let active = true;
    setRegions(null); setRegionsError('');
    void api.regions().then(result => { if (active) setRegions(result); })
      .catch(() => { if (active) setRegionsError('Não foi possível carregar sua pesquisa salva.'); });
    return () => { active = false; };
  }, [user, regionsVersion]);

  function savedRegions(value: RegionalPreferences) {
    setRegions(value);
    setConfigurationVersion(version => version + 1);
    setSelected(null); setSelectedOpportunity(null);
    void loadCatalog(true);
  }

  const items = useMemo(() => filterCatalog(catalog?.items || [], query, filter, lifecycleFilter), [catalog, query, filter, lifecycleFilter]);

  useEffect(() => {
    if (!selected || section !== 'catalog') return;
    const identity = selected.id;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try { const item = await api.detail(identity); if (active) setSelected(item); }
      catch { if (active) { setSelected(null); setDetailError('Detalhes indisponíveis enquanto as evidências são revalidadas.'); } }
      finally { if (active) timer = setTimeout(() => void refresh(), 5000); }
    }
    timer = setTimeout(() => void refresh(), 5000);
    return () => { active = false; clearTimeout(timer); };
  }, [selected?.id, section]);

  function selectLifecycle(stage: LifecycleFilter) {
    setLifecycleFilter(stage);
    if (stage === 'authorized') setFilter('all');
  }

  async function openItem(id: string) {
    const request = ++detailRequest.current;
    setDetailLoading(true); setDetailError(''); setSelected(null);
    try { const item = await api.detail(id); if (request === detailRequest.current) setSelected(item); }
    catch { if (request === detailRequest.current) setDetailError('Não foi possível carregar os detalhes deste concurso.'); }
    finally { if (request === detailRequest.current) setDetailLoading(false); }
  }

  async function login(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setLoginError(''); setLoginPending(true);
    const form = new FormData(event.currentTarget);
    try {
      const account = await api.login(String(form.get('username') || ''), String(form.get('password') || ''));
      const saved = await api.profile();
      setProfile(saved.profile_text);
      setUser(account.username);
      await loadCatalog();
    } catch { setLoginError('Não foi possível entrar ou carregar o perfil. Confira suas credenciais e tente novamente.'); }
    finally { setLoginPending(false); }
  }

  async function saveProfile(event: React.FormEvent) {
    event.preventDefault(); setProfileState('Salvando…');
    try { await api.saveProfile(profile); setProfileState('Perfil salvo.'); }
    catch { setProfileState('Não foi possível salvar o perfil. Tente novamente.'); }
  }

  async function logout() {
    try { await api.logout(); setUser(''); setRegions(null); setProfile(''); setProfileState(''); await loadCatalog(); }
    catch { setProfileState('Não foi possível sair. Tente novamente.'); }
  }

  return <div className="app-shell">
    <aside className="sidebar">
      <button className="brand" onClick={() => { setSection('catalog'); setSelected(null); }} aria-label="Ir para concursos">
        <span className="brand-mark" aria-hidden="true">d<span>.</span></span><span className="brand-name">dentro<span> / concursos</span></span>
      </button>
      <div className="nav-label">ESPAÇO DE TRABALHO</div>
      <nav aria-label="Navegação principal">
        {sections.map(item => <button key={item.key} className={`nav-item ${section === item.key ? 'active' : ''}`} aria-current={section === item.key ? 'page' : undefined} onClick={() => { setSection(item.key); setSelected(null); }}><span className="nav-number">{item.number}</span><span className="nav-name">{item.name}</span><span className="nav-short">{item.short}</span><span className="nav-arrow">↗</span></button>)}
      </nav>
      <div className="sidebar-footer"><span className="status-dot" /> <span>FEITO PARA PREPARAR<br /><strong>COM CLAREZA.</strong></span></div>
    </aside>
    <div className="main-shell">
      <header className="topbar"><div><span className="crumb-muted">Dentro</span><span className="crumb-slash">/</span><span>{sections.find(item => item.key === section)?.name}</span></div><span className="top-label">CONCURSOS <span className="top-bullet">●</span> BRASIL</span></header>
      <main className="content">
        {section === 'catalog' ? <>
          <div className="page-intro"><div><div className="eyebrow"><span className="accent-line" />INTELIGÊNCIA PARA SUA PRÓXIMA CONQUISTA</div><h1>Encontre seu<br /><em>próximo caminho.</em></h1><p>Concursos das suas regiões e áreas de interesse para acompanhar, analisar e escolher com mais clareza.</p></div><div className="intro-index"><span>CATÁLOGO</span><strong>01—05</strong><small>{regionalSummary(regions)}</small></div></div>
          <div className="summary-strip"><div><span>REGIÕES DA SUA CONTA</span><strong>{regionalSummary(regions)}</strong></div><div><span>ÁREA DE INTERESSE</span><strong>{"Cargos específicos de tecnologia da informação"}</strong></div><div><span>ÚLTIMA PUBLICAÇÃO</span><strong>{date(catalog?.last_published_at || null)}</strong></div><div className="summary-end">↗</div></div>
          <CatalogPublicationStatus pending={catalog?.catalog_pending} />
          {user ? regions ? <RegionalSettings key={user} value={regions} onSaved={savedRegions} onUpdated={refreshCatalogQuietly} /> : <div className="regional-settings" role={regionsError ? 'alert' : 'status'}>{regionsError || 'Carregando sua pesquisa…'}{regionsError && <button className="text-button" onClick={() => setRegionsVersion(value => value + 1)}>Tentar novamente</button>}</div> : !checkingSession && <div className="regional-settings"><p>Entre na sua conta para salvar esferas, poderes e localidades.</p><button className="text-button" onClick={() => setSection('profile')}>Entrar e configurar pesquisa ↗</button></div>}
          <CollectionCoverage key={`coverage:${user}:${configurationVersion}`} catalogRevision={catalog?.catalog_revision} preferences={regions} onCatalogChange={refreshCatalogQuietly} />
          {user && regions?.configured && <Discoveries key={`discoveries:${user}:${configurationVersion}`} revision={catalog?.catalog_revision} />}
          <div className="section-heading"><div><div className="eyebrow">EXPLORAR OPORTUNIDADES</div><h2>Concursos <span>em foco</span></h2></div><div className="count">{loading || catalogError ? '—' : String(items.length).padStart(2, '0')} <span>RESULTADOS</span></div></div>
          <p className="detail-note">Oportunidades autorizadas ou com inscrições futuras ou abertas. Inscrições encerradas ficam em Acompanhados; concursos homologados ficam no Histórico.</p>
          <div className="refresh-actions" aria-label="Visão do catálogo">{([
            ['active', 'Oportunidades'], ['followed', 'Acompanhados'], ['history', 'Histórico'],
          ] as const).map(([view, label]) => <button key={view} className="outline-button"
            disabled={view !== 'active' && !user} aria-pressed={catalogView === view}
            onClick={() => { setCatalogView(view); setLifecycleFilter('all'); setSelected(null); }}>{label}</button>)}</div>
          {!loading && !catalogError && <LifecycleFilters activeOnly={catalogView === 'active'} items={catalog?.items || []} selected={lifecycleFilter} onChange={selectLifecycle} />}
          <div className="toolbar"><label className="search"><span aria-hidden="true">⌕</span><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Buscar por órgão, sigla, concurso ou local" aria-label="Buscar concursos" /></label><label className="filter"><span>ÁREA DE INTERESSE</span><select value={filter} onChange={event => setFilter(event.target.value)} aria-label="Filtrar confirmação de interesse"><option value="all">Todos</option><option value="confirmed_it">Confirmados</option><option value="unconfirmed">Não confirmados</option></select></label></div>
          {loading ? <div className="notice" role="status">Carregando concursos…</div> : catalogError ? <div className="notice" role="alert"><p>{catalogError}</p><button className="text-button" onClick={() => void loadCatalog()}>Tentar novamente ↗</button></div> : items.length === 0 ? <div className="empty"><div className="empty-symbol">↗</div><div><h3>{regions && !regions.configured ? 'Configure sua pesquisa.' : 'Nenhum concurso encontrado.'}</h3><p>{regions && !regions.configured ? 'Salve regiões, poderes e termos; cadastre os canais oficiais que o crawler deve consultar.' : catalog?.items.length ? 'Tente outro termo de busca ou altere o filtro.' : 'Quando houver dados publicados, eles aparecerão aqui.'}</p></div></div> : <div className="catalog-list">{items.map(item => <button key={item.id} className="catalog-row" onClick={() => void openItem(item.id)}><span className="row-number">{readable(item.jurisdiction)}</span><span className="row-main"><strong>{item.title}</strong><small>{item.institution}</small><span className="row-lifecycle"><LifecycleBadge item={item} /><GovernmentBranchLabel item={item} />{item.details?.banca && <small>{item.details.banca.name}</small>}</span></span><span className="row-place">{item.location_unconfirmed ? "Lotação a confirmar" : readable(item.workplace)}</span><span className={`tag ${item.role_status === 'unconfirmed' ? 'tag-unconfirmed' : ''}`}>{item.role_status === 'unconfirmed' ? 'Cargo de interesse a confirmar' : readable(item.role_status)}</span><span className="row-arrow">↗</span></button>)}</div>}
          {(detailLoading || detailError || selected) && <section className="detail" aria-label="Detalhes do concurso"><div className="detail-heading"><div><div className="eyebrow">DETALHES DO CONCURSO</div><h2>{selected?.title || 'Carregando detalhes'}</h2></div><button className="close-button" onClick={() => { detailRequest.current += 1; setSelected(null); setDetailError(''); setDetailLoading(false); }} aria-label="Fechar detalhes">×</button></div>{detailLoading ? <p role="status">Carregando…</p> : detailError ? <p role="alert">{detailError}</p> : selected && <><LifecycleDetail item={selected} /><GovernmentBranchLabel item={selected} /><div className="detail-grid"><Detail label="ÓRGÃO" value={selected.institution} /><Detail label="ESFERA" value={readable(selected.jurisdiction)} /><Detail label="ÁREA DE INTERESSE" value={selected.role_status === 'unconfirmed' ? 'Cargo de interesse a confirmar' : readable(selected.role_status)} /><Detail label="LOTAÇÃO" value={selected.location_unconfirmed ? "Lotação a confirmar" : readable(selected.workplace)} /><Detail label="REGIME" value={readable(selected.regime)} /><Detail label="VERIFICAÇÃO" value={selected.verification === 'automatic_evidence' ? 'Classificação automática com evidências' : 'Revisão administrativa'} /></div><div className="source-evidence"><div className="eyebrow">EVIDÊNCIA DISPONÍVEL</div><p>Publicação na fonte: {selected.source_published_at ? date(selected.source_published_at) : 'não identificada'} · Verificação da fonte: {selected.source_checked_at ? date(selected.source_checked_at) : 'não registrada'}</p>{sourceLocation(selected) && <p>{sourceLocation(selected)}</p>}</div>{sourceUrl(selected.source_url) && <a className="primary-link" href={sourceUrl(selected.source_url)} target="_blank" rel="noreferrer">Consultar fonte oficial ↗</a>} <button className="outline-button" onClick={() => { setSelectedOpportunity(selected); setSection('chat'); }}>Conversar sobre o concurso ↗</button><p className="detail-note">Consulte a fonte oficial para confirmar informações e atualizações.</p><ContestEvidence item={selected} /><OfficialLibrary opportunityId={selected.id} showFollowing={!!user} onFollowingChange={refreshCatalogQuietly} allowHistory={!!user && allowsProfileAnalysis(selected)} /><ReviewHistory item={selected} /></>}</section>}
        </> : <Workspace section={section} catalogItems={catalog?.items || []} onPublished={() => loadCatalog()} opportunity={selectedOpportunity} clearOpportunity={() => setSelectedOpportunity(null)} user={user} profile={profile} setProfile={setProfile} profileState={profileState} saveProfile={saveProfile} login={login} loginError={loginError} loginPending={loginPending} checkingSession={checkingSession} logout={logout} />}
      </main>
      <footer className="footer"><span>DENTRO <span className="footer-accent">/</span> CONCURSOS</span><span>INFORMAÇÃO PARA DECIDIR MELHOR.</span><span>FEDERAL · ESTADUAL · MUNICIPAL</span></footer>
    </div>
  </div>;
}

function Detail({ label, value }: { label: string; value: string }) {
  return <div><span>{label}</span><strong>{value}</strong></div>;
}

function ReviewHistory({ item }: { item: CatalogItem }) {
  if (!item.history?.length) return null;
  return <div className="document-list"><div className="eyebrow">HISTÓRICO DE REVISÕES</div><p>Valores registrados em cada revisão; consulte a fonte para confirmar o contexto.</p>{item.history.map((version, index) => <div className="run-row" key={`${version.recorded_at}-${index}`}><strong>{version.title} · {readable(version.status)}</strong><span>Revisão: {date(version.recorded_at)} · Prazo de inscrição: {version.registration_deadline ? date(version.registration_deadline) : 'não informado'}</span>{sourceUrl(version.source_url) && <a className="text-button" href={sourceUrl(version.source_url)} target="_blank" rel="noreferrer">Consultar fonte ↗</a>}</div>)}</div>;
}

function Workspace({ section, catalogItems, onPublished, opportunity, clearOpportunity, user, profile, setProfile, profileState, saveProfile, login, loginError, loginPending, checkingSession, logout }: {
  section: Exclude<Section, 'catalog'>; catalogItems: CatalogItem[]; onPublished: () => Promise<void>; opportunity: CatalogItem | null; clearOpportunity: () => void; user: string; profile: string; setProfile: (value: string) => void; profileState: string;
  saveProfile: (event: React.FormEvent) => void; login: (event: React.FormEvent<HTMLFormElement>) => void;
  loginError: string; loginPending: boolean; checkingSession: boolean; logout: () => void;
}) {
  const title = section === 'profile' ? 'Seu ponto de partida.' : section === 'materials' ? 'Sua biblioteca.' : section === 'chat' ? 'Uma conversa com contexto.' : 'Fontes e atualizações.';
  return <><div className="workspace-intro"><div className="eyebrow"><span className="accent-line" />SEU ESPAÇO DE ESTUDO</div><h1>{title}</h1><p>{section === 'profile' ? 'Registre seu contexto para construir uma preparação que faça sentido para você.' : section === 'materials' ? 'Seus materiais de estudo, em um só lugar.' : section === 'chat' ? 'Explore seus concursos e materiais com ajuda do assistente.' : 'Acompanhe verificações de fontes e revise as publicações encontradas.'}</p></div>
    {checkingSession ? <div className="panel" role="status">Verificando sessão…</div> : !user ? <section className="panel login-panel"><div className="panel-heading"><div><div className="eyebrow">ACESSO PRIVADO</div><h2>Entre no seu espaço</h2></div><span>01 / 01</span></div><p>Seu perfil e seus materiais são privados.</p><form onSubmit={login} className="form"><label>Usuário<input name="username" autoComplete="username" required /></label><label>Senha<input name="password" type="password" autoComplete="current-password" required /></label>{loginError && <p className="error" role="alert">{loginError}</p>}<button className="primary-button" disabled={loginPending}>{loginPending ? 'Entrando…' : 'Entrar'} <span>↗</span></button></form></section> : <><div className="account-bar"><span>CONECTADO COMO <strong>{user}</strong></span><button className="text-button" onClick={logout}>Sair ↗</button></div>{section === 'profile' ? <section className="panel"><div className="panel-heading"><div><div className="eyebrow">PERFIL PESSOAL</div><h2>Sobre você</h2></div><span>01 / 01</span></div><p>Conte sobre sua experiência, objetivos, rotina e forma de estudar.</p><form onSubmit={saveProfile} className="form"><label>Seu contexto<textarea value={profile} onChange={event => setProfile(event.target.value)} rows={12} placeholder="Escreva aqui sua análise de perfil…" /></label><div className="form-actions"><button className="primary-button">Salvar perfil <span>↗</span></button><span role="status">{profileState}</span></div></form></section> : section === 'admin' ? <Admin catalogItems={catalogItems} onPublished={onPublished} /> : <Documents section={section} opportunity={opportunity} clearOpportunity={clearOpportunity} />}</>}
  </>;
}



function ObservationEvidence({ observation }: { observation: Observation }) {
  const statuses: Record<string, string> = { extracted: 'Texto extraído', extracted_partial: 'Extração parcial', needs_ocr: 'Precisa de OCR', extraction_failed: 'Falha na extração', pending: 'Aguardando processamento', waiting_vision: 'Aguardando leitura visual', quarantined: 'Arquivo preservado · validação não concluída' };
  const kinds: Record<string, string> = { role: 'Cargo', selection: 'Tipo de seleção', regime: 'Regime', amendment: 'Retificação', authorization: 'Autorização', dates: 'Datas' };
  return <div className="review-evidence"><div className="eyebrow">TRECHOS PARA CONFERÊNCIA</div><p>Trechos identificados automaticamente são apenas pistas; confira o documento completo antes de publicar.</p>{!observation.documents?.length && !observation.document_errors?.length && <p>Nenhum documento processado para esta publicação.</p>}{observation.documents?.map((document, index) => <div className="evidence-document" key={`${document.url}-${index}`}><strong>{statuses[document.status] || document.status}</strong>{sourceUrl(document.url) && <a className="text-button" href={sourceUrl(document.url)} target="_blank" rel="noreferrer">Abrir documento ↗</a>}{document.text_normalization && <p>Texto normalizado após extração · arquivo original preservado.</p>}{document.error && <p>Erro: {document.error}</p>}{document.evidence.length ? document.evidence.map((evidence, i) => <div className="evidence-passage" key={`${evidence.kind}-${evidence.page}-${i}`}><span>{kinds[evidence.kind] || evidence.kind}{evidence.page != null ? ` · página ${evidence.page}` : ''}</span><p>{evidence.passage}</p></div>) : <p>Nenhum trecho identificado automaticamente.</p>}</div>)}{observation.document_errors?.map((failure, index) => <div className="evidence-document" key={`${failure.url}-${index}`}><strong>Falha ao obter documento: {failure.error}</strong>{sourceUrl(failure.url) && <a className="text-button" href={sourceUrl(failure.url)} target="_blank" rel="noreferrer">Abrir documento ↗</a>}</div>)}</div>;
}

function ObservationAssessment({ observation }: { observation: Observation }) {
  const assessment = observation.assessment;
  if (!assessment) return null;
  const labels: Record<string, string> = { jurisdiction: 'Esfera', selection_kind: 'Concurso público', role_status: 'Cargo de interesse',
    regime: 'Regime jurídico', workplace: 'Lotação do cargo', registration_deadline: 'Prazo de inscrição',
    role_context: 'Cargo no quadro de vagas', role_workplace_link: 'Lotação do cargo', official_document: 'Texto oficial',
    single_contest_document: 'Documento único do concurso', act_boundary: 'Delimitação do ato', full_official_document: 'Texto oficial completo', opening_notice: 'Edital de abertura', contest_identity: 'Identidade do edital e vínculo com o ato' };
  return <div className="review-evidence"><strong>{assessment.category === 'excluded' ? 'Fora do escopo identificado' :
    assessment.auto_publish ? 'Evidências suficientes para classificação automática' : 'Revisão necessária'}</strong>
    {assessment.missing.length > 0 && <p>Falta comprovar: {assessment.missing.map(field => labels[field] || field).join(' · ')}</p>}
  </div>;
}

function EvidenceChoice({ observation }: { observation: Observation }) {
  const urls = Array.from(new Set([observation.url, observation.workbook_url, ...(observation.documents || []).map(document => document.url)].filter((url): url is string => !!url && !!sourceUrl(url))));
  return <label>Documento que comprova esta revisão<select name="evidence_document_url" defaultValue="" required><option value="" disabled>Selecione a fonte conferida</option>{urls.map(url => <option key={url} value={url}>{url}</option>)}</select></label>;
}

function Admin({ catalogItems, onPublished }: { catalogItems: CatalogItem[]; onPublished: () => Promise<void> }) {
  const [reviewTargets, setReviewTargets] = useState<CatalogItem[]>(catalogItems);
  const [sources, setSources] = useState<SourceDefinition[]>([]);
  const [runs, setRuns] = useState<SourceRun[]>([]);
  const [sourceStatus, setSourceStatus] = useState<SourceStatus[]>([]);
  const [changes, setChanges] = useState<SourceChange[]>([]);
  const [observations, setObservations] = useState<Observation[]>([]);
  const [observationCursor, setObservationCursor] = useState<number | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [busy, setBusy] = useState('');
  const [lookbackDays, setLookbackDays] = useState(7);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [reviewing, setReviewing] = useState<Observation | null>(null);
  const [reviewTarget, setReviewTarget] = useState('');
  // Keep the opened revision so refreshing source data cannot authorize a stale edit.
  const [targetSnapshot, setTargetSnapshot] = useState<CatalogItem | undefined>();
  const target = reviewTarget ? targetSnapshot : undefined;
  const [saving, setSaving] = useState(false);

  async function load() {
    setLoading(true); setError('');
    try {
      const [history, found, status, changes, definitions, targets] = await Promise.all([api.sourceRuns(), api.observations(), api.sourceStatus(), api.sourceChanges(), api.sources(), api.reviewTargets()]);
      setSources(definitions.items);
      setReviewTargets(targets.items);
      setObservationCursor(found.next_cursor);
      setRuns(history.items); setObservations(found.items); setSourceStatus(status.items); setChanges(changes.items);
    } catch { setError('Não foi possível carregar as verificações das fontes.'); }
    finally { setLoading(false); }
  }
  useEffect(() => { void load(); }, []);

  async function loadMoreObservations() {
    if (observationCursor === null) return;
    setLoadingMore(true);
    try {
      const result = await api.observations(observationCursor);
      setObservations(items => [...items, ...result.items]); setObservationCursor(result.next_cursor);
    } catch { setMessage('Não foi possível carregar as publicações anteriores.'); }
    finally { setLoadingMore(false); }
  }

  async function refresh(source: string) {
    setBusy(source); setMessage('');
    try {
      const result = await api.refresh(source, lookbackDays);
      setMessage(result.limitation);
      await Promise.all([load(), onPublished()]);
    } catch { setMessage('Não foi possível executar a verificação. Tente novamente.'); }
    finally { setBusy(''); }
  }

  async function review(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reviewing) return;
    if (target && target.revision === undefined) { setMessage('Esta versão do catálogo não permite atualizações seguras. Atualize o catálogo antes de revisar.'); return; }
    const form = new FormData(event.currentTarget);
    const value = (key: string) => String(form.get(key) || '').trim();
    setSaving(true); setMessage('');
    try {
      const reviewed = await api.review({ observation_id: reviewing.id, evidence_document_url: value('evidence_document_url'), ...(target ? { opportunity_id: target.id, expected_revision: target.revision } : {}), registration_deadline: value('registration_deadline') || null, title: value('title'), institution: value('institution'), jurisdiction: value('jurisdiction'), state_code: value('state_code').toUpperCase() || null, municipality_id: value('municipality_id') || null, status: value('status'), role_status: value('role_status'), workplace: value('workplace') || null, regime: value('regime'), selection_kind: value('selection_kind') });
      setReviewing(null); setReviewTarget(''); setMessage(reviewed.catalog_pending ? 'Revisão salva. A atualização do catálogo foi agendada.' : reviewed.catalog_included === false
        ? 'Revisão salva no arquivo. A publicação não atende à janela temporal do catálogo.'
        : 'Registro revisado e publicado no catálogo.');
      await Promise.all([load(), onPublished()]);
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Não foi possível publicar. Confira os campos e as regras de elegibilidade.'); }
    finally { setSaving(false); }
  }

  return <><SourceRegistryReview /><section className="panel"><div className="panel-heading"><div><div className="eyebrow">COLETA E REVISÃO</div><h2>Verificar fontes</h2></div><span>ACESSO ADMINISTRATIVO</span></div><p>Acompanhe a cobertura de cada fonte e os motivos para revisão. A publicação automática exige evidências suficientes; registros incertos ficam separados.</p><label className="filter"><span>PERÍODO PARA CONSULTAR NOS DIÁRIOS</span><select value={lookbackDays} disabled={!!busy} onChange={event => setLookbackDays(Number(event.target.value))}><option value={7}>Últimos 7 dias</option><option value={30}>Últimos 30 dias</option><option value={90}>Últimos 90 dias</option><option value={365}>Último ano</option><option value={730}>Últimos 2 anos</option></select></label><div className="source-list" aria-label="Situação das fontes">{sources.map(source => { const status = sourceStatus.find(item => item.source_id === source.id); const latest = status?.last_attempt; const successful = status?.last_success; return <div className="source-row" key={source.id}><div><strong>{source.label}</strong><p>{source.coverage}</p><SourceProgress run={latest} />{status?.document_retries?.length ? <span>{status.document_retries.length} documentos com nova tentativa agendada</span> : null}<span>{loading ? 'Carregando…' : error ? 'Situação indisponível' : latest ? `Última tentativa: ${date(latest.checked_at)} · ${runStatus(latest.status)}` : 'Nenhuma tentativa registrada'}</span>{successful && <span>Último contato bem-sucedido: {date(successful.checked_at)} · {runStatus(successful.status)}</span>}{latest?.limitation && <p>{latest.limitation}</p>}</div><button className="outline-button" disabled={!!busy} onClick={() => void refresh(source.id)}>{busy === source.id ? 'Verificando…' : 'Verificar agora'} ↗</button></div>; })}</div>{message && <p role="status">{message}</p>}{loading ? <p role="status">Carregando…</p> : error ? <p className="error" role="alert">{error}</p> : <><div className="document-list"><div className="eyebrow">HISTÓRICO DE VERIFICAÇÕES</div><p>São exibidas até 100 verificações recentes.</p>{runs.length ? runs.map(run => <div className="run-row" key={run.id}><strong>{run.source}</strong><span>{date(run.checked_at)} · {runStatus(run.status)}</span><p>{run.limitation}</p></div>) : <p>Nenhuma verificação realizada.</p>}</div><div className="document-list"><div className="eyebrow">MUDANÇAS EM DOCUMENTOS</div><p>Uma mudança no arquivo precisa de revisão: não significa necessariamente uma retificação.</p>{changes.length ? changes.map(change => <div className="run-row" key={change.id}><strong>{change.change === 'new' ? 'Documento novo' : 'Conteúdo alterado'} · {sources.find(source => source.id === change.source_id)?.label || change.source_id}</strong><span>Detectado em {date(change.checked_at)}</span>{sourceUrl(change.url) && <a className="text-button" href={sourceUrl(change.url)} target="_blank" rel="noreferrer">Abrir documento ↗</a>}</div>) : <p>Nenhuma mudança registrada.</p>}</div><div className="document-list"><div className="eyebrow">PUBLICAÇÕES ENCONTRADAS</div><p>As verificações mais recentes aparecem primeiro. Carregue outras páginas para consultar o histórico completo.</p>{observations.length ? observations.map((item,index) => <article className="run-row" key={`${item.run_id}-${index}`}><strong>{item.title}</strong><span>{item.institution || 'Órgão não identificado'} · {item.published_at ? date(item.published_at) : 'Data não identificada'}</span><p>{item.excerpt}</p><ObservationAssessment observation={item} />{(item.page != null || item.sheet || item.row != null) && <span>{[item.page != null ? `Página ${item.page}` : '', item.sheet ? `Aba ${item.sheet}` : '', item.row != null ? `linha ${item.row}` : ''].filter(Boolean).join(' · ')}</span>}{sourceUrl(item.workbook_url || item.url) && <a className="text-button" href={sourceUrl(item.workbook_url || item.url)} target="_blank" rel="noreferrer">Abrir publicação ↗</a>}<button className="text-button review-button" onClick={() => { setReviewTarget(''); setReviewing(item); }}>Revisar registro ↗</button></article>) : <p>Nenhuma publicação encontrada para revisão.</p>}{observationCursor !== null && <button className="outline-button" disabled={loadingMore} onClick={() => void loadMoreObservations()}>{loadingMore ? 'Carregando…' : 'Carregar publicações anteriores'} ↗</button>}</div></>}{reviewing && <form className="form review-form" onSubmit={review} key={`${reviewing.id}-${reviewTarget}`}><div className="panel-heading"><div><div className="eyebrow">REVISAR PUBLICAÇÃO</div><h2>Verifique os dados na fonte</h2></div><button type="button" className="close-button" onClick={() => setReviewing(null)} aria-label="Fechar revisão">×</button></div><p>Confirme os dados no documento oficial. Campos não comprovados devem permanecer desconhecidos.</p><p>{reviewing.title} {reviewing.page != null ? `· página ${reviewing.page}` : ''} {reviewing.sheet ? `· aba ${reviewing.sheet}` : ''} {reviewing.row != null ? `· linha ${reviewing.row}` : ''}</p>{sourceUrl(reviewing.workbook_url || reviewing.url) && <a className="text-button" href={sourceUrl(reviewing.workbook_url || reviewing.url)} target="_blank" rel="noreferrer">Consultar documento oficial ↗</a>}<ObservationAssessment observation={reviewing} /><ObservationEvidence observation={reviewing} /><EvidenceChoice observation={reviewing} /><label>Aplicar revisão a<select value={reviewTarget} onChange={event => { const id = event.target.value; setReviewTarget(id); setTargetSnapshot(reviewTargets.find(item => item.id === id)); }}><option value="">Novo concurso</option>{reviewTargets.map(item => <option key={item.id} value={item.id}>{item.title} — {item.institution}{item.category === 'review' ? ' · Revisão necessária' : ''}</option>)}</select></label>{target && <><p>Confira se a publicação se refere ao mesmo concurso. Os valores atuais foram preenchidos para revisão.</p>{target.revision === undefined && <p className="error">Esta versão do catálogo não permite atualizações seguras. Atualize o catálogo antes de revisar.</p>}<ReviewHistory item={target} /></>}<label>Título<input name="title" defaultValue={target?.title || reviewing.title} required /></label><label>Órgão<input name="institution" defaultValue={target?.institution || reviewing.institution || ''} required /></label><label>Esfera<select name="jurisdiction" defaultValue={target?.jurisdiction || ""} required><option value="" disabled>Selecione a esfera</option><option value="federal">Federal</option><option value="state">Estadual</option><option value="municipal">Municipal</option></select></label><label>UF do órgão, quando comprovada<input name="state_code" maxLength={2} pattern="[A-Za-z]{2}" placeholder="Sigla da UF" defaultValue={target?.details?.geography?.state || target?.details?.geography?.state_code || ""} /></label><label>Código IBGE do município, quando comprovado<input name="municipality_id" inputMode="numeric" pattern="[0-9]{7}" maxLength={7} defaultValue={target?.details?.geography?.municipality_id || ""} /></label><label>Situação<select name="status" defaultValue={target?.status || ""} required><option value="" disabled>Selecione a situação</option><option value="authorized">Autorizado</option><option value="published">Edital publicado</option><option value="closed">Encerrado</option></select></label><label>Área de interesse<select name="role_status" defaultValue={target?.role_status || "unconfirmed"}><option value="unconfirmed">Não confirmado</option><option value="confirmed_it">Confirmado</option><option value="other">Outro</option></select></label><label>Local de trabalho, quando confirmado<input name="workplace" defaultValue={target?.workplace || ""} /></label><label>Regime<select name="regime" defaultValue={target?.regime || "unknown"}><option value="unknown">Não confirmado</option><option value="statutory">Estatutário</option><option value="clt">CLT</option></select></label><label>Tipo de seleção<select name="selection_kind" defaultValue={target?.selection_kind || "unknown"}><option value="unknown">Não confirmado</option><option value="concurso">Concurso público</option><option value="simplified">Processo seletivo simplificado</option></select></label><label>Prazo de inscrição, quando confirmado<input type="date" name="registration_deadline" defaultValue={target?.registration_deadline || ""} /></label><button className="primary-button" disabled={saving || (!!target && target.revision === undefined)}>{saving ? 'Publicando…' : target ? 'Atualizar concurso revisado' : 'Publicar registro revisado'} ↗</button></form>}</section></>;
}

function Documents({ section, opportunity, clearOpportunity }: { section: 'materials' | 'chat'; opportunity: CatalogItem | null; clearOpportunity: () => void }) {
  const [agentEnabled, setAgentEnabled] = useState<boolean | null>(null);
  useEffect(() => { void api.runtime().then(result => setAgentEnabled(result.agent_enabled)).catch(() => setAgentEnabled(null)); }, []);
  const [documents, setDocuments] = useState<StudyDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [chatError, setChatError] = useState('');
  const [uploading, setUploading] = useState(false);
  const [uploadMessage, setUploadMessage] = useState('');
  const [processingId, setProcessingId] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [includeProfile, setIncludeProfile] = useState(true);
  const profileAllowed = !opportunity || allowsProfileAnalysis(opportunity);
  const [question, setQuestion] = useState('');
  const [officialIds, setOfficialIds] = useState<string[] | null>(null);
  const [answer, setAnswer] = useState<ChatReply | null>(null);
  const [asking, setAsking] = useState(false);
  const answerEpoch = useRef(0);
  const invalidateAnswer = useCallback(() => { answerEpoch.current += 1; setAnswer(null); setAsking(false); }, []);
  useEffect(invalidateAnswer, [opportunity?.id, invalidateAnswer]);

  async function load() {
    setLoading(true); setError('');
    try { setDocuments((await api.documents()).items); }
    catch { setError('Não foi possível carregar seus documentos.'); }
    finally { setLoading(false); }
  }

  useEffect(() => { void load(); }, []);

  async function upload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = form.elements.namedItem('pdf') as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    setUploading(true); setUploadMessage('');
    try {
      await api.upload(file);
      form.reset();
      setUploadMessage('PDF enviado. A extração do conteúdo está pendente.');
      await load();
    } catch { setUploadMessage('Não foi possível enviar o PDF. Tente novamente.'); }
    finally { setUploading(false); }
  }

  async function extract(id: string) {
    setProcessingId(id); setUploadMessage('');
    try {
      const result = await api.extract(id);
      setUploadMessage(result.status === 'needs_ocr' ? 'PDF sem texto extraível. O reconhecimento de imagem ainda não está disponível.' : result.status === 'extracted_partial' ? `Extração parcial: as primeiras ${result.extracted_pages} páginas foram processadas.` : `Extração concluída: ${result.extracted_pages} páginas.`);
      await load();
    } catch { setUploadMessage('Não foi possível extrair o PDF. Verifique o serviço de extração.'); }
    finally { setProcessingId(''); }
  }

  async function remove(id: string) {
    if (!window.confirm('Excluir este PDF e seu conteúdo extraído?')) return;
    setProcessingId(id); setUploadMessage('');
    try { await api.deleteDocument(id); setUploadMessage('PDF excluído.'); await load(); }
    catch { setUploadMessage('Não foi possível excluir o PDF.'); }
    finally { setProcessingId(''); }
  }

  async function ask(event: React.FormEvent<HTMLFormElement>) {
    if (agentEnabled !== true) { event.preventDefault(); setChatError('Assistente pausado. O processamento atual usa somente CPU.'); return; }
    event.preventDefault(); setAsking(true); setChatError(''); setAnswer(null);
    const epoch = answerEpoch.current;
    try { const reply = await api.chat(question, selected, includeProfile && profileAllowed, opportunity?.id || null, officialIds); if (epoch === answerEpoch.current) setAnswer(reply); }
    catch (error) { if (epoch === answerEpoch.current) setChatError(error instanceof Error ? error.message : 'Não foi possível consultar o assistente.'); }
    finally { if (epoch === answerEpoch.current) setAsking(false); }
  }

  return section === 'materials' ? <section className="panel"><div className="panel-heading"><div><div className="eyebrow">BIBLIOTECA PRIVADA</div><h2>Seus PDFs</h2></div><span>{String(documents.length).padStart(2, '0')} ARQUIVOS</span></div><p>Adicione seus materiais em PDF. Arquivos enviados ainda precisam ser processados antes de serem usados pelo assistente.</p><form onSubmit={upload} className="form"><label>Selecionar PDF<input name="pdf" type="file" accept="application/pdf,.pdf" required /></label><div className="form-actions"><button className="primary-button" disabled={uploading}>{uploading ? 'Enviando…' : 'Enviar PDF'} <span>↗</span></button><span role="status">{uploadMessage}</span></div></form><DocumentList documents={documents} loading={loading} error={error} processingId={processingId} extract={extract} remove={remove} /></section> : <section className="panel"><div className="panel-heading"><div><div className="eyebrow">ASSISTENTE</div><h2>Faça uma pergunta</h2></div><span>CONTEXTO PRIVADO</span></div><p>Selecione documentos processados e escolha se deseja incluir seu perfil na conversa.</p><form onSubmit={ask} className="form"><fieldset className="context-list"><legend>Contexto da conversa</legend>{opportunity && <div className="context-opportunity"><span>CONCURSO: {opportunity.title}</span><button type="button" className="text-button" onClick={clearOpportunity}>Remover</button></div>}{opportunity && <OfficialLibrary opportunityId={opportunity.id} onSelection={setOfficialIds} onEvidenceChange={invalidateAnswer} allowHistory={profileAllowed} />}<ProfileContext allowed={profileAllowed} checked={includeProfile} onChange={setIncludeProfile} />{loading ? <p>Carregando documentos…</p> : error ? <p className="error" role="alert">{error}</p> : documents.length === 0 ? <p>Nenhum PDF enviado ainda.</p> : documents.map(doc => <label className="check" key={doc.id}><input type="checkbox" disabled={!doc.extracted_pages} checked={selected.includes(doc.id)} onChange={event => setSelected(event.target.checked ? [...selected, doc.id] : selected.filter(id => id !== doc.id))} /> {doc.title} <span>{doc.extracted_pages ? `${doc.extracted_pages} páginas` : 'Extração pendente'}</span></label>)}</fieldset><label>Pergunta<textarea value={question} onChange={event => setQuestion(event.target.value)} rows={4} required placeholder="O que você gostaria de entender?" /></label><button className="primary-button" disabled={asking || agentEnabled !== true}>{agentEnabled === false ? 'Assistente pausado · somente CPU' : asking ? 'Consultando…' : 'Perguntar'} <span>↗</span></button></form>{asking && <p role="status">Consultando os documentos oficiais. Se as GPUs estiverem ocupadas, sua consulta aguarda na fila; isso pode levar alguns minutos.</p>}{chatError && <p className="error" role="alert">{chatError}</p>}{answer && <div className="answer"><div className="eyebrow">RESPOSTA</div><p>{answer.answer}</p>{answer.context_notice && <p>{answer.context_notice}</p>}{answer.citations.length > 0 && <><div className="eyebrow citations-label">FONTES</div><ul>{answer.citations.map((citation, index) => <li key={`${citation.document_id}-${citation.page}-${index}`}>{sourceUrl(citation.source_url || '') ? <a href={sourceUrl(citation.source_url || '')} target="_blank" rel="noreferrer">{citation.title}</a> : citation.title}{citation.page != null ? ` · página ${citation.page}` : ''}</li>)}</ul></>}<AnswerEvidence answer={answer} />{answer.unsupported_citations && <p className="error">Parte das citações não pôde ser confirmada. Confira as fontes antes de usar a resposta.</p>}</div>}</section>;
}

function DocumentList({ documents, loading, error, processingId, extract, remove }: { documents: StudyDocument[]; loading: boolean; error: string; processingId: string; extract: (id: string) => void; remove: (id: string) => void }) {
  return <div className="document-list"><div className="eyebrow">ARQUIVOS ENVIADOS</div>{loading ? <p role="status">Carregando…</p> : error ? <p className="error" role="alert">{error}</p> : documents.length ? documents.map(doc => <div className="document-row" key={doc.id}><div><strong>{doc.title}</strong><span>{doc.status === 'needs_ocr' ? 'Precisa de OCR' : doc.status === 'extracted_partial' ? `${doc.extracted_pages} páginas extraídas · parcial` : doc.extracted_pages ? `${doc.extracted_pages} páginas extraídas` : 'Extração pendente'}</span></div><div className="document-actions"><button className="text-button" disabled={!!processingId} onClick={() => void extract(doc.id)}>{processingId === doc.id ? 'Aguarde…' : 'Extrair texto ↗'}</button><button className="text-button" disabled={!!processingId} onClick={() => void remove(doc.id)}>Excluir</button></div></div>) : <p>Nenhum PDF enviado ainda.</p>}</div>;
}

const root = document.getElementById('root');
if (!root) throw new Error('Elemento raiz não encontrado.');
createRoot(root).render(<React.StrictMode><App /></React.StrictMode>);

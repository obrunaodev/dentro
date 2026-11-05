import React, { useEffect, useRef, useState } from 'react';
import { api, type RegistrySource, type SourceDecisionBody, type RegistryPage, type RegionalScope, type GovernmentBranch } from './api';
import { governmentBranches, regionalScopes } from './regions';

const authorityLabels: Record<string, string> = { pending: 'Identidade a confirmar', approved: 'Fonte confirmada', rejected: 'Fonte rejeitada', seeded: 'Fonte do inventário inicial' };
const technicalLabels: Record<string, string> = { sample_validated: 'Amostra de publicação legível', navigation_validated: 'Navegação de concursos legível; documentos ainda não validados', unsupported: 'Leitor precisa de configuração ou extensão', needs_ocr: 'PDF com páginas que o OCR não conseguiu ler', blocked: 'Falha de acesso ou leitura', document_only: 'Documento isolado; falta um canal de publicações' };
const reasons: Record<string, string> = { no_supported_document_links: 'O leitor não encontrou links de publicações que consiga processar.',
  exact_concurso_page_verified: 'O leitor confirmou uma única página de concurso vinculada pelo órgão. Os arquivos e todo o histórico ainda não foram validados.',
  exact_concurso_page_structure_or_identity_unconfirmed: 'O vínculo com a banca foi confirmado pelo órgão, mas o leitor não confirmou a estrutura da página e o número do edital esperado. A leitura exige correção técnica; isso não significa que o concurso não exista.',
  institution_contest_navigation_readable: 'O portal permite descobrir concursos. Os editais e seus dados ainda precisam ser coletados e validados.',
  no_contest_navigation_or_notice: 'A página não apresentou navegação de concursos ou texto de edital suficiente para iniciar a coleta.',
  listing_request_failed: 'Não foi possível acessar a página da fonte.', document_request_failed: 'Os arquivos encontrados não puderam ser lidos.',
  publication_sample_readable: 'Uma amostra de diário datada foi extraída. Isso não comprova todas as edições nem o histórico.',
  configured_publication_readable: 'O crawler executou a configuração de busca e extraiu uma publicação datada. Isso não comprova todo o histórico.',
  scanned_document: 'O texto dessas páginas não foi recuperado. O trabalhador tentará novamente; a fonte ainda não comprovou uma publicação legível.', sample_not_confirmed_as_publication: 'O texto extraído não comprovou uma edição de diário oficial.',
  static_document_only: 'O endereço aponta para um arquivo, não para uma lista de novas publicações.' };

/** Explain engineering readiness separately from the administrator's authority decision. */
export function TechnicalResult({ source }: { source: RegistrySource }) {
  const validation = source.protocol_validation;
  return <div className="source-technical"><div className="eyebrow">LEITURA PELO CRAWLER · RESPONSABILIDADE DA ENGENHARIA</div>
    {!validation ? <p>Ainda não testada. O trabalhador de validação fará a leitura em segundo plano.</p> : <>
      <strong>{technicalLabels[validation.status] || 'Resultado ainda não classificado'}</strong>
      <p>{validation.reason ? reasons[validation.reason] || 'O resultado exige investigação técnica.' : 'Consulte as amostras e os erros abaixo.'}</p>
      {validation.samples.map(sample => <div className="source-proof" key={sample.url}>
        <a href={safeLink(sample.url)} target="_blank" rel="noreferrer">Abrir arquivo publicado ↗</a>
        <span>{sample.status === 'readable' ? 'Texto extraído' : sample.status === 'needs_ocr' ? 'Sem texto extraível' : 'Publicação não confirmada'}</span>
        <a href={api.sourceEvidenceUrl(source.id, sample.archive_key)} target="_blank" rel="noreferrer">Ver cópia arquivada ↗</a>
        {sample.excerpt && <blockquote>{sample.excerpt}</blockquote>}
      </div>)}
      {validation.errors.map((error, index) => <p key={index}>Erro técnico: {typeof error === 'string' ? error : `${error.type}${error.http_status ? ` · HTTP ${error.http_status}` : ''}${error.message ? ` · ${error.message}` : ''}`}</p>)}
      {validation.pages?.map(page => <a key={page.archive_key} href={api.sourceEvidenceUrl(source.id, page.archive_key)} target="_blank" rel="noreferrer">Ver página usada na validação ↗</a>)}
    </>}
    {source.automatic_repair && <div className="source-proof"><strong>Correção automática · {source.automatic_repair.model}</strong>
      <p>{source.collector_ready ? 'A fonte já possui um leitor validado e está disponível para coleta. A investigação abaixo é anterior a essa correção.' : source.automatic_repair.status === 'repaired' ? 'Um endereço observado foi confirmado e uma publicação foi extraída. O crawler usará o leitor corrigido.' : 'O agente ainda não conseguiu comprovar um endereço substituto com publicação legível. A fonte continua fora da coleta.'}</p>
      {source.automatic_repair.decision && <p>{source.automatic_repair.decision.reason}</p>}
      {source.automatic_repair.errors?.map((error, index) => <p key={index}>Falha na investigação: {error.type}{error.message ? ` · ${error.message}` : ''}</p>)}
      {source.automatic_repair.pages.map(page => <a key={page.archive_key} href={api.sourceEvidenceUrl(source.id, page.archive_key)} target="_blank" rel="noreferrer">Ver página usada na investigação ↗</a>)}
    </div>}
    <p>Confirmar a identidade da fonte não corrige falhas de extração. Você não precisa editar configurações técnicas.</p>
  </div>;
}

function safeLink(value: string) {
  try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) ? url.href : undefined; }
  catch { return undefined; }
}

/** Provide a paginated, manually refreshed national source-review workspace for administrators. */
export function SourceRegistryReview() {
  const [page, setPage] = useState<RegistryPage | null>(null);
  const [authority, setAuthority] = useState('pending');
  const [validation, setValidation] = useState('all');
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<RegistrySource | null>(null);
  const [notice, setNotice] = useState('');
  useEffect(() => {
    let active = true;
    setLoading(true); setError(''); setPage(null);
    void api.registryPage(authority, validation, null, search).then(value => { if (active) setPage(value); })
      .catch(failure => { if (active) setError(failure instanceof Error ? failure.message : 'Não foi possível consultar as fontes.'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [authority, validation, search, version]);
  async function more() {
    if (!page?.next_cursor || loading) return;
    setLoading(true); setError('');
    try { const next = await api.registryPage(authority, validation, page.next_cursor, search); setPage({ ...next, items: [...page.items, ...next.items] }); }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Não foi possível carregar mais fontes.'); }
    finally { setLoading(false); }
  }
  return <section className="panel source-review" aria-label="Revisão de fontes descobertas">
    <div className="panel-heading"><div><div className="eyebrow">FONTES DESCOBERTAS · INVENTÁRIO NACIONAL</div><h2>Confirmar publicadores oficiais</h2></div>
      <button className="outline-button" disabled={loading} onClick={() => setVersion(value => value + 1)}>Atualizar lista ↗</button></div>
    <p>Confira se o canal realmente publica para a instituição e a localização indicadas. A leitura dos arquivos é uma verificação técnica separada.</p>
    {page && <p>{page.summary.map(item => `${authorityLabels[item.authority_status] || item.authority_status}: ${item.count}`).join(' · ')}</p>}
    <div className="research-grid source-review-filters">
      <label>Decisão administrativa<select value={authority} onChange={event => setAuthority(event.target.value)}><option value="pending">A confirmar</option><option value="approved">Confirmadas</option><option value="rejected">Rejeitadas</option><option value="all">Todas</option></select></label>
      <label>Leitura dos arquivos<select value={validation} onChange={event => setValidation(event.target.value)}><option value="all">Todos os resultados</option>{Object.entries(technicalLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
    </div>
    <form className="source-review-search" onSubmit={event => { event.preventDefault(); setSearch(query); }}><label>Buscar fonte, município ou estado<input value={query} onChange={event => setQuery(event.target.value)} maxLength={160} /></label><button className="outline-button" disabled={loading}>Buscar</button></form>
    {notice && <p role="status">{notice}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {loading && <p role="status">Consultando fontes…</p>}
    {page?.items.map(source => <article className="source-row" key={source.id}><div><strong>{source.label}</strong><span>{source.location_name} · {governmentBranches.find(branch => branch.value === source.branch)?.label}</span>
      <span>{authorityLabels[source.authority_status]} · {source.collector_ready ? 'Coleta disponível' : 'Coleta ainda não disponível'}</span>
      <a href={safeLink(source.url)} target="_blank" rel="noreferrer">{source.url}</a></div>
      <button className="outline-button" onClick={() => setSelected(source)}>Conferir evidências ↗</button></article>)}
    {!loading && page?.items.length === 0 && <p>Nenhuma fonte corresponde aos filtros.</p>}
    {page?.next_cursor && <button className="outline-button" disabled={loading} onClick={() => void more()}>Carregar mais fontes ↗</button>}
    {selected && <SourceDecision key={`${selected.id}:${selected.revision}`} source={selected} onClose={() => setSelected(null)} onDecided={message => { setNotice(message); setSelected(null); setVersion(value => value + 1); }} />}
  </section>;
}

function SourceDecision({ source, onClose, onDecided }: { source: RegistrySource; onClose: () => void; onDecided: (message: string) => void }) {
  const detail = useRef<HTMLDivElement>(null);
  useEffect(() => { detail.current?.scrollIntoView({ block: 'start' }); }, []);
  const [form, setForm] = useState({ institution: source.label, evidence_url: source.provenance_url, note: '', identity_confirmed: false,
    jurisdiction: source.jurisdiction, branch: source.branch, state: source.geography.state || '', municipality_id: source.geography.municipality_id || '' });
  const [states, setStates] = useState<{ code: string; name: string }[]>([]);
  const [cities, setCities] = useState<{ id: string; name: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  useEffect(() => { void api.states().then(value => setStates(value.items)).catch(() => setMessage('Diretório de estados indisponível. Confira os dados antes de confirmar.')); }, []);
  useEffect(() => {
    let active = true;
    setCities([]);
    if (form.jurisdiction === 'municipal' && form.state) void api.cities(form.state).then(value => { if (active) setCities(value.items); })
      .catch(() => { if (active) setMessage('Diretório de municípios indisponível. Tente novamente antes de confirmar.'); });
    return () => { active = false; };
  }, [form.state, form.jurisdiction]);
  async function decide(action: 'approve' | 'reject') {
    setBusy(true); setMessage('');
    try {
      const body: SourceDecisionBody = { ...form, action, expected_revision: source.revision, state: form.state || null, municipality_id: form.municipality_id || null };
      const result = await api.decideSource(source.id, body);
      onDecided(action === 'reject' ? 'Fonte rejeitada. Ela não será usada na coleta.' : result.definition ? 'Fonte confirmada. Ela será incluída automaticamente nas pesquisas compatíveis.' : 'Identidade da fonte confirmada. A coleta aguarda uma configuração técnica validada.');
    } catch (failure) { setMessage(failure instanceof Error ? failure.message : 'Não foi possível registrar a decisão.'); }
    finally { setBusy(false); }
  }
  async function retest() {
    setBusy(true);
    try { setMessage((await api.revalidateSource(source.id)).message); }
    catch (failure) { setMessage(failure instanceof Error ? failure.message : 'Não foi possível solicitar o teste.'); }
    finally { setBusy(false); }
  }
  return <div ref={detail} className="source-review-detail" aria-label="Evidências e decisão sobre a fonte">
    <div className="panel-heading"><h3>{source.label}</h3><button className="text-button" onClick={onClose}>Fechar revisão</button></div>
    <div className="eyebrow">1. CONFIRMAR QUEM PUBLICA E PARA QUAL LOCAL</div>
    <p>Abra os links e confira se a instituição indica este canal para publicar seus atos. A localização sugerida pelo crawler pode estar errada: corrija-a antes de confirmar.</p>
    <div className="source-proof"><a href={safeLink(source.url)} target="_blank" rel="noreferrer">Abrir canal descoberto ↗</a>
      <a href={safeLink(source.provenance_url)} target="_blank" rel="noreferrer">Abrir página que indicou o canal ↗</a>
      {source.discovery_evidence?.official_link && <a href={api.sourceEvidenceUrl(source.id, source.discovery_evidence.official_link.archive_key)} target="_blank" rel="noreferrer">Ver texto da página arquivada ↗</a>}</div>
    {source.agent_assessment && <div className="source-proof"><strong>Análise automática · {source.agent_assessment.model}</strong>
      <p>{source.agent_assessment.reason}</p><blockquote>{source.agent_assessment.evidence_quote}</blockquote>
      <p>{source.agent_assessment.official && source.agent_assessment.scope_matches && source.agent_assessment.observed_link ? 'Identidade aceita pelo agente; a leitura ainda depende do teste do crawler.' : 'Fonte excluída da seleção automática por falta de comprovação suficiente.'}</p>
      <a href={api.sourceEvidenceUrl(source.id, source.agent_assessment.evidence.archive_key)} target="_blank" rel="noreferrer">Ver evidência usada pelo agente ↗</a></div>}
    {source.authority_review && <p>Última decisão de {source.authority_review.reviewer}: {source.authority_review.note}</p>}
    <form className="form" onSubmit={event => { event.preventDefault(); void decide('approve'); }}>
      <label>Instituição atendida por este canal<input required maxLength={160} value={form.institution} onChange={event => setForm({ ...form, institution: event.target.value })} /></label>
      <div className="research-grid"><label>Esfera<select value={form.jurisdiction} onChange={event => setForm({ ...form, jurisdiction: event.target.value as RegionalScope, state: '', municipality_id: '' })}>{regionalScopes.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
        <label>Poder<select value={form.branch} onChange={event => setForm({ ...form, branch: event.target.value as GovernmentBranch })}>{governmentBranches.filter(item => form.jurisdiction !== 'municipal' || item.value !== 'judiciary').map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
        <label>Estado<select required={form.jurisdiction !== 'federal'} value={form.state} onChange={event => setForm({ ...form, state: event.target.value, municipality_id: '' })}><option value="">{form.jurisdiction === 'federal' ? 'Abrangência federal' : 'Selecione'}</option>{form.state && !states.some(item => item.code === form.state) && <option value={form.state}>{form.state}</option>}{states.map(item => <option key={item.code} value={item.code}>{item.name}</option>)}</select></label>
        {form.jurisdiction === 'municipal' && <label>Município<select required value={form.municipality_id} onChange={event => setForm({ ...form, municipality_id: event.target.value })}><option value="">Selecione</option>{form.municipality_id && !cities.some(item => item.id === form.municipality_id) && <option value={form.municipality_id}>{source.location_name || form.municipality_id}</option>}{cities.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}</div>
      <label>Link que comprova a publicação oficial<input required type="url" value={form.evidence_url} onChange={event => setForm({ ...form, evidence_url: event.target.value })} /></label>
      <label>O que você verificou? Descreva o motivo da confirmação ou rejeição<textarea required maxLength={2000} value={form.note} onChange={event => setForm({ ...form, note: event.target.value })} /></label>
      <label className="check"><input type="checkbox" required checked={form.identity_confirmed} onChange={event => setForm({ ...form, identity_confirmed: event.target.checked })} />Conferi a evidência, a instituição, a esfera, o poder e a localização.</label>
      <p>Confirmar libera a fonte no inventário. A coleta só fica disponível quando o leitor também tiver uma configuração validada. Sua pesquisa pessoal não será alterada.</p>
      <div className="source-actions"><button className="primary-button" disabled={busy}>Confirmar fonte oficial ↗</button><button type="button" className="outline-button" disabled={busy || !form.note.trim()} onClick={() => void decide('reject')}>Rejeitar fonte</button></div>
    </form>
    <div className="eyebrow">2. CONSULTAR A LEITURA DOS ARQUIVOS</div><TechnicalResult source={source} />
    {source.authority_status !== 'rejected' && <button className="outline-button" disabled={busy} onClick={() => void retest()}>Solicitar novo teste de leitura ↗</button>}
    {message && <p role="status">{message}</p>}
  </div>;
}

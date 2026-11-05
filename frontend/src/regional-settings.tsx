import React, { useEffect, useState } from 'react';
import { api, type CityDirectoryEntry, type RegionalPreferences, type RegionalState, type StateDirectoryEntry } from './api';
import { governmentBranches, researchError, regionalScopes, regionalSummary } from './regions';

/** Save the account geography and powers that drive automatic IT source selection. */
export function RegionalSettings({ value, onSaved, onUpdated }: {
  value: RegionalPreferences; onSaved: (preferences: RegionalPreferences) => void; onUpdated?: () => void;
}) {
  const [draft, setDraft] = useState(value);
  const [editing, setEditing] = useState(!value.configured);
  const [states, setStates] = useState<StateDirectoryEntry[]>([]);
  const [directoryError, setDirectoryError] = useState('');
  const [directoryVersion, setDirectoryVersion] = useState(0);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => { setDraft(value); }, [value]);
  useEffect(() => {
    if (!editing) return;
    let active = true;
    setDirectoryError('');
    void api.states().then(result => { if (active) setStates(result.items); })
      .catch(() => { if (active) setDirectoryError('Não foi possível consultar os estados no IBGE.'); });
    return () => { active = false; };
  }, [editing, directoryVersion]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    const normalized = draft;
    const invalid = researchError(normalized);
    setError(invalid); setMessage('');
    if (invalid) return;
    setSaving(true);
    try {
      const saved = await api.saveRegions(normalized);
      onSaved(saved); setEditing(false); setMessage('Pesquisa salva. O agente selecionará as fontes oficiais e o crawler buscará os concursos de TI.');
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Não foi possível salvar as regiões.'); }
    finally { setSaving(false); }
  }

  async function refresh() {
    setRefreshing(true); setMessage(''); setError('');
    try {
      const result = await api.refreshRegions();
      setMessage(result.source_count ? `Busca solicitada para ${result.source_count} fontes. Os dados aparecerão quando o crawler concluir a coleta.` : 'Busca solicitada. O agente está selecionando as fontes oficiais desta região.');
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Não foi possível solicitar a coleta.'); }
    finally { setRefreshing(false); }
  }

  function updateState(state: RegionalState) {
    setDraft(current => ({ ...current, states: current.states.map(entry => entry.code === state.code ? state : entry) }));
  }

  return <section className="regional-settings" aria-label="Configuração da sua pesquisa">
    <div className="regional-heading"><div><div className="eyebrow">CONFIGURAÇÃO DA SUA PESQUISA</div><h3>{regionalSummary(value)}</h3>
      {value.configured && <p>{governmentBranches.filter(branch => value.branches.includes(branch.value)).map(branch => branch.label).join(' · ')}</p>}</div>
      <div className="refresh-actions">{value.configured && <button className="outline-button" disabled={refreshing || saving} onClick={() => void refresh()}>{refreshing ? 'Solicitando…' : 'Buscar atualizações'} ↗</button>}
        <button className="text-button" aria-expanded={editing} onClick={() => { setEditing(!editing); setDraft(value); setError(''); }}>{editing ? 'Fechar configuração' : 'Alterar pesquisa'} ↗</button></div></div>
    {editing && <form onSubmit={save} className="form regional-form">
      <fieldset className="regional-scopes"><legend>Esferas de governo</legend>{regionalScopes.map(scope => <label className="check" key={scope.value}>
        <input type="checkbox" checked={draft.scopes.includes(scope.value)} onChange={event => setDraft(current => ({ ...current, scopes: event.target.checked ? [...current.scopes, scope.value] : current.scopes.filter(value => value !== scope.value) }))} />{scope.label}</label>)}</fieldset>
      <fieldset className="regional-scopes"><legend>Poderes e órgãos</legend>{governmentBranches.map(branch => <label className="check" key={branch.value}>
        <input type="checkbox" checked={draft.branches.includes(branch.value)} onChange={event => setDraft(current => ({ ...current, branches: event.target.checked ? [...current.branches, branch.value] : current.branches.filter(value => value !== branch.value) }))} />{branch.label}</label>)}</fieldset>
      <p>O sistema seleciona as fontes oficiais e usa o vocabulário de cargos de TI automaticamente.</p>
      <p>Órgãos autônomos inclui Ministério Público e Defensorias Públicas; não é um quarto poder. Na esfera municipal, a pesquisa considera apenas Executivo e Legislativo.</p>
      <p>Até 3 estados e 3 cidades por estado. Na esfera federal, os estados delimitam a lotação; autorizações sem lotação confirmada continuam sinalizadas.</p>
      <label>Adicionar estado · {draft.states.length}/3<select value="" disabled={draft.states.length >= 3 || !states.length} onChange={event => {
        const selected = states.find(state => state.code === event.target.value);
        if (selected && draft.states.length < 3 && !draft.states.some(state => state.code === selected.code)) setDraft(current => ({ ...current, states: [...current.states, { code: selected.code, name: selected.name, cities: [] }] }));
      }}><option value="">{states.length ? 'Selecione um estado' : 'Consultando estados…'}</option>{states.filter(state => !draft.states.some(selected => selected.code === state.code)).map(state => <option key={state.code} value={state.code}>{state.name} · {state.code}</option>)}</select></label>
      {directoryError && <p className="error" role="alert">{directoryError} <button type="button" className="text-button" onClick={() => setDirectoryVersion(current => current + 1)}>Tentar novamente</button></p>}
      <div className="regional-states">{draft.states.map(state => <StateCities key={state.code} state={state} showCities={draft.scopes.includes('municipal')} onChange={updateState}
        onRemove={() => setDraft(current => ({ ...current, states: current.states.filter(entry => entry.code !== state.code) }))} />)}</div>
      <div className="form-actions"><button className="primary-button" disabled={saving}>{saving ? 'Salvando…' : 'Salvar pesquisa'} <span>↗</span></button>
        {value.configured && <button type="button" className="text-button" onClick={() => { setDraft(value); setEditing(false); setError(''); }}>Cancelar</button>}</div>
    </form>}
    {message && <p role="status">{message}</p>}{error && <p className="error" role="alert">{error}</p>}
    {value.configured && <ResearchProgress onUpdated={onUpdated} />}
  </section>;
}

function StateCities({ state, showCities, onChange, onRemove }: {
  state: RegionalState; showCities: boolean; onChange: (state: RegionalState) => void; onRemove: () => void;
}) {
  const [cities, setCities] = useState<CityDirectoryEntry[]>([]);
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!showCities) return;
    let active = true;
    setError('');
    void api.cities(state.code).then(result => { if (active) setCities(result.items); })
      .catch(() => { if (active) setError('Não foi possível consultar as cidades no IBGE.'); });
    return () => { active = false; };
  }, [state.code, showCities, version]);
  return <div className="regional-state"><div className="regional-heading"><strong>{state.name} · {state.code}</strong>
    <button type="button" className="text-button" onClick={onRemove}>Remover estado</button></div>
    {showCities && <><label>Adicionar cidade em {state.code} · {state.cities.length}/3<select value="" disabled={state.cities.length >= 3 || !cities.length} onChange={event => {
      const city = cities.find(entry => entry.id === event.target.value);
      if (city && state.cities.length < 3 && !state.cities.some(entry => entry.id === city.id)) onChange({ ...state, cities: [...state.cities, { id: city.id, name: city.name }] });
    }}><option value="">{cities.length ? 'Selecione uma cidade' : 'Consultando cidades…'}</option>{cities.filter(city => !state.cities.some(selected => selected.id === city.id)).map(city => <option key={city.id} value={city.id}>{city.name}</option>)}</select></label>
      <div className="regional-cities">{state.cities.map(city => <span key={city.id}>{city.name}<button type="button" aria-label={`Remover ${city.name}`} onClick={() => onChange({ ...state, cities: state.cities.filter(entry => entry.id !== city.id) })}>×</button></span>)}</div>
      {error && <p className="error" role="alert">{error} <button type="button" className="text-button" onClick={() => setVersion(current => current + 1)}>Tentar novamente</button></p>}</>}
  </div>;
}


function ResearchProgress({ onUpdated }: { onUpdated?: () => void }) {
  const [status, setStatus] = useState<Awaited<ReturnType<typeof api.researchStatus>> | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    let pending = false;
    async function update() {
      if (pending) return;
      pending = true;
      try {
        const result = await api.researchStatus();
        if (active) { setStatus(result); setError(''); onUpdated?.(); }
      } catch { if (active) setError('Não foi possível consultar o andamento da busca.'); }
      finally { pending = false; }
    }
    void update();
    const timer = window.setInterval(() => { void update(); }, 15000);
    return () => { active = false; window.clearInterval(timer); };
  }, [onUpdated]);
  const labels: Record<string, string> = { not_started: 'Aguardando busca', queued: 'Seleção de fontes na fila', running: 'Agente verificando fontes oficiais', succeeded: 'Seleção inicial concluída; coleta e verificação continuam em segundo plano', dead: 'Falha na seleção de fontes; use Buscar atualizações para tentar novamente', cancelled: 'Pesquisa alterada; aguardando a nova seleção' };
  return <><p role="status">{error || (status ? `${labels[status.state] || status.state} · ${status.source_count} fontes selecionadas · ${status.pending_sources} fontes aguardando comprovação automática · ${status.unreadable_sources} fontes ainda sem leitura pelo crawler` : 'Consultando andamento…')}</p>
    <IngestionBlocks blocks={status?.ingestion_blocks || []} /><IngestionIssues issues={status?.ingestion_issues} /></>;
}

/** Explain why selected sources cannot currently enter the new collection workflow. */
export function IngestionBlocks({ blocks }: { blocks: NonNullable<Awaited<ReturnType<typeof api.researchStatus>>['ingestion_blocks']> }) {
  if (!blocks.length) return null;
  const reasons: Record<string, string> = {
    reader: 'O leitor desta fonte ainda não está pronto para enumerar as publicações.',
    authority: 'A relação desta fonte com o órgão oficial ainda não está comprovada.',
    registry: 'A fonte ainda não está vinculada ao cadastro oficial.',
    route: 'A coleta desta fonte está pausada ou aguardando ativação.',
    other: 'A coleta desta fonte depende de uma correção técnica.',
  };
  return <details><summary>Fontes sem coleta ativa · {blocks.length}</summary>
    <p>Essas fontes ainda não contam como pesquisadas. O sistema precisa resolver as pendências técnicas antes de consultá-las.</p>
    {blocks.map(block => <div className="run-row" key={block.source_id}>
      <strong>{block.label}</strong><a href={block.url} target="_blank" rel="noreferrer">Fonte oficial ↗</a>
      <p>{reasons[block.category] || reasons.other}</p>
    </div>)}
  </details>;
}

/** Explain retained inspection and document-refresh gaps without treating them as completed searches. */
export function IngestionIssues({ issues }: { issues?: Awaited<ReturnType<typeof api.researchStatus>>['ingestion_issues'] }) {
  if (!issues) return null;
  const archives = issues.container_refreshes;
  const hierarchy = issues.hierarchy_invalidations;
  const total = issues.inspections.total + issues.file_refreshes.total + (archives ? archives.total : 0) + (hierarchy ? hierarchy.total : 0);
  if (total === 0) return null;
  const reasons: Record<string, string> = {
    inspection_requires_scoped_institution_page: 'A página precisa de um leitor de conteúdo oficial específico.',
    inspection_identity_ambiguous: 'A página não identifica um único concurso e edital com segurança.',
    inspection_content_unreadable: 'O conteúdo da página não pôde ser lido com o método atual.',
    inspection_page_fetch_failed: 'A página não pôde ser obtida dentro do limite de tentativas.',
    inspection_budget_exhausted: 'A inspeção atingiu seu limite de recursos.',
    organizer_contest_relationship_unconfirmed: 'A banca ainda não foi vinculada a este concurso por uma publicação oficial do órgão. O sistema retoma a inspeção automaticamente quando encontra essa comprovação.',
    current_permission_unavailable: 'Não há comprovação atual para consultar este arquivo.',
    proof_scan_incomplete: 'Ainda há vínculos oficiais deste arquivo que não foram verificados.',
    archive_missing_or_corrupt: 'O arquivo original arquivado está ausente ou corrompido. A equipe de engenharia precisa recuperar ou corrigir esse arquivo para retomar sua verificação. Os outros registros continuam sendo processados.',
    lead_requires_scoped_institution_page: 'O leitor ainda não delimitou a página oficial deste concurso. A equipe de engenharia precisa corrigir esse limite antes da leitura dos arquivos.',
    lead_container_content_unavailable: 'O conteúdo da página oficial não está disponível dentro do limite definido para o leitor. Os dados permanecem pendentes de correção técnica.',
    lead_opening_row_requires_revalidation: 'A indicação do edital na página oficial mudou. O vínculo com o arquivo anterior não pode ser reutilizado sem nova comprovação.',
    lead_opening_response_not_pdf: 'O endereço indicado como edital devolveu outro conteúdo, em vez de um PDF. A equipe de engenharia precisa corrigir a leitura desse endereço.',
    lead_preview_content_unreadable: 'Não foi possível ler a prévia do edital dentro do limite de processamento. O arquivo não foi confirmado como pertencente ao concurso.',
    lead_current_institution_identity_missing: 'O órgão responsável ainda não possui uma identidade oficial comprovada no cadastro. O sistema não usa apenas o nome do site para identificar o empregador.',
    unique_opening_pdf_link_unconfirmed: 'A página não indica um único PDF de abertura com segurança. A equipe de engenharia precisa ampliar o leitor; os links foram preservados sem atribuir arquivos ao concurso.',
    gazette_unit_relationship_unconfirmed: 'O link aponta para um Diário Oficial, que pode conter atos de vários órgãos. O leitor precisa localizar o ato deste concurso antes de usar o conteúdo; a edição inteira não foi atribuída ao concurso.',
    explicit_dated_opening_header_missing: 'A prévia de até duas páginas não apresenta um cabeçalho de edital com número e data comprovados. A identidade do concurso permanece pendente.',
    conflicting_or_unbounded_opening_headers: 'A prévia contém cabeçalhos conflitantes ou não delimita um único edital. O sistema preservou o arquivo sem confirmar a identidade do concurso.',
    operative_employing_issuer_unconfirmed: 'A prévia não comprova qual órgão está efetivamente abrindo o concurso. Uma simples menção ao nome do órgão não basta para atribuir o edital.',
    header_issuer_conflicts_with_operative_employer: 'Não foi possível confirmar a correspondência entre o órgão indicado no cabeçalho e o órgão que abre o concurso no texto. O arquivo permanece sem vínculo confirmado.',
    conflicting_explicit_publication_dates: 'A prévia apresenta datas de publicação inválidas ou conflitantes. O sistema não escolheu uma delas sem comprovação.',
    lead_official_row_header_conflict: 'O número, a data ou o órgão do edital indicado na página oficial não corresponde ao cabeçalho do PDF. O arquivo foi preservado sem atribuir o novo conteúdo ao concurso anterior; essa divergência precisa de correção técnica ou nova evidência oficial.',
    lead_publication_date_conflict: 'A data de publicação indicada na página oficial difere da data informada no PDF. As duas evidências foram preservadas e a confirmação permanece pendente.',
    hierarchy_parent_changed: 'A página oficial que indicava estes concursos mudou. A revisão dos concursos vinculados à página está pendente. O catálogo mantém a última versão publicada e sinaliza a atualização pendente.',
    hierarchy_projection_pending: 'A mudança da fonte foi registrada e a atualização da situação dos concursos afetados está pendente. A atualização aparece no catálogo após essa etapa.',
  };
  const entries = [...issues.inspections.items.map(item => ({ ...item, group: 'inspection' })),
    ...issues.file_refreshes.items.map(item => ({ ...item, title: 'Arquivo oficial', group: 'file_refresh' })),
    ...(archives ? archives.items.map(item => ({ ...item, group: 'container_refresh' })) : []),
    ...(hierarchy ? hierarchy.items.map(item => ({ ...item, title: 'Atualização da fonte oficial', group: 'hierarchy' })) : [])];
  return <details><summary>Registros e arquivos com leitura incompleta · {total}</summary>
    <p>Os registros de origem e os motivos dessas pendências foram mantidos. Falhas de leitura precisam de correção técnica; vínculos ainda não comprovados aguardam novas evidências oficiais. Essas pendências não foram consideradas pesquisas concluídas.</p>
    {hierarchy && hierarchy.total > 0 && <p>O total soma etapas de processamento; um concurso pode ter mais de uma pendência. O sistema executa a revalidação e a publicação automaticamente quando a coleta estiver ativa.</p>}
    {entries.map(item => <div className="run-row" key={`${item.group}:${item.source_id}:${item.url}:${item.reason}`}>
      <strong>{item.title}</strong><span>{item.source_label}</span>
      <a href={item.url} target="_blank" rel="noreferrer">Consultar fonte ↗</a>
      {typeof item.checked_at === 'number' && <span>Última verificação: {new Date(item.checked_at * 1000).toLocaleString('pt-BR')}</span>}
      <p>{reasons[item.reason] || 'A verificação precisa de suporte técnico adicional.'}</p>
    </div>)}
    {issues.inspections.total > issues.inspections.items.length || issues.file_refreshes.total > issues.file_refreshes.items.length || archives && archives.total > archives.items.length || hierarchy && hierarchy.total > hierarchy.items.length
      ? <p>Mostrando até 20 exemplos de cada tipo.</p> : null}
  </details>;
}

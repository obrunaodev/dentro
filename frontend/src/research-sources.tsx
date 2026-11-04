import React, { useEffect, useState } from 'react';
import { api, type RegionalPreferences, type SourceDefinition } from './api';
import { governmentBranches, regionalScopes, researchTerms } from './regions';
import { ReferenceSources } from './source-reference';

/** Build a source from explicit user inputs without selecting a publisher or region implicitly. */
export function sourceFromForm(form: FormData, preferences: RegionalPreferences, id: string): SourceDefinition {
  const text = (field: string) => String(form.get(field) || '').trim();
  const jurisdiction = text('jurisdiction');
  const branch = text('branch');
  const adapter = text('adapter');
  const role = text('role');
  if (!preferences.scopes.includes(jurisdiction as SourceDefinition['jurisdiction'])) throw new Error('Escolha uma esfera salva na sua pesquisa.');
  if (!preferences.branches.includes(branch as SourceDefinition['branch'])) throw new Error('Escolha um poder salvo na sua pesquisa.');
  if (!['html', 'json', 'spreadsheet', 'form'].includes(adapter) || !['gazette', 'institution', 'authorization', 'organizer'].includes(role)) throw new Error('Escolha o formato e o tipo da fonte.');
  const state = text('state');
  const municipality = text('municipality_id');
  const selectedState = preferences.states.find(entry => entry.code === state);
  if ((state && !selectedState) || (jurisdiction !== 'federal' && !selectedState)) throw new Error('Escolha um estado salvo na sua pesquisa.');
  if (jurisdiction === 'municipal' && !selectedState?.cities.some(city => city.id === municipality)) throw new Error('Escolha uma cidade salva na sua pesquisa.');
  const url = new URL(text('url'));
  if (url.protocol !== 'https:' || url.username || url.password) throw new Error('Informe o endereço público HTTPS da fonte sem credenciais.');
  if (!text('label')) throw new Error('Informe um nome para a fonte.');
  const config: unknown = JSON.parse(text('config'));
  if (!config || typeof config !== 'object' || Array.isArray(config)) throw new Error('A configuração deve ser um objeto JSON.');
  const pathPrefix = text('path_prefix');
  if (!pathPrefix.startsWith('/')) throw new Error('O limite de caminhos deve começar com /.');
  const allowedHosts = researchTerms(text('allowed_hosts'));
  return { id, label: text('label'), url: url.href, adapter: adapter as SourceDefinition['adapter'],
    jurisdiction: jurisdiction as SourceDefinition['jurisdiction'], branch: branch as SourceDefinition['branch'], role: role as SourceDefinition['role'],
    geography: { jurisdiction: jurisdiction as SourceDefinition['jurisdiction'], state: state || null, municipality_id: jurisdiction === 'municipal' ? municipality : null },
    allowed_hosts: allowedHosts.length ? allowedHosts : [url.hostname], path_prefix: pathPrefix,
    config: config as Record<string, unknown>, enabled: form.get('enabled') === 'on' };
}

/** Manage the authenticated account's publisher definitions independently of collection results. */
export function ResearchSources({ preferences, onSaved }: { preferences: RegionalPreferences; onSaved: () => void }) {
  const [sources, setSources] = useState<SourceDefinition[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [editor, setEditor] = useState<SourceDefinition | 'new' | null>(null);
  useEffect(() => {
    let active = true;
    setLoading(true); setError('');
    void api.researchSources().then(result => { if (active) setSources(result.items); })
      .catch(failure => { if (active) setError(failure instanceof Error ? failure.message : 'Não foi possível consultar suas fontes.'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [version]);

  async function persist(items: SourceDefinition[]) {
    setBusy(true); setError(''); setMessage('');
    try {
      const saved = await api.saveResearchSources(items);
      setSources(saved.items); setEditor(null); setMessage('Fontes salvas na sua conta. Solicite a coleta para consultar novidades.'); onSaved();
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Não foi possível salvar as fontes.'); }
    finally { setBusy(false); }
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError('');
    try {
      const source = sourceFromForm(new FormData(event.currentTarget), preferences, editor && editor !== 'new' ? editor.id : '');
      await persist(editor && editor !== 'new' ? sources.map(item => item.id === editor.id ? source : item) : [...sources, source]);
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Confira os dados da fonte.'); }
  }

  return <section className="research-sources" aria-label="Fontes oficiais da sua pesquisa">
    <ReferenceSources preferences={preferences} busy={busy || loading} onImport={source => {
      if (sources.some(item => item.url === source.url && item.branch === source.branch)) { setMessage('Esta fonte já está na sua pesquisa.'); return; }
      void persist([...sources, source]);
    }} />
    <div className="regional-heading"><div><div className="eyebrow">FONTES OFICIAIS DA SUA PESQUISA</div><h3>{loading ? 'Consultando fontes…' : `${sources.length} fontes na sua conta`}</h3></div>
      <button className="outline-button" disabled={!preferences.configured || busy || loading} onClick={() => { setEditor('new'); setError(''); }}>Adicionar fonte ↗</button></div>
    <p>Adicione canais do inventário pesquisado ou cadastre outra fonte oficial. O crawler usa as definições salvas na sua conta, respeitando suas regiões e poderes.</p>
    {!preferences.configured && <p>Salve regiões, poderes e termos de pesquisa antes de cadastrar fontes.</p>}
    {!loading && !sources.length && <p role="status">Nenhuma fonte cadastrada. Selecionar uma região ou poder não comprova cobertura; informe os canais oficiais que deseja pesquisar.</p>}
    <div className="source-list">{sources.map(source => <div className="source-row" key={source.id}><div><strong>{source.label}</strong>
      <span>{regionalScopes.find(scope => scope.value === source.jurisdiction)?.label} · {governmentBranches.find(branch => branch.value === source.branch)?.label} · {source.enabled ? 'Ativa' : 'Desativada'}</span>
      <a href={source.url} target="_blank" rel="noreferrer">{source.url}</a></div><div className="source-actions">
      <button className="text-button" disabled={busy || !preferences.configured} onClick={() => setEditor(source)}>Editar</button>
      <button className="text-button" disabled={busy || !preferences.configured} onClick={() => void persist(sources.map(item => item.id === source.id ? { ...item, enabled: !item.enabled } : item))}>{source.enabled ? 'Desativar' : 'Ativar'}</button>
      <button className="text-button" disabled={busy} onClick={() => void persist(sources.filter(item => item.id !== source.id))}>Remover</button>
    </div></div>)}</div>
    {editor && <SourceForm key={editor === 'new' ? 'new' : editor.id} value={editor === 'new' ? null : editor} preferences={preferences} busy={busy} onSubmit={save} onCancel={() => setEditor(null)} />}
    {message && <p role="status">{message}</p>}{error && <p className="error" role="alert">{error} {loading ? null : <button className="text-button" onClick={() => setVersion(value => value + 1)}>Reconsultar fontes</button>}</p>}
  </section>;
}

function SourceForm({ value, preferences, busy, onSubmit, onCancel }: {
  value: SourceDefinition | null; preferences: RegionalPreferences; busy: boolean;
  onSubmit: (event: React.FormEvent<HTMLFormElement>) => void; onCancel: () => void;
}) {
  const [jurisdiction, setJurisdiction] = useState(value?.jurisdiction || '');
  const [state, setState] = useState(value?.geography.state || '');
  const [city, setCity] = useState(value?.geography.municipality_id || '');
  const [adapter, setAdapter] = useState(value?.adapter || 'html');
  const selectedState = preferences.states.find(entry => entry.code === state);
  return <form className="form source-form" onSubmit={onSubmit} aria-label={value ? 'Editar fonte' : 'Cadastrar fonte'}>
    <h3>{value ? 'Editar fonte oficial' : 'Cadastrar fonte oficial'}</h3>
    <div className="research-grid"><label>Nome da fonte<input name="label" required defaultValue={value?.label || ''} /></label>
      <label>Endereço público da fonte<input name="url" type="url" required defaultValue={value?.url || ''} /></label>
      <label>Esfera<select name="jurisdiction" required value={jurisdiction} onChange={event => { setJurisdiction(event.target.value); setState(''); setCity(''); }}><option value="">Selecione</option>{regionalScopes.filter(scope => preferences.scopes.includes(scope.value)).map(scope => <option key={scope.value} value={scope.value}>{scope.label}</option>)}</select></label>
      <label>Poder ou grupo de órgãos<select name="branch" required defaultValue={value?.branch || ''}><option value="">Selecione</option>{governmentBranches.filter(branch => preferences.branches.includes(branch.value)).map(branch => <option key={branch.value} value={branch.value}>{branch.label}</option>)}</select></label>
      <label>Estado da fonte<select name="state" required={!!jurisdiction && jurisdiction !== 'federal'} value={state} onChange={event => { setState(event.target.value); setCity(''); }}><option value="">{jurisdiction === 'federal' ? 'Abrangência federal' : 'Selecione'}</option>{preferences.states.map(entry => <option key={entry.code} value={entry.code}>{entry.name}</option>)}</select></label>
      {jurisdiction === 'municipal' && <label>Cidade da fonte<select name="municipality_id" required value={city} onChange={event => setCity(event.target.value)}><option value="">Selecione</option>{selectedState?.cities.map(entry => <option key={entry.id} value={entry.id}>{entry.name}</option>)}</select></label>}
      <label>Tipo de fonte<select name="role" required defaultValue={value?.role || ''}><option value="">Selecione</option><option value="gazette">Diário oficial</option><option value="institution">Órgão ou instituição</option><option value="authorization">Publicações de autorização</option><option value="organizer">Banca organizadora</option></select></label>
      <label>Formato<select name="adapter" value={adapter} onChange={event => setAdapter(event.target.value as SourceDefinition['adapter'])}><option value="html">Página HTML e links</option><option value="json">API JSON</option><option value="spreadsheet">Planilha</option><option value="form">Formulário público</option></select></label></div>
    <details className="source-advanced" open={adapter !== 'html'}><summary>Limites de navegação e configuração do formato</summary>
      <p>Os campos são declarativos; não executam scripts. Cadastre apenas dados públicos, sem senhas ou chaves de API.</p>
      <div className="form"><label>Hosts permitidos · um por linha<textarea name="allowed_hosts" rows={3} defaultValue={value?.allowed_hosts.join('\n') || ''} /><small>Em branco, usa o host do endereço informado. Inclua outros hosts somente para os links oficiais que deseja seguir.</small></label>
        <label>Limite de caminhos<input name="path_prefix" defaultValue={value?.path_prefix || '/'} required /></label>
        <label>Configuração JSON<textarea className="config-json" name="config" rows={10} defaultValue={JSON.stringify(value?.config || {}, null, 2)} required /></label>
        <ProtocolHelp adapter={adapter} /></div>
    </details>
    <label className="check"><input type="checkbox" name="enabled" defaultChecked={value?.enabled ?? true} />Fonte ativa</label>
    <div className="form-actions"><button className="primary-button" disabled={busy}>{busy ? 'Salvando…' : 'Salvar fonte'} ↗</button><button type="button" className="text-button" disabled={busy} onClick={onCancel}>Cancelar</button></div>
  </form>;
}

function ProtocolHelp({ adapter }: { adapter: SourceDefinition['adapter'] }) {
  return <div className="protocol-help"><p>{adapter === 'html' ? 'HTML: {} segue os links observados. Você pode definir include_terms, exclude_terms, link_path_prefix e include_root.' : adapter === 'json'
    ? 'JSON: informe items_path e fields, mapeando title, url, published_at, excerpt e institution para caminhos do objeto publicado. request aceita method, query e body; pagination aceita parameter, start, page_size_parameter, page_size, total_path e next_path.'
    : adapter === 'form' ? 'Formulário: configure form.id, fields, event_parameter, submit_value, date_column, title_column e date_kind. O leitor preserva a sessão anônima e usa apenas controles observados na página.'
    : 'Planilha: informe sheet, header_row e fields, mapeando os campos para os cabeçalhos das colunas. url_template pode construir o endereço a partir dos campos da linha.'}</p>
    <p>Templates podem usar {'{search_terms}'}, {'{from_date}'}, {'{to_date}'} e {'{page}'}. backfill: true solicita a janela histórica, quando a fonte suporta os filtros de data.</p></div>;
}

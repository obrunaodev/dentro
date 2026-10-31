import React, { useEffect, useState } from 'react';
import { api, type CityDirectoryEntry, type RegionalPreferences, type RegionalState, type StateDirectoryEntry } from './api';
import { governmentBranches, researchError, researchTerms, regionalScopes, regionalSummary } from './regions';
import { ResearchSources } from './research-sources';
import { ResearchVocabulary } from './research-reference';

/** Persist the authenticated user's geography, powers, research terms and official sources. */
export function RegionalSettings({ value, onSaved }: {
  value: RegionalPreferences; onSaved: (preferences: RegionalPreferences) => void;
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
    const normalized = { ...draft, search_terms: researchTerms(draft.search_terms.join('\n')), role_terms: researchTerms(draft.role_terms.join('\n')) };
    const invalid = researchError(normalized);
    setError(invalid); setMessage('');
    if (invalid) return;
    setSaving(true);
    try {
      const saved = await api.saveRegions(normalized);
      onSaved(saved); setEditing(false); setMessage('Pesquisa salva na sua conta. A coleta seguirá suas regiões, poderes, termos e fontes cadastradas.');
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Não foi possível salvar as regiões.'); }
    finally { setSaving(false); }
  }

  async function refresh() {
    setRefreshing(true); setMessage(''); setError('');
    try {
      const result = await api.refreshRegions();
      setMessage(result.source_count ? `Busca solicitada para ${result.source_count} fontes. Os dados aparecerão quando o crawler concluir a coleta.` : 'Nenhuma fonte oficial disponível para esta configuração. Consulte a cobertura da coleta.');
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'Não foi possível solicitar a coleta.'); }
    finally { setRefreshing(false); }
  }

  function updateState(state: RegionalState) {
    setDraft(current => ({ ...current, states: current.states.map(entry => entry.code === state.code ? state : entry) }));
  }

  return <section className="regional-settings" aria-label="Configuração da sua pesquisa">
    <div className="regional-heading"><div><div className="eyebrow">CONFIGURAÇÃO DA SUA PESQUISA</div><h3>{regionalSummary(value)}</h3>
      {value.configured && <p>{governmentBranches.filter(branch => value.branches.includes(branch.value)).map(branch => branch.label).join(' · ')}<br />Publicações: {value.search_terms.length} expressões · Cargos e áreas: {value.role_terms.length} termos</p>}</div>
      <div className="refresh-actions">{value.configured && <button className="outline-button" disabled={refreshing || saving} onClick={() => void refresh()}>{refreshing ? 'Solicitando…' : 'Buscar atualizações'} ↗</button>}
        <button className="text-button" aria-expanded={editing} onClick={() => { setEditing(!editing); setDraft(value); setError(''); }}>{editing ? 'Fechar configuração' : 'Alterar pesquisa'} ↗</button></div></div>
    {editing && <form onSubmit={save} className="form regional-form">
      <ResearchVocabulary onApply={reference => setDraft(current => ({ ...current, search_terms: reference.search_terms, role_terms: reference.role_terms }))} />
      <fieldset className="regional-scopes"><legend>Esferas de governo</legend>{regionalScopes.map(scope => <label className="check" key={scope.value}>
        <input type="checkbox" checked={draft.scopes.includes(scope.value)} onChange={event => setDraft(current => ({ ...current, scopes: event.target.checked ? [...current.scopes, scope.value] : current.scopes.filter(value => value !== scope.value) }))} />{scope.label}</label>)}</fieldset>
      <fieldset className="regional-scopes"><legend>Poderes e órgãos</legend>{governmentBranches.map(branch => <label className="check" key={branch.value}>
        <input type="checkbox" checked={draft.branches.includes(branch.value)} onChange={event => setDraft(current => ({ ...current, branches: event.target.checked ? [...current.branches, branch.value] : current.branches.filter(value => value !== branch.value) }))} />{branch.label}</label>)}</fieldset>
      <div className="research-grid"><label>Termos para buscar publicações · um por linha<textarea rows={4} value={draft.search_terms.join('\n')} onChange={event => setDraft(current => ({ ...current, search_terms: event.target.value.split('\n') }))} onBlur={() => setDraft(current => ({ ...current, search_terms: researchTerms(current.search_terms.join('\n')) }))} /></label>
        <label>Cargos ou áreas de interesse · um por linha<textarea rows={4} value={draft.role_terms.join('\n')} onChange={event => setDraft(current => ({ ...current, role_terms: event.target.value.split('\n') }))} onBlur={() => setDraft(current => ({ ...current, role_terms: researchTerms(current.role_terms.join('\n')) }))} /></label></div>
      <p>Use o vocabulário pesquisado de TI ou ajuste as expressões. A busca de publicações é ampla; a identificação de TI exige evidência no cargo ou especialidade, não apenas no conteúdo da prova.</p>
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
    <ResearchSources preferences={value} onSaved={() => onSaved(value)} />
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

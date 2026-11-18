import React, { useEffect, useState } from 'react';
import { PrivateUploadPanel } from './PrivateUploadPanel';
import './account.css';

type Level = 'federal' | 'state' | 'municipal';
type Scope = {level: Level; powers: string[]};
type Preferences = {scopes: Scope[]; states: {uf: string; cities: string[]}[]; careers: string[]};
type Profile = {login: string; display_name: string; profile_text: string; revision: number; preferences: Preferences};
type Geography = {id: string; name: string; abbreviation?: string; kind: string};
type Options = {states: Geography[]; cities: Geography[]; careers: {id: string; label: string}[]};
const levels: {id: Level; label: string}[] = [
  {id: 'federal', label: 'Federal · local de trabalho'},
  {id: 'state', label: 'Estadual / distrital · jurisdição'},
  {id: 'municipal', label: 'Municipal · município selecionado'},
];
const powers = [
  {id: 'executive', label: 'Executivo'}, {id: 'legislative', label: 'Legislativo'},
  {id: 'judiciary', label: 'Judiciário'}, {id: 'independent', label: 'Instituições independentes'},
];

async function accountRequest(path: string, method = 'GET', value?: unknown, csrf = '') {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(path, {method, credentials: 'same-origin', cache: 'no-store',
      signal: controller.signal, headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf},
      body: value === undefined ? undefined : JSON.stringify(value)});
    const data = await response.json();
    return {status: response.status, data};
  } finally {
    clearTimeout(timeout);
  }
}

export function AccountPanel({onSessionChange}: {onSessionChange: (active: boolean) => void}) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [csrf, setCsrf] = useState('');
  const [options, setOptions] = useState<Options | null>(null);
  const [cities, setCities] = useState<Record<string, Geography[]>>({});
  const [busy, setBusy] = useState(true);
  const [notice, setNotice] = useState('Verificando sessão');

  async function loadCities(uf: string) {
    const result = await accountRequest(`/api/account/options?uf=${uf}`);
    if (result.status !== 200) throw new Error('Não foi possível carregar as cidades.');
    setCities(previous => ({...previous, [uf]: result.data.cities}));
  }

  async function loadProfile() {
    const result = await accountRequest('/api/account');
    if (result.status === 401) {
      setProfile(null);
      setCsrf('');
      onSessionChange(false);
      setNotice('Entre para acessar seu perfil privado.');
      return;
    }
    if (result.status !== 200) throw new Error('A área pessoal está indisponível.');
    const choices = await accountRequest('/api/account/options');
    if (choices.status !== 200) throw new Error('As opções de preferências estão indisponíveis.');
    setProfile(result.data);
    setCsrf(result.data.csrf_token);
    setOptions(choices.data);
    onSessionChange(true);
    await Promise.all(result.data.preferences.states.map((state: {uf: string}) => loadCities(state.uf)));
    setNotice('Perfil privado carregado.');
  }

  useEffect(() => {
    void loadProfile().catch(error => setNotice(error.message)).finally(() => setBusy(false));
  }, []);

  async function login(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    try {
      const result = await accountRequest('/api/auth/login', 'POST', {login: form.get('login'), password: form.get('password')});
      if (result.status !== 200) throw new Error(result.status === 429
        ? 'Muitas tentativas simultâneas. Tente novamente.' : 'Não foi possível entrar. Confira o usuário e a senha.');
      await loadProfile();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Não foi possível entrar.');
    } finally {
      setBusy(false);
    }
  }

  function updatePreferences(preferences: Preferences) {
    setProfile(previous => previous ? {...previous, preferences} : null);
    setNotice('Alterações ainda não salvas.');
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!profile) return;
    setBusy(true);
    try {
      const result = await accountRequest('/api/account/preferences', 'PUT', {
        request_id: crypto.randomUUID(), revision: profile.revision, display_name: profile.display_name,
        profile_text: profile.profile_text, preferences: profile.preferences,
      }, csrf);
      if (result.status !== 200) throw new Error(result.status === 409
        ? 'O perfil mudou em outra sessão. Recarregue o perfil para editar a versão atual.'
        : result.status === 401 ? 'A sessão expirou. Entre novamente para salvar.'
          : 'Não foi possível salvar. Confira os limites e os territórios de cada esfera.');
      setProfile(result.data);
      setNotice('Perfil e preferências salvos na sua conta.');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Não foi possível salvar.');
    } finally {
      setBusy(false);
    }
  }

  async function logout(all: boolean) {
    setBusy(true);
    try {
      const result = await accountRequest(all ? '/api/auth/logout-all' : '/api/auth/logout', 'POST', {}, csrf);
      if (result.status !== 200 && result.status !== 401) throw new Error('Não foi possível encerrar a sessão.');
      setProfile(null);
      setCsrf('');
      onSessionChange(false);
      setNotice(all ? 'Todas as suas sessões foram encerradas.' : 'Sessão encerrada.');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Não foi possível sair.');
    } finally {
      setBusy(false);
    }
  }

  if (!profile) return <section className="account-panel" aria-labelledby="account-title">
    <h2 id="account-title">Sua área pessoal</h2>
    <p>O perfil e as preferências ficam disponíveis somente para a sua conta.</p>
    <p role="status" aria-live="polite">{notice}</p>
    <form onSubmit={event => void login(event)} className="login-form">
      <fieldset disabled={busy}><legend>Entrar</legend>
        <label>Usuário<input name="login" autoComplete="username" required maxLength={64} pattern="[a-z][a-z0-9_.\-]{2,63}" /></label>
        <label>Senha<input name="password" type="password" autoComplete="current-password" required maxLength={128} /></label>
        <button type="submit">{busy ? 'Aguarde…' : 'Entrar'}</button>
      </fieldset>
    </form>
  </section>;

  const preferences = profile.preferences;
  return <section className="account-panel" aria-labelledby="account-title">
    <div className="account-heading"><h2 id="account-title">Preferências de {profile.display_name}</h2><span>Conta: {profile.login}</span></div>
    <p>Suas escolhas serão usadas na personalização do catálogo; esta demonstração ainda não calcula correspondências.</p>
    <p role="status" aria-live="polite">{notice}</p>
    <form onSubmit={event => void save(event)}>
      <fieldset disabled={busy}><legend>Perfil privado</legend>
        <label>Nome de exibição<input value={profile.display_name} required maxLength={100}
          onChange={event => setProfile({...profile, display_name: event.target.value})} /></label>
        <label>Sobre você<textarea value={profile.profile_text} maxLength={8000} rows={4}
          onChange={event => setProfile({...profile, profile_text: event.target.value})} /></label>
      </fieldset>
      <fieldset disabled={busy}><legend>Esferas e poderes</legend>
        <p>Federal usa o local de trabalho; estadual usa a jurisdição; municipal usa os municípios escolhidos.</p>
        {levels.map(level => <div className="scope-row" key={level.id}>
          <strong>{level.label}</strong>
          <div className="choices">{powers.filter(power => level.id !== 'municipal' || ['executive', 'legislative'].includes(power.id)).map(power => {
            const scope = preferences.scopes.find(item => item.level === level.id);
            return <label key={power.id}><input type="checkbox" checked={scope?.powers.includes(power.id) === true}
              onChange={event => {
                const selected = event.target.checked ? [...(scope?.powers || []), power.id] : scope!.powers.filter(id => id !== power.id);
                const scopes = preferences.scopes.filter(item => item.level !== level.id);
                updatePreferences({...preferences, scopes: selected.length ? [...scopes, {level: level.id, powers: selected}] : scopes});
              }} />{power.label}</label>;
          })}</div>
        </div>)}
        <p className="hint">Não existe Judiciário municipal. MP e tribunais de contas entram como instituições independentes na esfera correspondente.</p>
      </fieldset>
      <fieldset disabled={busy}><legend>Territórios · até três UFs</legend>
        <label>Adicionar estado ou Distrito Federal<select value="" disabled={preferences.states.length >= 3 || !options} onChange={event => {
          const uf = event.target.value;
          updatePreferences({...preferences, states: [...preferences.states, {uf, cities: []}]});
          void loadCities(uf).catch(error => setNotice(error.message));
        }}><option value="" disabled>Selecione uma UF</option>
          {options?.states.filter(state => !preferences.states.some(item => item.uf === state.id)).map(state =>
            <option key={state.id} value={state.id}>{state.name} ({state.abbreviation})</option>)}
        </select></label>
        {preferences.states.map(state => <div className="territory" key={state.uf}>
          <label>{options?.states.find(option => option.id === state.uf)?.name} · até três cidades
            <select multiple size={5} value={state.cities} aria-describedby={`territory-${state.uf}`} onChange={event => {
              const selected = Array.from(event.target.selectedOptions, option => option.value);
              if (selected.length > 3) { setNotice('Selecione no máximo três cidades por UF.'); return; }
              updatePreferences({...preferences, states: preferences.states.map(item => item.uf === state.uf ? {...item, cities: selected} : item)});
            }}>{cities[state.uf]?.map(city => <option key={city.id} value={city.id}>
                {city.name}{city.kind !== 'municipality' ? ' · localidade sem governo municipal' : ''}
              </option>)}</select>
          </label>
          <p id={`territory-${state.uf}`} className="hint">Sem cidade selecionada: toda a UF nas esferas federal e estadual. Municipal exige município definido. DF e Fernando de Noronha não têm governo municipal.</p>
          <button type="button" className="secondary" onClick={() => updatePreferences({...preferences,
            states: preferences.states.filter(item => item.uf !== state.uf)})}>Remover UF</button>
        </div>)}
      </fieldset>
      <fieldset disabled={busy}><legend>Carreiras de interesse</legend>
        <p>Escolha quantas áreas quiser; um mesmo cargo pode pertencer a mais de uma.</p>
        <div className="choices">{options?.careers.map(career => <label key={career.id}>
          <input type="checkbox" checked={preferences.careers.includes(career.id)} onChange={event => updatePreferences({...preferences,
            careers: event.target.checked ? [...preferences.careers, career.id] : preferences.careers.filter(id => id !== career.id)})} />{career.label}
        </label>)}</div>
      </fieldset>
      <div className="account-actions"><button disabled={busy} type="submit">{busy ? 'Aguarde…' : 'Salvar perfil e preferências'}</button>
        <button disabled={busy} type="button" className="secondary" onClick={() => {
          setBusy(true);
          void loadProfile().catch(error => setNotice(error.message)).finally(() => setBusy(false));
        }}>Recarregar perfil</button></div>
    </form>
    <div className="account-actions"><button disabled={busy} type="button" className="secondary" onClick={() => void logout(false)}>Sair desta sessão</button>
      <button disabled={busy} type="button" className="secondary" onClick={() => void logout(true)}>Encerrar todas as minhas sessões</button></div>
    <PrivateUploadPanel key={csrf} csrf={csrf} />
  </section>;
}

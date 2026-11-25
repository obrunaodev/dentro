import React, {useEffect, useId, useLayoutEffect, useRef, useState} from 'react';

export const emptyFilters = {q: '', etapa: '', ti: '', ordem: '', lotacao: ''};
export type Filters = typeof emptyFilters;

/** Restore shareable catalog preferences from the address bar. */
export function readFilters(): Filters {
  const query = new URLSearchParams(location.search);
  const cities = query.get('lotacao') ?? '';
  return {q: (query.get('q') ?? '').slice(0, 120), etapa: query.get('etapa') ?? '',
    ti: query.get('ti') ?? '', ordem: query.get('ordem') ?? '',
    lotacao: /^\d{7}(,\d{7}){0,2}$/.test(cities) ? [...new Set(cities.split(','))].join(',') : ''};
}

type Place = {id: string; name: string};
const cityLimit = 3;
const resultLimit = 8;
const fold = (s: string) => s.normalize('NFD').replace(/\p{Mark}/gu, '').toLocaleLowerCase('pt-BR');

async function fetchPlaces(key: string, signal: AbortSignal): Promise<Place[]> {
  const path = '/api/catalog/lotacoes' + (key === 'states' ? '' : '?uf=' + encodeURIComponent(key));
  const response = await fetch(path, {signal});
  if (!response.ok) throw new Error('Cadastro de localidades indisponível');
  const {items} = await response.json();
  if (!Array.isArray(items) || !items.every(item => item && typeof item.name === 'string'
    && typeof item.id === 'string' && (key === 'states' ? /^\d{2}$/.test(item.id)
      : /^\d{7}$/.test(item.id) && item.id.startsWith(key)))) throw new Error('Cadastro de localidades inválido');
  return items;
}

function usePlaces(needed: string) {
  const cache = useRef(new Map<string, Place[]>());
  const [lists, setLists] = useState<Record<string, Place[]>>({});
  const [error, setError] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]);
    const keys = needed.split(',');
    // Bound memory to the UF being searched and the UFs needed to label saved selections.
    for (const key of cache.current.keys()) if (!keys.includes(key)) cache.current.delete(key);
    setLists(Object.fromEntries(cache.current));
    setError(false);
    for (const key of keys.filter(key => !cache.current.has(key))) {
      void fetchPlaces(key, signal).then(items => {
        if (controller.signal.aborted) return;
        cache.current.set(key, items);
        setLists(Object.fromEntries(cache.current));
      }).catch(() => { if (!controller.signal.aborted) setError(true); });
    }
    return () => controller.abort();
  }, [needed, attempt]);
  return {lists, error, retry: () => retry(n => n + 1)};
}

function SelectedCities({ids, lists, remove}: {ids: string[]; lists: Record<string, Place[]>; remove: (id: string) => void}) {
  if (!ids.length) return null;
  return <ul className="city-chips" aria-label="Cidades selecionadas">{ids.map(id => {
    const uf = id.slice(0, 2);
    const name = lists[uf]?.find(p => p.id === id)?.name ?? `Município IBGE ${id}`;
    const state = lists.states?.find(p => p.id === uf)?.name;
    const label = state ? `${name} · ${state}` : name;
    return <li key={id}><button type="button" aria-label={`Remover ${label}`} onClick={() => remove(id)}>
      {label} <span aria-hidden="true">×</span></button></li>;
  })}</ul>;
}

function cityFeedback(atLimit: boolean, query: string, loading: boolean, count: number) {
  if (atLimit) return '3 de 3 cidades. Remova uma para escolher outra.';
  if (query.length < 2) return '';
  if (loading) return 'Consultando municípios…';
  if (!count) return 'Nenhuma cidade disponível com esse nome.';
  if (count > resultLimit) return `Exibindo ${resultLimit} de ${count}. Refine a busca.`;
  return `${count} ${count === 1 ? 'cidade disponível' : 'cidades disponíveis'}.`;
}

function LotationFilter({city, onChange}: {city: string; onChange: (city: string) => void}) {
  const selected = city ? city.split(',') : [];
  const [uf, setUf] = useState(city.slice(0, 2));
  const [term, setTerm] = useState('');
  const helpId = useId();
  const stateInput = useRef<HTMLSelectElement>(null);
  const cityInput = useRef<HTMLInputElement>(null);
  const keys = [...new Set(['states', uf, ...selected.map(id => id.slice(0, 2))].filter(Boolean))].sort();
  const {lists, error, retry} = usePlaces(keys.join(','));
  const query = fold(term.trim());
  const atLimit = selected.length >= cityLimit;
  const matches = uf && query.length >= 2 && !atLimit
    ? (lists[uf] ?? []).filter(p => !selected.includes(p.id) && fold(p.name).includes(query)) : [];
  const updateUf = (next: string) => { setUf(next); setTerm(''); };
  function choose(next: string[]) {
    onChange(next.join(','));
    setTerm('');
    // Adding or removing a city unmounts the focused button.
    requestAnimationFrame(() => (cityInput.current ?? stateInput.current)?.focus());
  }

  return <fieldset className="city-picker">
    <legend>Cidades de lotação</legend>
    <p id={helpId} className="filter-hint">Escolha até três cidades onde gostaria de trabalhar.</p>
    <SelectedCities ids={selected} lists={lists} remove={id => choose(selected.filter(existing => existing !== id))} />
    <label>Procurar cidades em<select value={uf} ref={stateInput} onChange={event => updateUf(event.target.value)}>
      <option value="">Escolha um estado</option>
      {lists.states?.map(state => <option key={state.id} value={state.id}>{state.name}</option>)}
    </select></label>
    {uf && !atLimit && <label>Nome da cidade<input type="search" value={term} maxLength={90} ref={cityInput}
      autoComplete="off" aria-describedby={helpId} placeholder="Digite pelo menos 2 letras"
      onChange={event => setTerm(event.target.value)}/></label>}
    {matches.length > 0 && <ul className="city-options" aria-label="Cidades encontradas">
      {matches.slice(0, resultLimit).map(item => <li key={item.id}><button type="button"
        onClick={() => choose([...selected, item.id])}>
        {item.name} <span aria-hidden="true">+</span></button></li>)}
    </ul>}
    <p className="filter-feedback" role="status">{cityFeedback(atLimit, uf && !error ? query : '', !lists[uf], matches.length)}</p>
    {error && <div className="filter-tools"><p role="status">Não foi possível carregar as localidades.</p>
      <button className="text-button" type="button" onClick={retry}>Tentar novamente</button></div>}
  </fieldset>;
}

/** Display a single shared set of filters in a responsive disclosure. */
export function CatalogFilters({value, stages, itLabels, onChange}: {
  value: Filters; stages: Record<string, string>; itLabels: Record<string, string>; onChange: (value: Filters) => void;
}) {
  const panel = useRef<HTMLDetailsElement>(null);
  const [pickerVersion, setPickerVersion] = useState(0);
  const active = Object.values(value).filter(Boolean).length;
  useLayoutEffect(() => {
    const details = panel.current!;
    const media = window.matchMedia('(min-width: 721px)');
    // Native disclosure owns user toggles between breakpoint changes.
    const resize = () => { details.open = media.matches; };
    resize();
    media.addEventListener('change', resize);
    return () => media.removeEventListener('change', resize);
  }, []);
  return <details className="catalog-filter-panel" ref={panel}>
    <summary className="filter-summary"><span>Filtros</span>
      {active > 0 && <span className="filter-count">{active} {active === 1 ? 'ativo' : 'ativos'}</span>}</summary>
    <div className="catalog-filters">
      <label>Buscar no catálogo<input type="search" placeholder="Órgão ou número do edital" maxLength={120}
        value={value.q} onChange={event => onChange({...value, q: event.target.value})}/></label>
      <label>Etapa do concurso<select value={value.etapa} onChange={event => onChange({...value, etapa: event.target.value})}>
        <option value="">Todas as etapas</option>
        {Object.entries(stages).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <LotationFilter key={pickerVersion} city={value.lotacao} onChange={lotacao => onChange({...value, lotacao})} />
      <label>Situação das vagas de TI<select value={value.ti} onChange={event => onChange({...value, ti: event.target.value})}>
        <option value="">Todas as classificações</option>
        {Object.entries(itLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label>Ordenar por<select value={value.ordem} onChange={event => onChange({...value, ordem: event.target.value})}>
        <option value="">Ordem do catálogo</option><option value="recentes">Publicações mais recentes</option>
        <option value="orgao">Órgão de A a Z</option>
      </select></label>
      <div className="filter-tools"><button type="button" className="text-button" onClick={() => {
        onChange(emptyFilters); setPickerVersion(n => n + 1);
      }}>Limpar filtros</button></div>
    </div>
  </details>;
}

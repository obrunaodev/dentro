import React, {useEffect, useState} from 'react';

export const emptyFilters = {q: '', etapa: '', ti: '', ordem: '', lotacao: ''};
export type Filters = typeof emptyFilters;

export function readFilters(): Filters {
  const query = new URLSearchParams(location.search);
  return {q: (query.get('q') ?? '').slice(0, 120), etapa: query.get('etapa') ?? '',
    ti: query.get('ti') ?? '', ordem: query.get('ordem') ?? '',
    lotacao: query.get('lotacao')?.match(/^\d{7}(,\d{7}){0,2}$/)?.[0] ?? ''};
}

type LocationOption = {id: string; name: string};

function LotationFilter({city, onChange}: {city: string; onChange: (city: string) => void}) {
  const [uf, setUf] = useState(city.slice(0, 2));
  const [states, setStates] = useState<LocationOption[]>([]);
  const [cities, setCities] = useState<LocationOption[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    async function load(query: string, update: (items: LocationOption[]) => void) {
      try {
        const response = await fetch('/api/catalog/lotacoes' + query, {signal: controller.signal});
        if (!response.ok) throw new Error();
        const data: {items: LocationOption[]} = await response.json();
        if (!controller.signal.aborted) update(data.items);
      } catch {
        if (!controller.signal.aborted) setError('Não foi possível carregar as localidades.');
      }
    }
    setError('');
    void load('', setStates);
    setCities([]);
    if (uf) void load('?uf=' + encodeURIComponent(uf), setCities);
    return () => controller.abort();
  }, [uf]);
  return <>
    <label>UF da lotação<select value={uf} onChange={event => {
      setUf(event.target.value);
      onChange('');
    }}><option value="">Selecione uma UF</option>
      {states.map(state => <option key={state.id} value={state.id}>{state.name}</option>)}
    </select></label>
    <label>Cidades de lotação · até três<select multiple size={4} value={city ? city.split(',') : []}
      disabled={!uf || !cities.length} onChange={event => {
        const chosen = Array.from(event.target.selectedOptions, option => option.value);
        if (chosen.length <= 3) onChange(chosen.join(','));
      }}>
      {cities.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label>
    {error && <p role="status">{error}</p>}
  </>;
}

export function CatalogFilters({value, stages, itLabels, onChange}: {
  value: Filters; stages: Record<string, string>; itLabels: Record<string, string>; onChange: (value: Filters) => void;
}) {
  return <div className="catalog-filters">
    <div className="filter-heading">
      <h2>Filtros</h2>
      {Object.values(value).some(Boolean) &&
        <button type="button" className="text-button" onClick={() => onChange(emptyFilters)}>Limpar</button>}
    </div>
    <label>Busca<input type="search" placeholder="Órgão ou número do edital" maxLength={120}
      value={value.q} onChange={event => onChange({...value, q: event.target.value})}/></label>
    <LotationFilter city={value.lotacao} onChange={lotacao => onChange({...value, lotacao})} />
    <label>Etapa<select value={value.etapa} onChange={event => onChange({...value, etapa: event.target.value})}>
      <option value="">Todas as etapas</option>
      {Object.entries(stages).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>Classificação de TI<select value={value.ti} onChange={event => onChange({...value, ti: event.target.value})}>
      <option value="">Todas as classificações</option>
      {Object.entries(itLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>Ordem<select value={value.ordem} onChange={event => onChange({...value, ordem: event.target.value})}>
      <option value="">Ordem do catálogo</option><option value="recentes">Publicações mais recentes</option>
      <option value="orgao">Órgão de A a Z</option>
    </select></label>
  </div>;
}

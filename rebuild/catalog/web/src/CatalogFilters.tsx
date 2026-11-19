import React from 'react';

export const emptyFilters = {q: '', etapa: '', ti: '', ordem: ''};
export type Filters = typeof emptyFilters;

export function readFilters(): Filters {
  const query = new URLSearchParams(location.search);
  return {q: (query.get('q') ?? '').slice(0, 120), etapa: query.get('etapa') ?? '',
    ti: query.get('ti') ?? '', ordem: query.get('ordem') ?? ''};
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

import type { GovernmentBranch, RegionalPreferences, RegionalScope } from './api';

export const regionalScopes: { value: RegionalScope; label: string }[] = [
  { value: 'federal', label: 'Federal' },
  { value: 'state', label: 'Estadual' },
  { value: 'municipal', label: 'Municipal' },
];

export const governmentBranches: { value: GovernmentBranch; label: string }[] = [
  { value: 'executive', label: 'Executivo' },
  { value: 'legislative', label: 'Legislativo' },
  { value: 'judiciary', label: 'Judiciário' },
  { value: 'independent', label: 'Órgãos autônomos' },
];

/** Parse one user-supplied research expression per line. */
export function researchTerms(value: string): string[] {
  return [...new Set(value.split('\n').map(term => term.trim()).filter(Boolean))];
}

/** Require explicit powers and research terms in addition to bounded geography. */
export function researchError(preferences: RegionalPreferences): string {
  const geography = regionalError(preferences);
  if (geography) return geography;
  if (!preferences.branches.length) return 'Selecione ao menos um poder ou grupo de órgãos.';
  if (!preferences.search_terms.length) return 'Informe ao menos um termo para a pesquisa de publicações.';
  if (!preferences.role_terms.length) return 'Informe ao menos um termo de cargo ou área de interesse.';
  return '';
}

/** Validate the geographic bounds before submitting a user configuration. */
export function regionalError(preferences: Pick<RegionalPreferences, 'scopes' | 'states'>): string {
  const { scopes, states } = preferences;
  if (!scopes.length) return 'Selecione ao menos uma esfera.';
  if (!states.length) return 'Selecione ao menos um estado.';
  if (states.length > 3) return 'Selecione no máximo 3 estados.';
  if (new Set(states.map(state => state.code)).size !== states.length) return 'Cada estado pode ser selecionado uma vez.';
  if (states.some(state => state.cities.length > 3)) return 'Selecione no máximo 3 cidades por estado.';
  if (states.some(state => new Set(state.cities.map(city => city.id)).size !== state.cities.length)) return 'Cada cidade pode ser selecionada uma vez.';
  if (scopes.includes('municipal') && !states.some(state => state.cities.length)) return 'Selecione ao menos uma cidade para a esfera municipal.';
  return '';
}

/** Describe the saved collection geography without fixed institution names. */
export function regionalSummary(preferences: RegionalPreferences | null): string {
  if (!preferences?.configured) return 'Configure suas regiões';
  const scopes = regionalScopes.filter(scope => preferences.scopes.includes(scope.value)).map(scope => scope.label);
  const states = preferences.states.map(state => state.code);
  return `${scopes.join(' · ')} / ${states.join(' · ')}`;
}

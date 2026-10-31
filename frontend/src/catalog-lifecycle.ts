import type { CatalogItem } from './api';

export type LifecycleStage = 'authorized' | 'published' | 'registration_open' | 'registration_closed' | 'finalized';
export type LifecycleFilter = LifecycleStage | 'all';

export const lifecycleStages: { stage: LifecycleStage; label: string; description: string; icon: string }[] = [
  { stage: 'authorized', label: 'Autorizado', description: 'Ato de autorização publicado', icon: '01' },
  { stage: 'published', label: 'Edital publicado', description: 'Regras e cargos divulgados', icon: '02' },
  { stage: 'registration_open', label: 'Inscrições abertas', description: 'Período para se inscrever', icon: '03' },
  { stage: 'registration_closed', label: 'Inscrições encerradas', description: 'Prazo de inscrição encerrado', icon: '04' },
  { stage: 'finalized', label: 'Concurso finalizado', description: 'Homologação do concurso publicada', icon: '05' },
];

/** Resolve the reported stage without inferring exam or contest completion. */
export function lifecycleStage(item: CatalogItem): LifecycleStage {
  if (item.lifecycle) return item.lifecycle.stage === 'exam_completed' ? 'registration_closed' : item.lifecycle.stage;
  if (item.status === 'authorized') return 'authorized';
  if (item.status === 'open') return 'registration_open';
  if (item.status === 'closed') return 'registration_closed';
  return 'published';
}

/** Restrict personal analysis to contests whose registration has not ended. */
export function allowsProfileAnalysis(item: CatalogItem): boolean {
  if (item.profile_analysis_allowed === false) return false;
  const stage = lifecycleStage(item);
  return stage !== 'registration_closed' && stage !== 'finalized';
}

/** Count each contest once in its current reported stage. */
export function lifecycleCounts(items: CatalogItem[]): Record<LifecycleStage, number> {
  const counts = Object.fromEntries(lifecycleStages.map(({ stage }) => [stage, 0])) as Record<LifecycleStage, number>;
  for (const item of items) counts[lifecycleStage(item)] += 1;
  return counts;
}

/** Match accent-insensitive search, official aliases and explicit catalog filters. */
export function filterCatalog(items: CatalogItem[], query: string, role: string, stage: LifecycleFilter): CatalogItem[] {
  const terms = normalizeSearch(query).split(/\s+/).filter(Boolean);
  return items.filter(item => {
    if (stage !== 'all' && lifecycleStage(item) !== stage) return false;
    if (role !== 'all' && item.role_status.toLowerCase() !== role) return false;
    const searchable = [item.title, item.institution, item.workplace, item.jurisdiction, item.details?.banca?.name, ...item.search_aliases || []];
    const text = normalizeSearch(searchable.filter(Boolean).join(' '));
    return terms.every(term => text.includes(term));
  });
}

function normalizeSearch(value: string): string {
  return value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('pt-BR').trim();
}

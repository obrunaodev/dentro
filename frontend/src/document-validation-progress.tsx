import type { ValidationProgress } from './api';

const reasons: Record<ValidationProgress['state'], string> = {
  extraction_pending: 'Há páginas aguardando leitura.',
  validation_pending: 'Texto lido; a conferência ainda não terminou.',
  validation_unresolved: 'A conferência não conseguiu confirmar a fidelidade do texto.',
  validation_rejected: 'Há páginas cujo texto não passou na conferência. Esses trechos não são usados como evidência.',
  boundary_unresolved: 'A origem, o vínculo ou os limites desta publicação precisam ser confirmados. O texto está indisponível.',
  projection_pending: 'Texto conferido; os dados do concurso ainda estão sendo atualizados.',
  complete: 'Todas as páginas deste vínculo foram conferidas.',
};

/** Explain verified page progress without equating extraction with approval. */
export function DocumentValidationProgress({ progress }: { progress: ValidationProgress }) {
  return <div aria-label="Conferência do documento">
    <span>{progress.accepted_pages}/{progress.total_pages} páginas validadas · {progress.rejected_pages} rejeitadas · {progress.unresolved_pages} inconclusivas · {progress.pending_pages} pendentes</span>
    <p>{reasons[progress.state]}</p>
    {progress.rejected_page_numbers.length > 0 && <p>Páginas rejeitadas: {progress.rejected_page_numbers.join(', ')}.</p>}
    {progress.unresolved_page_numbers.length > 0 && <p>Páginas inconclusivas: {progress.unresolved_page_numbers.join(', ')}.</p>}
    {progress.state !== 'complete' && <p>{progress.queue_state === 'running' ? 'Leitura ou conferência em execução.' : progress.queue_state === 'queued' ? 'Leitura ou conferência na fila.' : 'Sem nova tentativa de leitura ou conferência agendada. A pendência é tratada pelo processamento do sistema.'}</p>}
    {progress.scheduled_retry_at !== null && <span>Nova tentativa agendada: {new Date(progress.scheduled_retry_at * 1000).toLocaleString('pt-BR')}</span>}
    {progress.checked_at !== null ? <span>Última conferência: {new Date(progress.checked_at * 1000).toLocaleString('pt-BR')}</span> : <span>Horário da conferência não registrado.</span>}
  </div>;
}

import React from 'react';
import type { IngestionCoverage as Coverage } from './api';

const states: Record<string, string> = {
  idle: 'Rodada concluída', bounded_complete: 'Etapa concluída no período consultado', suppressed: 'Processamento dispensado pelas regras de seleção', ready: 'Pronto para consultar', running: 'Em processamento', succeeded: 'Etapa concluída', queued: 'Na fila',
  failed: 'Falha', dead: 'Limite de tentativas atingido', pending: 'Pendente', complete: 'Etapa concluída',
  partial: 'Etapa parcialmente concluída', enumeration_ready: 'Leitor habilitado', unconfigured: 'Leitor não configurado',
  v2: 'Ativa', shadow: 'Em validação', paused: 'Pausada', active: 'Ativos segundo as evidências',
  preliminary: 'Em verificação', excluded: 'Excluídos pelas regras de seleção', unclassified: 'Ainda sem decisão',
  navigation_only: 'Somente navegação; enumeração ainda não comprovada',
  broken: 'Leitor com falha; exige investigação técnica',
  unsupported: 'Formato da fonte sem suporte; exige adaptação técnica',
  blocked: 'Etapa bloqueada; conclusão não comprovada', unstarted: 'Etapa ainda não iniciada',
};
function stateLabel(value: string): string { return states[value] || `Estado registrado: ${value}`; }
function stageLabel(value: string): string {
  return ({ listing_enumeration: 'Enumeração das publicações', edition_indexing: 'Indexação das edições', candidate_processing: 'Processamento dos candidatos' } as Record<string, string>)[value] || `Etapa registrada: ${value}`;
}
function laneLabel(value: string): string {
  return ({ current: 'Consulta recente', historical: 'Consulta histórica' } as Record<string, string>)[value] || `Consulta registrada: ${value}`;
}
function counts(values: Record<string, number>): string {
  return Object.entries(values).map(([state, count]) => `${stateLabel(state)}: ${count}`).join(' · ') || 'Nenhum registro';
}
function timestamp(value: number | string | null): string {
  return value === null ? 'Nenhuma consulta registrada' : new Date(typeof value === 'number' ? value * 1000 : value).toLocaleString('pt-BR');
}

/** Show selected-source evidence without implying exhaustive discovery or complete PDF extraction. */
export function IngestionCoverage({ coverage }: { coverage: Coverage }) {
  return <section aria-label="Ingestão atual da sua pesquisa">
    <div className="eyebrow">INGESTÃO ATUAL · SUA PESQUISA</div>
    <div className="coverage-counts">
      <div><strong>{coverage.selected_sources}</strong><span>FONTES NO FLUXO ATUAL</span></div>
      <div><strong>{coverage.discovery_records.total}</strong><span>REGISTROS ENCONTRADOS NAS FONTES</span></div>
      <div><strong>{coverage.workspaces.total}</strong><span>CONCURSOS EM ORGANIZAÇÃO</span></div>
      <div><strong>{coverage.resources.downloaded_files}</strong><span>ARQUIVOS BAIXADOS</span></div>
    </div>
    <p>{coverage.configured_sources} fontes selecionadas na sua pesquisa; {coverage.selected_sources} estão no fluxo atual. Um registro encontrado não equivale a um concurso confirmado.</p>
    {coverage.workspaces.by_decision && <p>Situação dos concursos organizados: {counts(coverage.workspaces.by_decision)}. As oportunidades exibidas também dependem dos filtros da sua conta.</p>}
    <p>Arquivos distintos identificados: {coverage.resources.distinct_files} · vínculos com concursos: {coverage.resources.associations} · vínculos aguardando processamento: {coverage.resources.processing_pending} · arquivos aguardando atualização: {coverage.resources.refresh_pending}.</p>
    <p>Diários com indexação registrada: {coverage.gazette_indexing.total}. {counts(coverage.gazette_indexing.by_state)}. A indexação dos diários é separada da leitura dos arquivos de cada concurso.</p>
    <p>Organização dos dados para o catálogo: {coverage.catalog_publication.pending_workspaces} concursos com atualização pendente. Última publicação do catálogo compartilhado: {coverage.catalog_publication.last_published_at === null ? 'ainda não registrada' : new Date(coverage.catalog_publication.last_published_at * 1000).toLocaleString('pt-BR')}.</p>
    <p>Os números de processamento não comprovam leitura integral dos PDFs, descoberta de todos os concursos ou cobertura nacional. A conclusão da enumeração depende das consultas registradas por fonte e período.</p>
    <details><summary>Consultas e períodos por fonte · {coverage.sources.length}</summary>
      {coverage.sources.map(source => <div className="run-row" key={source.source_id}>
        <strong>{source.label}</strong>
        <span>{stateLabel(source.route_mode)} · {stateLabel(source.reader.state)}{!source.reader.current && ' · configuração do leitor desatualizada ou ausente'}</span>
        <p>Última consulta bem-sucedida: {timestamp(source.last_successful_listing_check)}.</p>
        {!source.listing.length && <p>Nenhum período de consulta solicitado.</p>}
        {source.listing.map(item => <p key={item.lane}>{laneLabel(item.lane)} · {item.window ? `${item.window.from_date} a ${item.window.to_date}` : 'Período não informado'} · {stateLabel(item.state)} · consulta: {timestamp(item.checked_at)}{item.reason ? ` · motivo registrado: ${item.reason}` : ''}.</p>)}
        {!source.coverage.length ? <p>Conclusão da enumeração ainda não comprovada para o leitor e os períodos atuais.</p> : source.coverage.map((item, index) => <p key={`${item.stage}:${item.window_key}:${index}`}>{stageLabel(item.stage)}: {stateLabel(item.state)} · registrada em {timestamp(item.updated_at)}. Esse resultado não comprova extração integral dos documentos.</p>)}
        <p>Indexação dos diários desta fonte: {counts(source.gazette_indexing.by_state)}. {source.gazette_indexing.awaiting_index != null && `Edições encontradas aguardando download ou início da indexação: ${source.gazette_indexing.awaiting_index}.`}</p>
        {source.gazette_indexing.unaccepted_pages != null && source.gazette_indexing.unaccepted_pages > 0 && <p>Páginas dos diários ainda não validadas: {source.gazette_indexing.unaccepted_pages}. Essas páginas precisam de processamento adicional de layout ou OCR.</p>}
        {!!source.gazette_indexing.replay_blocked?.gazette_replay_group_over_limit && <p>Edições que não podem ser reprocessadas por causa da quantidade de índices relacionados: {source.gazette_indexing.replay_blocked.gazette_replay_group_over_limit}. A equipe técnica precisa ampliar o suporte; a edição continua parcial.</p>}
        {!!source.gazette_indexing.replay_blocked?.gazette_replay_peer_not_ready && <p>Edições aguardando a validação dos índices relacionados: {source.gazette_indexing.replay_blocked.gazette_replay_peer_not_ready}. O sistema tentará novamente quando eles estiverem prontos; contextos incompatíveis exigem investigação técnica.</p>}
        {!!source.gazette_indexing.replay_blocked?.gazette_replay_multiple_indexes && <p>Edições aguardando verificação dos índices relacionados: {source.gazette_indexing.replay_blocked.gazette_replay_multiple_indexes}. A causa será atualizada na próxima tentativa.</p>}
      </div>)}
    </details>
  </section>;
}

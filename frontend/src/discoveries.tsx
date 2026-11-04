import { useEffect, useState } from 'react';
import { api, type Discovery } from './api';

const processingLabels: Record<string, string> = {
  initial_inspection: 'Inspeção inicial', processing_documents: 'Processando documentos',
  processing_supplementary: 'Documentos essenciais processados · processando complementos',
  essential_documents_processed: 'Documentos essenciais processados · elegibilidade em verificação',
  recovery_needed: 'Recuperação necessária',
};

const fetchLabels: Record<string, string> = {
  excluded: 'Arquivo excluído da coleta automática por escopo',
  unresolved: 'Arquivo indisponível · nenhum substituto oficial único foi confirmado',
  needs_reader: 'Download suspenso · o formato ou tamanho exige suporte adicional',
  needs_authority: 'Download suspenso · o destino precisa de comprovação oficial',
  retry: 'Falha temporária · nova tentativa automática agendada',
  recovered: 'Link oficial recuperado automaticamente',
  available: 'Arquivo disponível novamente no endereço original',
  replacement_failed: 'Falha ao baixar o substituto · sujeito ao limite de tentativas',
  retries_exhausted: 'Arquivo indisponível · limite de tentativas atingido',
};

export function Discoveries({ revision }: { revision?: string }) {
  const [items, setItems] = useState<Discovery[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [detail, setDetail] = useState<Discovery | null>(null);

  async function load(after = '') {
    setLoading(true); setError('');
    try {
      const result = await api.discoveries(after);
      setItems(previous => after ? Array.from(new Map([...previous, ...result.items].map(item => [item.id, item])).values()) : result.items);
      setCursor(result.next_cursor);
    } catch { setError('Não foi possível carregar os concursos em verificação.'); }
    finally { setLoading(false); }
  }

  async function inspect(id: string) {
    setError('');
    try { setDetail(await api.discovery(id)); }
    catch { setError('Não foi possível carregar o inventário deste concurso. Ele pode ter sido confirmado e movido para o catálogo.'); }
  }

  useEffect(() => { void load(); }, [revision]);

  return <section className="panel" aria-label="Concursos em verificação">
    <div className="panel-heading"><div><div className="eyebrow">DESCOBERTAS OFICIAIS</div><h2>Em verificação</h2></div>
      <button className="outline-button" disabled={loading} onClick={() => void load()}>Atualizar lista</button></div>
    <p>Registros preliminares. Cargos de TI, lotação, regime e inscrições ainda precisam de confirmação. Eles não entram nas oportunidades compatíveis com seu perfil.</p>
    {error && <p className="error" role="alert">{error}</p>}
    {loading && <p role="status">Carregando descobertas…</p>}
    {!loading && !items.length && <p>Nenhuma descoberta nesta página. A coleta e a inspeção continuam no servidor.</p>}
    {items.map(item => <article className="run-row" key={item.id}>
      <strong>{item.title}</strong><DiscoveryInstitution item={item} />
      <span>Situação: {item.status === 'authorized' ? 'Autorizado' : item.status === 'published' ? 'Edital publicado' : 'Em verificação'} · {processingLabels[item.processing_status] || item.processing_status}</span>
      <span>{item.document_counts.inventoried} arquivos mapeados · {item.document_counts.downloaded} baixados · {item.document_counts.inspected} inspecionados · {item.document_counts.processed} processados</span>
      <button className="text-button" onClick={() => void inspect(item.id)}>Ver documentos e andamento ↗</button>
    </article>)}
    {cursor && <button className="outline-button" disabled={loading} onClick={() => void load(cursor)}>Carregar mais descobertas</button>}
    {detail && <DiscoveryDetail item={detail} close={() => setDetail(null)} />}
  </section>;
}

/** Keep an unknown institution visible without treating a publisher as the employer. */
export function DiscoveryInstitution({ item }: { item: Pick<Discovery, 'institution' | 'institution_unconfirmed'> }) {
  return <span>{item.institution || 'Órgão não identificado'}{item.institution_unconfirmed ? ' · órgão responsável ainda em verificação' : ''}</span>;
}

function DiscoveryDetail({ item, close }: { item: Discovery; close: () => void }) {
  return <section className="detail" aria-label="Andamento do concurso">
    <div className="detail-heading"><h3>{item.title}</h3><button className="text-button" onClick={close}>Fechar</button></div>
    <p>A primeira página ajuda a identificar o arquivo. Ela não confirma a leitura completa nem todos os requisitos do concurso.</p>
    <a className="primary-link" href={item.source_url} target="_blank" rel="noreferrer">Publicação oficial ↗</a>
    {item.documents.map(document => <div className="run-row" key={document.url}>
      <a href={document.fetch?.resolved_url || document.url} target="_blank" rel="noreferrer">{document.title || document.label || document.kind} ↗</a>
      {document.fetch && <span>{document.fetch.state === 'dead' ? fetchLabels.retries_exhausted : fetchLabels[document.fetch.outcome] || 'Recuperação de download em andamento'}</span>}
      <span>{document.analysis_on_demand ? 'Material para análise sob demanda' : document.extraction_status === 'extracted' ? 'Texto processado' : document.triage_status === 'inspected' ? 'Primeira página inspecionada · restante pendente' : 'Inspeção pendente'}</span>
      {document.first_page && <details><summary>Trecho da primeira página</summary><p>{document.first_page.text}</p></details>}
    </div>)}
    <h3>Publicações em ordem cronológica</h3>
    {item.timeline?.map(publication => <div className="run-row" key={publication.url}>
      <span>{publication.sort_date || 'Data não identificada'}</span><a href={publication.url} target="_blank" rel="noreferrer">Consultar publicação ↗</a>
    </div>)}
  </section>;
}

import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, type ChatReply, type Discovery, type DiscoveryProgress, type StudyDocument } from './api';
import { DocumentValidationProgress } from './document-validation-progress';
import { AnswerEvidence } from './answer-evidence';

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
    {detail && <LiveDiscoveryDetail key={detail.id} initial={detail} close={() => setDetail(null)} />}
  </section>;
}

/** Keep an unknown institution visible without treating a publisher as the employer. */
export function DiscoveryInstitution({ item }: { item: Pick<Discovery, 'institution' | 'institution_unconfirmed'> }) {
  return <span>{item.institution || 'Órgão não identificado'}{item.institution_unconfirmed ? ' · órgão responsável ainda em verificação' : ''}</span>;
}

function LiveDiscoveryDetail({ initial, close }: { initial: Discovery; close: () => void }) {
  const [item, setItem] = useState<Discovery | null>(initial);
  const [progress, setProgress] = useState<DiscoveryProgress | null>(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const current = await api.discovery(initial.id);
        if (active) { setItem(current); setProgress(null); setError(''); }
      } catch {
        // A replay or revoked permission must also withdraw an already open preview and answer.
        if (active) { setItem(null); setProgress(null); setError('Conteúdo temporariamente indisponível. As evidências podem estar em revalidação ou o concurso pode ter mudado de seção.'); }
        try { const status = await api.discoveryProgress(initial.id); if (active) setProgress(status); }
        catch { /* Diagnostics never authorize a fallback to the old preview. */ }
      } finally {
        if (active) timer = setTimeout(() => void refresh(), 5000);
      }
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [initial.id, retry]);
  return <>{error && <section aria-label="Andamento do concurso"><p role="alert">{error}</p>
    {progress && <div><a href={progress.source_url} target="_blank" rel="noreferrer">Publicação oficial ↗</a>
      {progress.documents.map(document => <div className="run-row" key={document.url}>
        <a href={document.url} target="_blank" rel="noreferrer">Documento oficial ↗</a>
        <DocumentValidationProgress progress={document.validation_progress} /></div>)}</div>}
    <button onClick={() => setRetry(value => value + 1)}>Tentar novamente</button><button onClick={close}>Fechar</button></section>}
    {item && <DiscoveryDetail item={item} close={close} />}</>;
}

function DiscoveryDetail({ item, close }: { item: Discovery; close: () => void }) {
  return <section className="detail" aria-label="Andamento do concurso">
    <div className="detail-heading"><h3>{item.title}</h3><button className="text-button" onClick={close}>Fechar</button></div>
    <p>A primeira página ajuda a identificar o arquivo. Ela não confirma a leitura completa nem todos os requisitos do concurso.</p>
    <a className="primary-link" href={item.source_url} target="_blank" rel="noreferrer">Publicação oficial ↗</a>
    {item.documents.map(document => <div className="run-row" key={document.url}>
      <a href={document.fetch?.resolved_url || document.url} target="_blank" rel="noreferrer">{document.title || document.label || 'Documento oficial'} ↗</a>
      {document.fetch && <span>{document.fetch.state === 'dead' ? fetchLabels.retries_exhausted : fetchLabels[document.fetch.outcome] || 'Recuperação de download em andamento'}</span>}
      {!document.validation_progress && <span>{document.analysis_on_demand ? 'Material para análise sob demanda' : document.extraction_status === 'extracted' ? 'Texto processado' : document.triage_status === 'inspected' ? 'Primeira página inspecionada · restante pendente' : 'Inspeção pendente'}</span>}
      {document.validation_progress && <DocumentValidationProgress progress={document.validation_progress} />}
      {document.first_page && <details><summary>Trecho da primeira página</summary><p>{document.first_page.text}</p></details>}
    </div>)}
    <UnresolvedDocumentLinks documents={item.unresolved_documents} />
    <h3>Publicações em ordem cronológica</h3>
    {item.timeline?.map(publication => <div className="run-row" key={publication.url}>
      <span>{publication.sort_date || 'Data não identificada'}</span><a href={publication.url} target="_blank" rel="noreferrer">Consultar publicação ↗</a>
    </div>)}
    {item.ingestion_version === 2 && <DiscoveryChat evidenceRevision={item.documents.map(document => document.validation_progress?.revision || '').join(':')} workspaceId={item.id} />}
  </section>;
}

/** Keep uncertain file relationships separate from a concurso's verified document inventory. */
export function UnresolvedDocumentLinks({ documents }: { documents: Discovery['unresolved_documents'] }) {
  if (!documents?.total) return null;
  return <section aria-label="Arquivos com vínculo não confirmado">
    <h3>Arquivos com vínculo não confirmado · {documents.total}</h3>
    <p>Estes links apareceram na página oficial, mas a relação com este concurso ainda não foi comprovada. Esse vínculo não autoriza coleta nem uso como evidência. A investigação é uma pendência técnica do coletor.</p>
    {documents.items.map((document, index) => <div className="run-row" key={`${document.url}-${index}`}>
      <a href={document.url} target="_blank" rel="noreferrer">{document.title || 'Consultar arquivo'} ↗</a>
      <span>{document.reason === 'other_contests_section' ? 'O link aparece em uma seção de outros concursos.' : 'Não há identificação suficiente de que o arquivo pertence a esta edição.'}</span>
    </div>)}
    {documents.total > documents.items.length && <p>Exibindo os primeiros {documents.items.length} links de {documents.total}.</p>}
  </section>;
}

/** Discuss verified preliminary evidence and optionally include the account's own study PDFs. */
export function DiscoveryChat({ workspaceId, evidenceRevision = '' }: { workspaceId: string; evidenceRevision?: string }) {
  const [available, setAvailable] = useState<boolean | null | 'unavailable'>(null);
  const [materials, setMaterials] = useState<StudyDocument[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<ChatReply | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const contextKey = `${workspaceId}:${evidenceRevision}`;
  const currentContext = useRef(contextKey);
  currentContext.current = contextKey;
  useEffect(() => { setAnswer(null); setError(''); setBusy(false); }, [evidenceRevision]);
  useEffect(() => {
    let active = true;
    setAvailable(null); setMaterials([]); setSelected([]); setQuestion(''); setAnswer(null); setError(''); setBusy(false);
    void api.runtime().then(result => { if (active) setAvailable(result.agent_enabled); }).catch(() => { if (active) setAvailable('unavailable'); });
    void api.documents().then(result => { if (active) setMaterials(result.items); }).catch(() => { if (active) setError('Não foi possível carregar seus materiais.'); });
    return () => { active = false; };
  }, [workspaceId]);
  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (available !== true) return;
    setBusy(true); setError(''); setAnswer(null);
    try { const result = await api.chatWorkspace(question, workspaceId, selected); if (currentContext.current === contextKey) setAnswer(result); }
    catch (failure) { if (currentContext.current === contextKey) setError(failure instanceof Error ? failure.message : 'Não foi possível consultar o assistente.'); }
    finally { if (currentContext.current === contextKey) setBusy(false); }
  }
  return <section aria-label="Conversar sobre o concurso">
    <h3>Conversar sobre este concurso</h3>
    <p>O assistente usa o texto oficial verificado disponível. Você também pode incluir seus materiais processados.</p>
    <form className="form" onSubmit={ask}>
      {materials.filter(item => item.extracted_pages > 0).map(item => <label className="check" key={item.id}>
        <input type="checkbox" checked={selected.includes(item.id)} onChange={event => setSelected(current => event.target.checked ? [...current, item.id] : current.filter(id => id !== item.id))} />{item.title}
      </label>)}
      <label>Pergunta<textarea value={question} onChange={event => setQuestion(event.target.value)} rows={3} required /></label>
      <button className="primary-button" disabled={busy || available !== true}>{available === false ? 'Assistente pausado' : available === 'unavailable' ? 'Assistente indisponível' : available === null ? 'Verificando assistente…' : busy ? 'Consultando…' : 'Perguntar'}</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
    {answer && <div className="answer"><p>{answer.answer}</p>{answer.context_notice && <p>{answer.context_notice}</p>}
      {answer.citations.length > 0 && <ul>{answer.citations.map((citation, index) => <li key={`${citation.document_id}-${index}`}>
        {safeCitationUrl(citation.source_url) ? <a href={safeCitationUrl(citation.source_url)} target="_blank" rel="noreferrer">{citation.title}</a> : citation.title}
        {citation.page != null ? ` · página ${citation.page}` : ''}</li>)}</ul>}
      <AnswerEvidence answer={answer} />{answer.unsupported_citations && <p>Parte das citações não pôde ser confirmada.</p>}
    </div>}
  </section>;
}

function safeCitationUrl(value?: string): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : undefined;
  } catch { return undefined; }
}

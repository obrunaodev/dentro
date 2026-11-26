import React, {useEffect, useState} from 'react';
import {publicScopeLink} from './catalogScope';

type DocumentPage = {
  identifier: string;
  source_url: string;
  page: number;
  total: number;
  text: string;
  original_available: boolean;
  version?: string;
  verification?: 'current' | 'last_verified';
  source_scope?: 'signed_publication' | 'event_attachment';
  state: 'indexed' | 'pending' | 'blank' | 'unavailable';
};
type Inventory = {
  attachments: {id: string; title: string; source_url: string; format: string; verification?: 'current' | 'last_verified'}[];
  next_page: number | null;
};

const notices = {
  unavailable: 'O texto desta publicação ainda não está disponível no Dentro.',
  pending: 'Esta página aguarda validação do texto.',
  blank: 'Esta página foi classificada como em branco.',
};

function readerUrl(locator: string, page: number, attachment: string | null, version?: string | null) {
  const query = new URLSearchParams({edital: locator, pagina: String(page)});
  if (attachment) query.set('attachment', attachment);
  if (version) query.set('versao', version);
  return publicScopeLink('/?' + query);
}

/** Fetch the current scoped archive record and discard a response for a previous URL. */
export function useCatalogRead<T>(url: string | null) {
  const [result, setResult] = useState<{url: string; value?: T; failed?: boolean} | null>(null);
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]);
    void fetch(publicScopeLink(url), {signal, cache: 'no-store'}).then(async reply => {
      if (!reply.ok) throw new Error('Consulta indisponível');
      const value: T = await reply.json();
      if (!controller.signal.aborted) setResult({url, value});
    }).catch(() => { if (!controller.signal.aborted) setResult({url, failed: true}); });
    return () => controller.abort();
  }, [url]);
  return result?.url === url ? result : null;
}

function RelatedDocuments({locator}: {locator: string}) {
  const [page, setPage] = useState(1);
  const result = useCatalogRead<Inventory>(`/api/catalog/document/${locator}/attachments?page=${page}`);
  if (result?.failed) return <p role="status">Não foi possível consultar os anexos no Dentro.</p>;
  const inventory = result?.value;
  if (!inventory || (!inventory.attachments.length && page === 1)) return null;
  return <section className="related-documents"><h3>Documentos vinculados</h3>
    <ul>{inventory.attachments.map(file => <li key={file.id}>
      <a href={readerUrl(locator, 1, file.id)}>{file.title || 'Documento oficial'}</a>
      {' · '}{file.format.toUpperCase()}{file.verification === 'last_verified' && ' · Última versão verificada'}
    </li>)}</ul>
    {(page > 1 || inventory.next_page) && <nav aria-label="Páginas de documentos vinculados">
      {page > 1 && <button onClick={() => setPage(page - 1)}>Anteriores</button>}
      {inventory.next_page && <button onClick={() => setPage(inventory.next_page!)}>Próximos</button>}
    </nav>}
  </section>;
}

/** Open the retained edition and its verified page text within Dentro. */
export function OfficialDocument({locator, page, attachment, version}: {locator: string; page: string | null; attachment: string | null; version: string | null}) {
  const number = page ?? '1';
  const valid = /^[a-f0-9-]{36}\/[a-f0-9]{64}$/.test(locator) && /^[1-9][0-9]{0,3}$/.test(number)
    && [attachment, version].every(value => value === null || /^[a-f0-9]{64}$/.test(value));
  const base = '/api/catalog/document/' + locator;
  const params = new URLSearchParams();
  if (attachment) params.set('attachment', attachment);
  if (version) params.set('version', version);
  const url = valid ? base + '?page=' + number + (params.size ? '&' + params : '') : null;
  const result = useCatalogRead<DocumentPage>(url);
  if (!valid) return <p role="alert">Endereço de documento inválido.</p>;
  const record = result?.value;
  if (!record) return <p role="status">{result?.failed ? 'Não foi possível consultar o documento no Dentro.' : 'Consultando o acervo…'}</p>;
  const pinned = version || record.version;
  if (pinned) params.set('version', pinned);
  return <article className="official-document">
    <h2>{record.identifier}</h2>
    {record.source_scope === 'signed_publication' && <p>Publicação oficial do ato</p>}
    {record.verification === 'last_verified' && <p role="status">Última versão verificada. A nova consulta à fonte ainda não confirmou se houve alterações.</p>}
    <p>{record.original_available ? <a href={publicScopeLink(base + '/original' + (params.size ? '?' + params : ''))} download>Baixar original arquivado</a>
      : 'Original ainda não disponível no acervo.'}
      {' · '}<a href={record.source_url} target="_blank" rel="noopener noreferrer">Fonte oficial</a></p>
    {record.total > 0 && <nav className="official-document-nav" aria-label="Páginas do documento">
      {record.page > 1 && <a href={readerUrl(locator, Math.min(record.total, record.page - 1), attachment, pinned)}>Anterior</a>}
      <span>Página {record.page} de {record.total}</span>
      {record.page < record.total && <a href={readerUrl(locator, record.page + 1, attachment, pinned)}>Próxima</a>}
    </nav>}
    {record.state === 'indexed' ? <pre className="official-document-text">{record.text}</pre> :
      <p role="status">{record.page > record.total && record.total > 0 ? 'Página fora do documento.' : notices[record.state]}</p>}
    {attachment ? <p><a href={readerUrl(locator, 1, null)}>Voltar à publicação</a></p> : <RelatedDocuments locator={locator} />}
  </article>;
}

import React, {useEffect, useState} from 'react';

type DocumentPage = {
  identifier: string;
  source_url: string;
  page: number;
  total: number;
  text: string;
  state: 'indexed' | 'pending' | 'blank' | 'unavailable';
};

const notices = {
  unavailable: 'A versão extraída deste edital ainda não está disponível.',
  pending: 'Esta página ainda não tem texto validado.',
  blank: 'Esta página foi classificada como em branco.',
};

export function OfficialDocument({locator, page}: {locator: string; page: string | null}) {
  const [record, setRecord] = useState<DocumentPage | null>(null);
  const [message, setMessage] = useState('Consultando texto validado…');
  const number = page ?? '1';

  useEffect(() => {
    if (!/^[a-f0-9-]{36}\/[a-f0-9]{64}$/.test(locator) || !/^[1-9][0-9]{0,3}$/.test(number)) {
      setMessage('Endereço do edital inválido.');
      return;
    }
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);
    void fetch(`/api/catalog/document/${locator}?page=${number}`, {signal, cache: 'no-store'})
      .then(async reply => {
        if (!reply.ok) throw new Error('Leitura indisponível');
        setRecord(await reply.json());
      }).catch(() => {
        if (!controller.signal.aborted) setMessage('Não foi possível consultar o edital.');
      });
    return () => controller.abort();
  }, [locator, number]);

  if (!record) return <p role="status">{message}</p>;
  const link = (value: number) => `/?${new URLSearchParams({edital: locator, pagina: String(value)})}`;
  return <article className="official-document">
    <h2>Edital {record.identifier}</h2>
    <p><a href={record.source_url} target="_blank" rel="noopener">Original oficial</a></p>
    {record.total > 0 && <nav className="official-document-nav" aria-label="Páginas do edital">
      {record.page > 1 && <a href={link(Math.min(record.total, record.page - 1))}>Anterior</a>}
      <span>Página {record.page} de {record.total}</span>
      {record.page < record.total && <a href={link(record.page + 1)}>Próxima</a>}
    </nav>}
    {record.state === 'indexed' ? <pre className="official-document-text">{record.text}</pre> :
      <p role="status">{record.page > record.total && record.total > 0 ? 'Página fora do edital.' : notices[record.state]}</p>}
  </article>;
}

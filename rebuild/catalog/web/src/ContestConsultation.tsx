import React, {useEffect, useRef, useState} from 'react';
import {publicScopeLink} from './catalogScope';

type Citation = {act: string; attachment: string; digest: string; title: string; page: number; offset: number; quote: string; verification?: 'current' | 'last_verified'};
type Answer = {mode: 'qwen' | 'excerpts' | 'no_match' | 'changed' | 'incomplete'; citations: Citation[]};

function pageLink(contest: string, citation: Citation) {
  const params = new URLSearchParams({edital: contest + '/' + citation.act, pagina: String(citation.page), versao: citation.digest});
  if (citation.attachment) params.set('attachment', citation.attachment);
  return publicScopeLink('/?' + params);
}

/** Ask a question using only the selected concurso's public, archived documents. */
export function ContestConsultation({contestId}: {contestId: string}) {
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), [contestId]);

  async function ask(event: React.FormEvent) {
    event.preventDefault();
    if (busy || question.trim().length < 2) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setStatus('Consultando as páginas validadas…');
    setAnswer(null);
    try {
      const reply = await fetch(publicScopeLink('/api/catalog/consultation/' + contestId), {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({question: question.trim()}),
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(120000)]), cache: 'no-store',
      });
      if (!reply.ok) throw new Error();
      const result: Answer = await reply.json();
      if (controller.signal.aborted) return;
      setAnswer(result);
      setStatus({qwen: 'Resposta citada pelo assistente.', excerpts: 'Trechos encontrados nas páginas validadas.',
        no_match: 'Não encontrei trechos sobre isso nas páginas já validadas deste concurso.',
        incomplete: 'A documentação verificada ainda não permite confirmar essa informação para a vaga.',
        changed: 'Os documentos foram atualizados. Recarregue a ficha e consulte novamente.'}[result.mode]);
    } catch {
      if (!controller.signal.aborted) setStatus('Consulta indisponível no momento. Tente novamente.');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section className="brief-timeline"><h3>Consulte os documentos</h3>
    <form onSubmit={ask}><label htmlFor="concurso-question">Sua pergunta sobre este concurso</label>{' '}
      <input id="concurso-question" type="text" minLength={2} maxLength={240} size={38} required
        value={question} onChange={event => setQuestion(event.target.value)} />{' '}
      <button type="submit" disabled={busy || question.trim().length < 2}>Perguntar</button>
    </form>
    <p role="status">{status}</p>
    {answer?.citations.map(item => <blockquote key={item.digest + ':' + item.page + ':' + item.offset}>
      <p>{item.quote}</p><cite><a href={pageLink(contestId, item)} target="_blank" rel="noopener">
        {item.title} · página {item.page}</a>{item.verification === 'last_verified' && ' · Última versão verificada; nova consulta à fonte pendente.'}</cite></blockquote>)}
  </section>;
}

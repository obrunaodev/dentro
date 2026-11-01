import React from 'react';
import type { ChatReply } from './api';

/** Show the stored passages behind the answer so readers can check the original wording. */
export function AnswerEvidence({ answer }: { answer: ChatReply }) {
  if (!answer.evidence?.length) return null;
  return <details className="answer-evidence"><summary>Conferir trechos citados</summary>
    <p>Estes são os trechos enviados ao assistente que correspondem às referências citadas. Eles permitem conferir a resposta, mas não garantem que toda interpretação esteja correta.</p>
    {answer.evidence.map((item, index) => <div key={`${item.text_sha256}-${index}`}>
      <strong>{item.title}{item.page != null ? ` · página ${item.page}` : ''}</strong>
      <p>{item.text}</p>
    </div>)}
  </details>;
}

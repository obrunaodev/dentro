import React, { useEffect, useState } from 'react';
import { api, type ResearchReference } from './api';

/** Offer versioned research vocabulary with its evidence before saving account preferences. */
export function ResearchVocabulary({ onApply }: { onApply: (reference: ResearchReference) => void }) {
  const [reference, setReference] = useState<ResearchReference | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    void api.researchReference().then(value => { if (active) setReference(value); })
      .catch(() => { if (active) setError('Não foi possível consultar o vocabulário de referência.'); });
    return () => { active = false; };
  }, []);
  return <section aria-label="Vocabulário de TI com referências">
    <div className="regional-heading"><div><div className="eyebrow">VOCABULÁRIO PESQUISADO</div>
      <h3>{reference?.label || 'Consultando referências…'}</h3></div>
      <button type="button" className="outline-button" disabled={!reference} onClick={() => { if (reference) onApply(reference); }}>Usar termos de TI ↗</button></div>
    {reference && <><p>{reference.role_terms.length} títulos e especialidades · {reference.search_terms.length} expressões de publicação. Os termos só ficam vinculados à sua conta ao salvar a pesquisa.</p>
      <details><summary>Critérios e fontes do vocabulário</summary><p>{reference.limitation}</p>
        <ul>{reference.provenance.map(item => <li key={item.url}><a href={item.url} target="_blank" rel="noreferrer">{item.label}</a></li>)}</ul>
      </details></>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}

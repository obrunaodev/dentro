import React from 'react';
import type { CatalogItem } from './api';

/** Present the official publication trail and literal IT jobs for a contest. */
export function ContestEvidence({ item }: { item: CatalogItem }) {
  const details = item.details;
  if (!details?.notice_url) return null;
  const origin = details.diary_origin;
  return <div className="document-list" aria-label="Publicação e cargos identificados">
    <div className="eyebrow">PUBLICAÇÃO E CARGOS</div>
    {details.processing_coverage?.status === 'partial' && <p role="status">Dados essenciais verificados em páginas validadas. Extração parcial: {details.processing_coverage.accepted_pages}/{details.processing_coverage.total_pages} páginas; as demais ainda precisam de processamento.</p>}
    {details.notice_id && <p>Edital {details.notice_id}</p>}
    {details.banca && <p>Banca: <a href={details.banca.source_url} target="_blank" rel="noreferrer">{details.banca.name}</a>
      {details.banca.page != null ? ` · página ${details.banca.page}` : ''}</p>}
    {origin?.act_url ? <p><a href={origin.act_url} target="_blank" rel="noreferrer">Consultar ato no Diário Oficial ↗</a>
      {origin.page != null ? ` · página ${origin.page}` : ''}</p> : <p>Publicação inicial no diário ainda não vinculada.</p>}
    {details.it_roles?.map((role, index) => <div className="run-row" key={`${role.title}-${index}`}>
      <strong>{role.title}</strong><a className="text-button" href={role.source_url} target="_blank" rel="noreferrer">
        Conferir no edital{role.page != null ? ` · página ${role.page}` : ''} ↗</a>
    </div>)}
  </div>;
}

import React from 'react';
import type { CatalogItem } from './api';

/** Present the official publication trail and literal IT jobs for a contest. */
export function ContestEvidence({ item }: { item: CatalogItem }) {
  const details = item.details;
  if (!details || (!details.notice_url && details.ingestion_version !== 2)) return null;
  const current = details.ingestion_version === 2;
  const origin = details.diary_origin;
  return <div className="document-list" aria-label="Publicação e cargos identificados">
    <div className="eyebrow">PUBLICAÇÃO E CARGOS</div>
    {details.processing_coverage?.status === 'partial' && <p role="status">Dados essenciais verificados em páginas validadas. Extração parcial: {details.processing_coverage.accepted_pages}/{details.processing_coverage.total_pages} páginas; as demais ainda precisam de processamento.</p>}
    {details.notice_id && <p>Edital {details.notice_id}</p>}
    {current && (details.notice_url ? <p><a href={details.notice_url} target="_blank" rel="noreferrer">Consultar edital de abertura ↗</a></p>
      : <p>Documento de abertura ainda não vinculado.</p>)}
    {current && !details.banca && <p>Banca organizadora ainda não confirmada.</p>}
    {details.banca && <p>Banca: <a href={details.banca.source_url} target="_blank" rel="noreferrer">{details.banca.name}</a>
      {details.banca.page != null ? ` · página ${details.banca.page}` : ''}</p>}
    {origin?.act_url ? <p><a href={origin.act_url} target="_blank" rel="noreferrer">Consultar ato no Diário Oficial ↗</a>
      {origin.page != null ? ` · página ${origin.page}` : ''}</p> : <p>Publicação inicial no diário ainda não vinculada.</p>}
    {current && details.it_roles.length === 0 && <p>Cargos de TI ainda não confirmados.</p>}
    {details.it_roles?.map((role, index) => <div className="run-row" key={`${role.title}-${index}`}>
      <strong>{role.title}</strong><a className="text-button" href={role.source_url} target="_blank" rel="noreferrer">
        {current ? 'Conferir fonte do cargo' : 'Conferir no edital'}{role.page != null ? ` · página ${role.page}` : ''} ↗</a>
      {current && <p>{role.passage}</p>}
    </div>)}
  </div>;
}

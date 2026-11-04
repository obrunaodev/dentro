import React, { useEffect, useState } from 'react';
import { api, type RegionalPreferences, type SourceDefinition, type SourceReference } from './api';
import { governmentBranches, regionalScopes } from './regions';

/** Resolve the shared source registry against saved geography without claiming complete coverage. */
export function ReferenceSources({ preferences, busy, onImport }: {
  preferences: RegionalPreferences; busy: boolean; onImport: (source: SourceDefinition) => void;
}) {
  const [reference, setReference] = useState<SourceReference | null>(null);
  const [error, setError] = useState('');
  const scope = JSON.stringify([preferences.scopes, preferences.states, preferences.branches]);
  useEffect(() => {
    let active = true;
    setError(''); setReference(null);
    void api.sourceReference().then(value => { if (active) setReference(value); })
      .catch(() => { if (active) setError('Não foi possível consultar o inventário de fontes.'); });
    return () => { active = false; };
  }, [scope]);
  return <section aria-label="Inventário pesquisado de fontes oficiais">
    <div className="eyebrow">FONTES OFICIAIS · INVENTÁRIO COMPARTILHADO</div>
    {reference && <><p>{reference.items.length} canais descobertos para as regiões e poderes salvos. Links de diretório e portais institucionais precisam de validação; não comprovam coleta completa.</p>
      {!preferences.branches.length && <p>Consulta dos canais de todos os poderes nas suas regiões. Selecione e salve os poderes antes de adicionar fontes à pesquisa.</p>}
      <details><summary>Ver canais, referências e lacunas</summary>
        <p>Base nacional: {reference.national_summary.states} UFs, {reference.national_summary.municipalities} localidades IBGE; canais diretos identificados em {reference.national_summary.municipalities_with_discovered_sources} localidades. Inventário municipal ainda parcial.</p>
        <ul>{reference.coverage.filter(item => item.status !== 'discovered').map(item => <li key={`${item.jurisdiction}:${item.territory}:${item.branch}`}>
          {regionalScopes.find(scope => scope.value === item.jurisdiction)?.label} · {item.territory || 'Nacional'} · {governmentBranches.find(branch => branch.value === item.branch)?.label}: {item.status === 'not_applicable' ? 'não se aplica à esfera municipal' : 'canal ainda não identificado'}
        </li>)}</ul>
        <div className="source-list">{reference.items.map(item => <div className="source-row" key={item.id}><div><strong>{item.label}</strong>
          <span>{item.kind === 'gazette' ? 'Canal de diário' : item.kind === 'organizer' ? 'Banca organizadora' : 'Portal institucional'} · {governmentBranches.find(branch => branch.value === item.branch)?.label} · {item.authority_status === 'approved' ? 'Identidade confirmada' : 'Fonte do inventário inicial'} · {item.protocol_validation?.status === 'sample_validated' ? 'Amostra legível; cobertura histórica não comprovada' : item.protocol_validation?.status === 'navigation_validated' ? 'Navegação legível; editais ainda precisam de validação' : 'Leitura ainda não validada'}</span>
          <a href={item.url} target="_blank" rel="noreferrer">{item.url}</a><br />
          <a href={item.provenance_url} target="_blank" rel="noreferrer">Fonte da identificação ↗</a></div>
          {item.definition ? <button type="button" className="text-button" disabled={busy || !preferences.configured} onClick={() => onImport(item.definition!)}>Adicionar à minha pesquisa ↗</button>
            : <span>Protocolo ou HTTPS pendente</span>}
        </div>)}</div>
      </details></>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}

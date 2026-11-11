import React, { useEffect, useRef, useState } from 'react';
import { api, type OfficialDocument } from './api';

const kinds: Record<string, string> = {
  notice: 'Edital', edital: 'Edital', amendment: 'Retificação', exam: 'Prova',
  answer_key: 'Gabarito', schedule: 'Cronograma', publication: 'Publicação oficial',
};

/** Show collected official documents and optionally select their chat context. */
export function OfficialLibrary({ opportunityId, onSelection, allowHistory = false, showFollowing = false, onFollowingChange, onEvidenceChange }: {
  opportunityId: string; onSelection?: (ids: string[]) => void; allowHistory?: boolean; showFollowing?: boolean; onFollowingChange?: () => void; onEvidenceChange?: () => void;
}) {
  const [documents, setDocuments] = useState<OfficialDocument[]>([]);
  const [partial, setPartial] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [version, setVersion] = useState(0);

  const callbacks = useRef({ onSelection, onEvidenceChange });
  callbacks.current = { onSelection, onEvidenceChange };
  const selection = useRef(selected);
  selection.current = selected;
  useEffect(() => {
    let active = true;
    let initialized = false;
    let signature = '';
    let timer: ReturnType<typeof setTimeout>;
    setLoading(true); setError(''); setPartial(false); setDocuments([]);
    async function refresh() {
      try {
        const result = await api.officialDocuments(opportunityId);
        if (!active) return;
        const next = JSON.stringify(result);
        if (next !== signature) {
          if (signature) callbacks.current.onEvidenceChange?.();
          signature = next;
          const ids = result.items.filter(item => item.extracted_pages > 0).map(item => item.id);
          const chosen = initialized ? selection.current.filter(id => ids.includes(id)) : ids;
          initialized = true;
          setDocuments(result.items); setPartial(result.partial === true); setSelected(chosen);
          callbacks.current.onSelection?.(chosen);
        }
        setError('');
      } catch {
        if (active) {
          signature = ''; setDocuments([]); setSelected([]);
          callbacks.current.onSelection?.([]); callbacks.current.onEvidenceChange?.();
          setError('Documentos temporariamente indisponíveis. As evidências podem estar em revalidação.');
        }
      } finally {
        if (active) { setLoading(false); timer = setTimeout(() => void refresh(), 5000); }
      }
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [opportunityId, version]);

  function toggle(id: string, checked: boolean) {
    const ids = checked ? [...selected, id] : selected.filter(item => item !== id);
    setSelected(ids); onSelection?.(ids);
  }

  return <div className="document-list" aria-label="Documentos oficiais coletados">
    <div className="eyebrow">PUBLICAÇÕES EM ORDEM CRONOLÓGICA</div>
    {!loading && !error && <OfficialLibraryLimitNotice partial={partial} />}
    {(allowHistory || showFollowing) && <ContestHistory key={opportunityId} opportunityId={opportunityId} allowHistory={allowHistory} onFollowingChange={onFollowingChange} onCollected={() => setVersion(value => value + 1)} />}
    {loading ? <p role="status">Consultando documentos coletados…</p> : error ? <p role="alert">{error}</p> :
      !documents.length ? <p>Ainda não há documentos coletados para este concurso.</p> : documents.map(document =>
        <div className="run-row" key={document.id}>
          <span>{document.published_at ? `Publicado em ${document.published_at.slice(0, 10).split('-').reverse().join('/')}` : 'Data de publicação não identificada'}</span>
          <strong>{kinds[document.kind || ''] || 'Documento oficial'} · {document.title}</strong>
          {document.relationship === 'similar' && <span>Prova de outro órgão · confira a banca, o cargo e o conteúdo antes de comparar</span>}
          <OfficialDocumentCoverage document={document} />
          {document.text_normalization && <span>Texto normalizado após extração · arquivo original preservado</span>}
          <a className="text-button" href={document.url} target="_blank" rel="noreferrer">Abrir na fonte ↗</a>
          {onSelection && <label className="check"><input type="checkbox" checked={selected.includes(document.id)} disabled={!document.extracted_pages}
            onChange={event => toggle(document.id, event.target.checked)} /> Incluir na conversa</label>}
        </div>)}
  </div>;
}

/** Disclose that the assistant context contains only part of the stored official material. */
export function OfficialLibraryLimitNotice({ partial }: { partial: boolean }) {
  return partial ? <p role="status">Consulta parcial ao acervo: alguns documentos ou páginas ainda não estão disponíveis neste contexto. A conversa usa apenas os trechos validados carregados.</p> : null;
}

/** Explain which document pages are available and whether remaining extraction needs recovery. */
export function OfficialDocumentCoverage({ document }: { document: OfficialDocument }) {
  const coverage = document.processing_coverage;
  if (!coverage) return <span>{document.extracted_pages ? `${document.extracted_pages} páginas disponíveis para consulta` : 'Texto ainda indisponível para o assistente'}</span>;
  const labels = { complete: 'extração concluída', partial: 'restante em processamento', quarantined: 'extração incompleta; recuperação pendente' };
  return <span>{coverage.accepted_pages}/{coverage.total_pages} páginas validadas · {labels[coverage.status]}</span>;
}

function ContestHistory({ opportunityId, onCollected, allowHistory, onFollowingChange }: { opportunityId: string; onCollected: () => void; allowHistory: boolean; onFollowingChange?: () => void }) {
  const [followed, setFollowed] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);
  const [collecting, setCollecting] = useState(false);
  const [message, setMessage] = useState('');
  const [loadError, setLoadError] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let active = true;
    setFollowed(null); setLoadError(false);
    void api.saved().then(result => {
      if (active) setFollowed(result.items.includes(opportunityId));
    }).catch(() => { if (active) setLoadError(true); });
    return () => { active = false; };
  }, [opportunityId, version]);

  async function toggleFollowing() {
    if (followed === null) return;
    setSaving(true); setMessage('');
    try {
      if (followed) await api.unsave(opportunityId);
      else await api.save(opportunityId);
      setFollowed(!followed); onFollowingChange?.();
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Não foi possível alterar os concursos acompanhados.'); }
    finally { setSaving(false); }
  }

  async function fetchHistory() {
    if (!followed || saving || collecting) return;
    setCollecting(true); setMessage('');
    try {
      const result = await api.fetchHistory(opportunityId);
      setMessage(result.limitation); onCollected();
    } catch (error) { setMessage(error instanceof Error ? error.message : 'Não foi possível consultar o histórico.'); }
    finally { setCollecting(false); }
  }

  return <div>
    <div className="refresh-actions">
      <button type="button" className="outline-button" disabled={followed === null || saving || collecting || !allowHistory && !followed}
        aria-pressed={followed === true} onClick={() => void toggleFollowing()}>
        {saving ? 'Salvando…' : followed ? 'Deixar de acompanhar' : 'Acompanhar concurso'}</button>
      {allowHistory && <button type="button" className="outline-button" disabled={!followed || saving || collecting}
        onClick={() => void fetchHistory()}>{collecting ? 'Buscando provas e gabaritos…' : 'Buscar provas anteriores e similares'} ↗</button>}
    </div>
    <p>{followed === null && !loadError ? 'Consultando concursos acompanhados…' :
      !allowHistory ? 'Os dados oficiais e o chatbot continuam disponíveis. Você pode deixar de acompanhar este concurso.' : 'A busca de provas anteriores e similares fica disponível para os concursos que você acompanha.'}</p>
    {loadError && <p role="alert">Não foi possível consultar os concursos acompanhados. <button type="button" className="text-button"
      onClick={() => setVersion(value => value + 1)}>Tentar novamente ↗</button></p>}
    {message && <p role="status">{message}</p>}
  </div>;
}

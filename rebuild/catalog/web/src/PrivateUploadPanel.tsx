import React, {useEffect, useRef, useState} from 'react';
import {listUploads, maxPdfBytes, sendPdf, uploadContentUrl, UploadsUnavailable, type Upload} from './privateUploads';

const statusLabels: Record<Upload['status'], string> = {
  pending: 'Aguardando envio', processing: 'Em processamento', ready: 'Pronto para baixar', failed: 'Falha no envio',
};

function message(error: unknown, fallback: string) {
  return error instanceof Error && error.name === 'Error' ? error.message : fallback;
}

export function PrivateUploadPanel({csrf}: {csrf: string}) {
  const session = useRef<AbortController | null>(null);
  const [draft, setDraft] = useState<{file: File; requestId: string} | null>(null);
  const [items, setItems] = useState<Upload[]>([]);
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(true);
  const [notice, setNotice] = useState('Carregando arquivos');

  async function refresh(controller: AbortController) {
    setBusy(true);
    try {
      const uploads = await listUploads(controller.signal);
      if (controller.signal.aborted) return;
      setVisible(true);
      setItems(uploads);
      setNotice(uploads.length ? 'Lista atualizada.' : 'Nenhum arquivo enviado.');
    } catch (error) {
      if (controller.signal.aborted) return;
      setVisible(!(error instanceof UploadsUnavailable));
      setNotice(message(error, 'Não foi possível carregar seus arquivos.'));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    session.current = controller;
    void refresh(controller);
    return () => controller.abort();
  }, []);

  function select(file: File | null) {
    setDraft(null);
    if (!file) return;
    if (file.size < 1 || file.size > maxPdfBytes || !/\.pdf$/i.test(file.name) ||
        (file.type && file.type !== 'application/pdf')) {
      setNotice('Selecione um PDF de até 25 MB.');
      return;
    }
    setDraft({file, requestId: crypto.randomUUID()});
    setNotice('Arquivo selecionado.');
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const controller = session.current;
    if (!draft || !controller || busy) return;
    const form = event.currentTarget;
    setBusy(true);
    setNotice('Enviando o PDF.');
    try {
      const upload = await sendPdf(draft.file, draft.requestId, csrf, controller.signal);
      if (controller.signal.aborted) return;
      setItems(previous => [upload, ...previous.filter(item => item.id !== upload.id)]);
      setNotice(statusLabels[upload.status]);
      if (upload.status !== 'pending') {
        setDraft(null);
        form.reset();
      }
    } catch (error) {
      if (!controller.signal.aborted) setNotice(message(error, 'O envio foi interrompido. Tente novamente com o mesmo arquivo.'));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (!visible) return null;
  return <section className="private-uploads" aria-labelledby="private-upload-title">
    <h3 id="private-upload-title">Meus arquivos</h3>
    <form onSubmit={event => void submit(event)}>
      <label>Selecionar PDF de até 25 MB<input type="file" accept="application/pdf,.pdf" disabled={busy}
        onChange={event => select(event.target.files?.[0] ?? null)} /></label>
      <div className="account-actions">
        <button type="submit" disabled={busy || !draft}>Enviar PDF</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => {
          if (session.current) void refresh(session.current);
        }}>Atualizar arquivos</button>
      </div>
    </form>
    <p role="status" aria-live="polite">{notice}</p>
    {items.length > 0 && <ul aria-label="Arquivos privados">
      {items.map(item => <li key={item.id}>
        <strong>{item.filename}</strong><span>{statusLabels[item.status]}</span>
        {item.status === 'ready' && <a href={uploadContentUrl(item.id)} download>Baixar PDF</a>}
      </li>)}
    </ul>}
  </section>;
}

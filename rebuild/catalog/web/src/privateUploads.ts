export type UploadState = 'pending' | 'processing' | 'ready' | 'failed';
export type Upload = {id: string; filename: string; byte_count: number; status: UploadState};

export const maxPdfBytes = 25 * 1024 * 1024;
const base = '/api/private/uploads';
const states = new Set(['pending', 'processing', 'ready', 'failed']);
const idPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

export class UploadsUnavailable extends Error {}

function parseUpload(value: unknown): Upload {
  if (typeof value !== 'object' || value === null) throw new Error('Resposta de envio inválida.');
  const {id, filename, byte_count, status} = value as Record<string, unknown>;
  if (typeof id !== 'string' || !idPattern.test(id) || typeof filename !== 'string' ||
      typeof status !== 'string' || !states.has(status) || typeof byte_count !== 'number' ||
      !Number.isSafeInteger(byte_count) || byte_count < 1 || byte_count > maxPdfBytes) {
    throw new Error('Resposta de envio inválida.');
  }
  return {id, filename, byte_count, status: status as UploadState};
}

async function uploadRequest(path: string, signal: AbortSignal, init: RequestInit = {}) {
  const timeout = init.method === 'PUT' ? 60_000 : 10_000;
  const response = await fetch(path, {...init, credentials: 'same-origin', cache: 'no-store',
    signal: AbortSignal.any([signal, AbortSignal.timeout(timeout)])});
  if (!response.ok) {
    if (response.status === 404 && path === base && init.method === undefined) throw new UploadsUnavailable();
    if (response.status === 401 || response.status === 403) throw new Error('Entre novamente para acessar seus arquivos.');
    if (response.status === 413) throw new Error('O PDF ultrapassa o tamanho permitido.');
    if (response.status === 415 || response.status === 422) throw new Error('Selecione um PDF válido.');
    if (response.status === 409) throw new Error('O envio mudou. Atualize a lista antes de tentar novamente.');
    throw new Error('Não foi possível concluir o envio. Tente novamente.');
  }
  return response.json();
}

export function uploadContentUrl(id: string) {
  return `${base}/${encodeURIComponent(id)}/content`;
}

export async function listUploads(signal: AbortSignal): Promise<Upload[]> {
  const result = await uploadRequest(base, signal);
  if (!Array.isArray(result.uploads)) throw new Error('Resposta de envio inválida.');
  return result.uploads.map(parseUpload);
}

export async function sendPdf(file: File, requestId: string, csrf: string, signal: AbortSignal) {
  const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
  const sha256 = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('');
  const headers = {'X-CSRF-Token': csrf};
  const reserved = parseUpload(await uploadRequest(base, signal, {method: 'POST',
    headers: {...headers, 'Content-Type': 'application/json'},
    body: JSON.stringify({request_id: requestId, filename: file.name, byte_count: file.size, sha256})}));
  if (reserved.id !== requestId || reserved.byte_count !== file.size) throw new Error('O envio retornou um arquivo diferente.');
  if (reserved.status === 'ready' || reserved.status === 'failed') return reserved;
  const uploaded = parseUpload(await uploadRequest(uploadContentUrl(reserved.id), signal, {method: 'PUT',
    headers: {...headers, 'Content-Type': 'application/pdf'}, body: file}));
  if (uploaded.id !== reserved.id || uploaded.byte_count !== reserved.byte_count) throw new Error('O envio retornou um arquivo diferente.');
  return uploaded;
}

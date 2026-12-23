import { VerificationError } from './errorMapping.ts';
import type { VerificationErrorCode } from './types.ts';

const backendErrors: Readonly<Record<string, VerificationErrorCode>> = {
  SESSION_NOT_FOUND: 'INVALID_SESSION', SESSION_EXPIRED: 'SESSION_EXPIRED',
  INVALID_STATE: 'INVALID_STATE', INVALID_REQUEST: 'INVALID_REQUEST', INTERNAL_ERROR: 'SERVICE_UNAVAILABLE',
  QR_UNREADABLE: 'QR_UNREADABLE', LIVENESS_INSUFFICIENT_DATA: 'LIVENESS_INSUFFICIENT_DATA',
  FACE_NOT_DETECTED: 'FACE_NOT_DETECTED', MULTIPLE_FACES: 'MULTIPLE_FACES',
};

/** HTTP only. No session rules, retries, logging or persistence of request bodies. */
export class ApiClient {
  private readonly baseUrl: string;
  constructor(baseUrl = '/api/v1', private readonly timeoutMs = 15_000) {
    this.baseUrl = baseUrl.replace(/\/$/, '');
  }

  async request(path: string, method: 'GET' | 'POST', signal?: AbortSignal, body?: FormData): Promise<unknown> {
    if (signal?.aborted) throw new VerificationError('REQUEST_CANCELLED');
    const abort = new AbortController();
    let timedOut = false;
    const cancel = () => abort.abort();
    signal?.addEventListener('abort', cancel, { once: true });
    const timer = setTimeout(() => { timedOut = true; abort.abort(); }, this.timeoutMs);
    try {
      const response = await fetch(`${this.baseUrl}${path}`, {
        method, body, signal: abort.signal, cache: 'no-store', credentials: 'omit', redirect: 'error',
        headers: { Accept: 'application/json' }, // Browser sets multipart boundary for FormData.
      });
      // A broken body stream is a network failure, not malformed JSON.
      const content = await response.text();
      let payload: unknown;
      try { payload = JSON.parse(content); }
      catch {
        // Caddy may reject the request before FastAPI and return a plain 413 body.
        throw new VerificationError(response.status === 413 ? 'INVALID_REQUEST' : response.ok ? 'INVALID_RESPONSE' : 'SERVICE_UNAVAILABLE', response.status);
      }
      if (signal?.aborted || timedOut) throw new VerificationError(timedOut ? 'REQUEST_TIMEOUT' : 'REQUEST_CANCELLED');
      if (!response.ok) {
        const error = payload && typeof payload === 'object' && 'error' in payload ? payload.error : null;
        const code = error && typeof error === 'object' && 'code' in error && typeof error.code === 'string' ? error.code : '';
        throw new VerificationError(backendErrors[code] ?? (response.status === 422 ? 'INVALID_RESPONSE' : 'SERVICE_UNAVAILABLE'), response.status);
      }
      return payload;
    } catch (error) {
      if (timedOut) throw new VerificationError('REQUEST_TIMEOUT');
      if (signal?.aborted) throw new VerificationError('REQUEST_CANCELLED');
      if (error instanceof VerificationError) throw error;
      throw new VerificationError('NETWORK_ERROR');
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener('abort', cancel);
    }
  }
}

import { VerificationError } from './errorMapping.ts';
import { ApiClient } from './client.ts';
import { accepted, acceptedStatus, expectedStatus, finalResult, initialSession, invalid, readyFor, sessionState, stepResult } from './backendMapping.ts';
import type { BackendOperation } from './backendMapping.ts';
import { validateFrames, validateImage } from './validation.ts';
import type { FinalResult, VerificationApi, VerificationInput, VerificationResponse } from './types.ts';

export interface BackendOptions { baseUrl?: string; requestTimeoutMs?: number; demo?: boolean }
interface SessionRecord {
  snapshot: VerificationResponse;
  pending: boolean;
  operation?: BackendOperation;
  attempt?: { operation: BackendOperation; manualCode?: string };
}
const safeRejections: Record<BackendOperation, readonly string[]> = {
  ticket: ['QR_UNREADABLE', 'INVALID_REQUEST'], identity: ['QR_UNREADABLE', 'INVALID_REQUEST'],
  liveness: ['LIVENESS_INSUFFICIENT_DATA', 'INVALID_REQUEST'], face: ['FACE_NOT_DETECTED', 'MULTIPLE_FACES', 'INVALID_REQUEST'],
};
function uncertain(error: unknown): VerificationError {
  if (error instanceof VerificationError) return ['SESSION_EXPIRED', 'INVALID_SESSION', 'REQUEST_CANCELLED'].includes(error.code)
    ? error : new VerificationError(error.code, error.httpStatus, true);
  return new VerificationError('UNKNOWN_ERROR', undefined, true);
}

export class BackendVerificationApi implements VerificationApi {
  private readonly client: ApiClient;
  private readonly demo: boolean;
  private readonly sessions = new Map<string, SessionRecord>();
  constructor({ baseUrl, requestTimeoutMs = 15_000, demo = true }: BackendOptions = {}) {
    this.client = new ApiClient(baseUrl, requestTimeoutMs);
    this.demo = demo;
  }

  async createSession(signal?: AbortSignal): Promise<VerificationResponse> {
    let snapshot: VerificationResponse;
    try { snapshot = { ...initialSession(await this.client.request('/sessions', 'POST', signal)), demo: this.demo }; }
    catch (error) {
      // Without an ID there is no recovery endpoint. Require an explicit restart, never blind replay.
      if (error instanceof VerificationError && (['NETWORK_ERROR', 'REQUEST_TIMEOUT', 'INVALID_RESPONSE'].includes(error.code)
        || error.httpStatus !== undefined && error.httpStatus >= 500)) throw new VerificationError('SESSION_CREATION_UNCERTAIN', error.httpStatus);
      throw error;
    }
    if (this.sessions.has(snapshot.sessionId)) invalid();
    this.sessions.set(snapshot.sessionId, { snapshot, pending: false }); return structuredClone(snapshot);
  }
  private require(id: string): SessionRecord {
    const entry = this.sessions.get(id); if (!entry) throw new VerificationError('INVALID_SESSION');
    if (entry.pending) throw new VerificationError('DUPLICATE_REQUEST');
    return entry;
  }
  private live(entry: SessionRecord, signal?: AbortSignal) {
    if (signal?.aborted) throw new VerificationError('REQUEST_CANCELLED');
    if (this.sessions.get(entry.snapshot.sessionId) !== entry) throw new VerificationError('INVALID_SESSION');
  }
  private async read(entry: SessionRecord, signal?: AbortSignal) {
    const value = await this.client.request(`/sessions/${encodeURIComponent(entry.snapshot.sessionId)}`, 'GET', signal);
    this.live(entry, signal); return sessionState(value, entry.snapshot);
  }
  private form(operation: BackendOperation, input: VerificationInput) {
    const form = new FormData(); let manualCode: string | undefined;
    if (operation === 'ticket' && input.kind === 'manual-ticket') {
      manualCode = input.ticketCode.trim(); if (!manualCode) throw new VerificationError('INVALID_REQUEST');
      form.set('ticket_code', manualCode);
    } else if ((operation === 'ticket' || operation === 'identity') && input.kind === 'qr-image' || operation === 'face' && input.kind === 'face-image') {
      validateImage(input.image); form.set('image', input.image, input.image.type === 'image/png' ? 'capture.png' : 'capture.jpg');
    } else if (operation === 'liveness' && input.kind === 'liveness-frames') {
      validateFrames(input.frames);
      input.frames.forEach((image, index) => form.append('frames', image, `frame-${String(index).padStart(3, '0')}.jpg`));
    } else throw new VerificationError('INVALID_REQUEST');
    return { form, manualCode };
  }
  private async submit(id: string, operation: BackendOperation, input: VerificationInput, signal?: AbortSignal): Promise<VerificationResponse> {
    const entry = this.require(id);
    if (entry.attempt) throw new VerificationError('INVALID_STATE'); // Explicit reconciliation, never an implicit repost.
    if (entry.snapshot.sessionStatus !== 'ACTIVE' || entry.snapshot.backendStatus !== expectedStatus[operation]) throw new VerificationError('STEP_NOT_ALLOWED');
    const { form, manualCode } = this.form(operation, input);
    entry.pending = true; entry.operation = operation;
    try {
      const state = await this.read(entry, signal);
      if (state.status !== expectedStatus[operation]) throw new VerificationError('INVALID_STATE');
      if (entry.snapshot.expiresAt && Date.parse(entry.snapshot.expiresAt) <= Date.now()) throw new VerificationError('SESSION_EXPIRED', 410);
      entry.attempt = { operation, manualCode };
      const dto = await this.client.request(`/sessions/${encodeURIComponent(id)}/${operation}`, 'POST', signal, form);
      this.live(entry, signal);
      const next = stepResult(dto, entry.snapshot, operation, manualCode);
      entry.snapshot = next; entry.attempt = undefined; return structuredClone(next);
    } catch (error) {
      // Documented input/upload rejections authorize corrected fresh evidence, never an automatic repost.
      if (error instanceof VerificationError && (error.httpStatus === 422 && safeRejections[operation].includes(error.code)
        || error.httpStatus === 413 && error.code === 'INVALID_REQUEST')) entry.attempt = undefined;
      else if (entry.attempt) throw uncertain(error);
      throw error;
    } finally { entry.pending = false; }
  }
  verifyTicket(id: string, input: VerificationInput, signal?: AbortSignal) { return this.submit(id, 'ticket', input, signal); }
  verifyIdentity(id: string, input: VerificationInput, signal?: AbortSignal) { return this.submit(id, 'identity', input, signal); }
  verifyLiveness(id: string, input: VerificationInput, signal?: AbortSignal) { return this.submit(id, 'liveness', input, signal); }
  verifyFaceAndLiveness(id: string, input: VerificationInput, signal?: AbortSignal) { return this.submit(id, 'face', input, signal); }

  private async readResult(entry: SessionRecord, operation: BackendOperation, signal?: AbortSignal): Promise<FinalResult> {
    const dto = await this.client.request(`/sessions/${encodeURIComponent(entry.snapshot.sessionId)}/result`, 'GET', signal);
    this.live(entry, signal);
    const next = finalResult(dto, entry.snapshot, operation);
    entry.snapshot = next; entry.attempt = undefined;
    if (!next.finalDecision) return invalid();
    return structuredClone({ ...next, finalDecision: next.finalDecision });
  }
  async getSessionResult(id: string, signal?: AbortSignal): Promise<FinalResult> {
    const entry = this.require(id);
    if (entry.snapshot.finalDecision) return structuredClone({ ...entry.snapshot, finalDecision: entry.snapshot.finalDecision });
    if (!entry.attempt) throw new VerificationError('RESULT_NOT_READY');
    entry.pending = true;
    try { return await this.readResult(entry, entry.attempt.operation, signal); }
    catch (error) { throw entry.attempt ? uncertain(error) : error; }
    finally { entry.pending = false; }
  }
  async resumeSession(id: string, signal?: AbortSignal): Promise<VerificationResponse> {
    const entry = this.require(id); const op = entry.attempt?.operation ?? entry.operation;
    if (!op) throw new VerificationError('RESULT_NOT_READY');
    entry.pending = true;
    try {
      const state = await this.read(entry, signal);
      if (state.status === 'DONE' && entry.attempt) return await this.readResult(entry, op, signal);
      if (op !== 'face' && state.status === acceptedStatus[op] && entry.attempt) {
        const next = accepted(entry.snapshot, op); entry.snapshot = next; entry.attempt = undefined; return structuredClone(next);
      }
      if (state.status === expectedStatus[op]) {
        if (entry.attempt) throw new VerificationError('RESPONSE_PENDING');
        return structuredClone(readyFor(entry.snapshot, op));
      }
      throw new VerificationError('INVALID_STATE');
    } catch (error) { throw entry.attempt ? uncertain(error) : error; }
    finally { entry.pending = false; }
  }
  async cancelSession(id: string): Promise<void> {
    // No server cancellation endpoint. Abort HTTP in controller and release transient client references.
    const entry = this.sessions.get(id); if (entry) entry.attempt = undefined;
    this.sessions.delete(id);
  }
}

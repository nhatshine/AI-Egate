import { VerificationError } from './errorMapping.ts';
import type { BackendSessionStatus, VerificationErrorCode, VerificationResponse } from './types.ts';

export type BackendOperation = 'ticket' | 'identity' | 'liveness' | 'face';
export const expectedStatus: Record<BackendOperation, BackendSessionStatus> = { ticket: 'CREATED', identity: 'TICKET_OK', liveness: 'IDENTITY_OK', face: 'LIVENESS_OK' };
export const acceptedStatus: Record<Exclude<BackendOperation, 'face'>, BackendSessionStatus> = { ticket: 'TICKET_OK', identity: 'IDENTITY_OK', liveness: 'LIVENESS_OK' };
export const latencyNames = ['qr_ticket_ms', 'db_lookup_ms', 'qr_identity_ms', 'text_match_ms', 'liveness_ms', 'face_verify_ms', 'total_ms'] as const;
const failCodes = ['TICKET_NOT_FOUND', 'TICKET_TIME_INVALID', 'TICKET_INVALID_STATUS', 'ID_MISMATCH', 'NAME_MISMATCH', 'LIVENESS_FAIL', 'FACE_MISMATCH'] as const;
const allowedFailures: Record<BackendOperation, readonly string[]> = {
  ticket: failCodes.slice(0, 3), identity: ['ID_MISMATCH', 'NAME_MISMATCH'], liveness: ['LIVENESS_FAIL'], face: failCodes,
};
export function invalid(): never { throw new VerificationError('INVALID_RESPONSE'); }
export function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : invalid();
}
export function text(value: unknown): string { return typeof value === 'string' && value.trim().length > 0 ? value : invalid(); }
function date(value: unknown): string {
  const result = text(value);
  return /^\d{4}-\d{2}-\d{2}T/.test(result) && Number.isFinite(Date.parse(result)) ? result : invalid();
}
export function sessionState(value: unknown, previous?: VerificationResponse) {
  const dto = record(value); const id = text(dto.session_id); const createdAt = date(dto.created_at); const expiresAt = date(dto.expires_at);
  if (!['CREATED', 'TICKET_OK', 'IDENTITY_OK', 'LIVENESS_OK', 'DONE'].includes(String(dto.status)) || Date.parse(expiresAt) <= Date.parse(createdAt)
    || previous && (id !== previous.sessionId || createdAt !== previous.createdAt || expiresAt !== previous.expiresAt)) invalid();
  return { id, createdAt, expiresAt, status: dto.status as BackendSessionStatus };
}
export function initialSession(value: unknown): VerificationResponse {
  const state = sessionState(value); if (state.status !== 'CREATED') invalid();
  return { sessionId: state.id, source: 'backend', demo: true, backendStatus: 'CREATED', currentStep: 'ticket', sessionStatus: 'ACTIVE',
    ticketStatus: 'IDLE', identityStatus: 'IDLE', faceStatus: 'IDLE', livenessStatus: 'IDLE', finalDecision: null, errorCode: null,
    latency: [], createdAt: state.createdAt, expiresAt: state.expiresAt, allowedNext: null, retry: { allowed: false, target: null } };
}
export function readyFor(previous: VerificationResponse, op: BackendOperation): VerificationResponse {
  return { ...previous, currentStep: op === 'liveness' ? 'face' : op, finalDecision: null, errorCode: null,
    allowedNext: null, retry: { allowed: false, target: null } };
}
export function accepted(previous: VerificationResponse, op: Exclude<BackendOperation, 'face'>): VerificationResponse {
  return { ...readyFor(previous, op), backendStatus: acceptedStatus[op],
    ...(op === 'ticket' ? { ticketStatus: 'PASSED', allowedNext: 'identity' }
      : op === 'identity' ? { identityStatus: 'PASSED', allowedNext: 'face' } : { livenessStatus: 'PASSED', faceStatus: 'IDLE' }) };
}
export function finalResult(value: unknown, previous: VerificationResponse, op: BackendOperation): VerificationResponse {
  const dto = record(value);
  if (dto.session_id !== previous.sessionId || !['PASS', 'FAIL'].includes(String(dto.result))) invalid();
  const decision = dto.result as 'PASS' | 'FAIL';
  let code: VerificationErrorCode | null = null;
  if (decision === 'PASS') {
    if (op !== 'face' || dto.fail_code != null || dto.fail_message != null) invalid();
  } else {
    const found = failCodes.find((item) => item === dto.fail_code);
    if (!found || !allowedFailures[op].includes(found)) return invalid();
    code = found;
  }
  const rawLatency = record(dto.latency);
  const latency = latencyNames.map((name) => {
    const value = rawLatency[name];
    if (value !== null && (typeof value !== 'number' || !Number.isFinite(value) || value < 0)) invalid();
    return { name, valueMs: value as number | null };
  });
  return { ...previous, currentStep: 'result', backendStatus: 'DONE', sessionStatus: 'COMPLETED', finalDecision: decision, errorCode: code,
    failMessage: decision === 'FAIL' && dto.fail_message != null ? text(dto.fail_message) : undefined, latency, allowedNext: null, retry: { allowed: false, target: null },
    ticketStatus: code?.startsWith('TICKET_') ? 'FAILED' : decision === 'PASS' ? 'PASSED' : previous.ticketStatus,
    identityStatus: code === 'ID_MISMATCH' || code === 'NAME_MISMATCH' ? 'FAILED' : decision === 'PASS' ? 'PASSED' : previous.identityStatus,
    livenessStatus: code === 'LIVENESS_FAIL' ? 'FAILED' : decision === 'PASS' ? 'PASSED' : previous.livenessStatus,
    faceStatus: code === 'FACE_MISMATCH' ? 'FAILED' : decision === 'PASS' ? 'PASSED' : previous.faceStatus };
}
export function stepResult(value: unknown, previous: VerificationResponse, op: BackendOperation, manualCode?: string): VerificationResponse {
  const dto = record(value); if (dto.session_id !== previous.sessionId) invalid();
  if (dto.status === 'DONE') {
    if (op === 'ticket' && dto.ticket !== null) invalid();
    return finalResult(dto.result, previous, op);
  }
  if (op === 'face' || dto.status !== acceptedStatus[op] || dto.result !== null) return invalid();
  const next = accepted(previous, op);
  if (op === 'ticket') {
    const ticket = record(dto.ticket); const id = text(ticket.ticket_id);
    if (manualCode !== undefined && id !== manualCode) invalid();
    next.ticket = { ticketId: id, departureTime: date(ticket.departure_time) };
  }
  return next;
}

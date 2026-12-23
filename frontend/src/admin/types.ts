export type AdminOutcome = 'PASS' | 'FAIL' | 'PENDING' | 'ERROR';
export type DemoMode = 'normal' | 'empty' | 'error';
export type AdminStepStatus = 'PASSED' | 'FAILED' | 'PENDING' | 'ERROR' | 'IDLE';
export const adminLatencyKeys = ['qr_ticket_ms', 'db_lookup_ms', 'qr_identity_ms', 'text_match_ms', 'liveness_ms', 'face_verify_ms', 'total_ms'] as const;
export type AdminLatencyKey = typeof adminLatencyKeys[number];
export interface AdminSession {
  id: string; source: 'demo'; createdAt: string; kiosk: string; ticketCode: string;
  outcome: AdminOutcome; steps: Record<'ticket' | 'identity' | 'liveness' | 'face', AdminStepStatus>;
  issue: { code: string; message: string; category: 'business' | 'technical' } | null;
  latency: Record<AdminLatencyKey, number | null>;
}
/** Read boundary only; a real implementation requires a separately agreed Backend contract. */
export interface AdminReadApi {
  listSessions(signal?: AbortSignal): Promise<readonly AdminSession[]>;
  getSession(id: string, signal?: AbortSignal): Promise<AdminSession | null>;
}
export interface AdminFilters { query: string; outcome: 'ALL' | AdminOutcome; from: string; to: string }

import type { AdminLatencyKey } from './types.ts';

/** View of a final Admin log only. No lifecycle, kiosk, face or liveness status is provided. */
export interface AdminLog {
  id: string;
  outcome: 'PASS' | 'FAIL';
  createdAt: string;
  ticketCode: string | null;
  idNumberMasked: string | null;
  issue: { code: string; message: string } | null;
  latency: Partial<Record<AdminLatencyKey, number>>;
}
export interface AdminMetricStats { count: number; medianMs: number | null; p95Ms: number | null }
export interface AdminMetricsSnapshot {
  total: number; pass: number; fail: number;
  latency: Partial<Record<AdminLatencyKey, AdminMetricStats>>;
}
export interface AdminSnapshot { rows: readonly AdminLog[]; metrics: AdminMetricsSnapshot | null }
export type AdminFixtureMode = 'mixed' | 'pass' | 'fail' | 'empty' | '401' | '404' | '422' | '429' | '500' | '503' | 'network' | 'timeout';
export interface AdminReadIssue {
  kind: 'unauthorized' | 'routing' | 'invalid-request' | 'rate-limit' | 'service' | 'network' | 'timeout';
  title: string; message: string; canRetry: boolean; retryAfterSeconds: number | null;
}
export interface AdminFixtureSource { load(signal?: AbortSignal): Promise<AdminSnapshot> }

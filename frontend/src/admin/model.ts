import type { AdminFilters, AdminOutcome, AdminSession, AdminStepStatus } from './types.ts';
export const emptyFilters: AdminFilters = { query: '', outcome: 'ALL', from: '', to: '' };
export const outcomeLabels: Record<AdminOutcome, string> = { PASS: 'PASS', FAIL: 'FAIL', PENDING: 'Đang xử lý', ERROR: 'Lỗi kỹ thuật' };
const normalize = (value: string) => value.normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/gi, 'd').toLowerCase().trim();
function validDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const time = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value;
}
export function dateRangeError(from: string, to: string): string | null {
  if (from && !validDate(from) || to && !validDate(to)) return 'Vui lòng chọn ngày hợp lệ.';
  return from && to && from > to ? 'Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.' : null;
}
export function filterSessions(rows: readonly AdminSession[], filters: AdminFilters): AdminSession[] {
  if (dateRangeError(filters.from, filters.to)) return [];
  const query = normalize(filters.query);
  return rows.filter((s) => (filters.outcome === 'ALL' || s.outcome === filters.outcome)
    && (!filters.from || s.createdAt.slice(0, 10) >= filters.from) && (!filters.to || s.createdAt.slice(0, 10) <= filters.to)
    && (!query || normalize([s.id, s.kiosk, s.ticketCode, s.issue?.code ?? '', s.issue?.message ?? '', outcomeLabels[s.outcome]].join(' ')).includes(query)))
    .sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt));
}
export function summarizeSessions(rows: readonly AdminSession[]) {
  const pass = rows.filter((s) => s.outcome === 'PASS').length;
  const fail = rows.filter((s) => s.outcome === 'FAIL').length;
  const pending = rows.filter((s) => s.outcome === 'PENDING').length;
  const error = rows.filter((s) => s.outcome === 'ERROR').length;
  return { total: rows.length, pass, fail, pending, error, passRate: pass + fail > 0 ? pass * 100 / (pass + fail) : null };
}
export function hourlyBuckets(rows: readonly AdminSession[]) {
  const buckets = new Map<string, { hour: string; pass: number; fail: number; pending: number; error: number }>();
  for (const row of rows) {
    const hour = `${row.createdAt.slice(11, 13)}:00`;
    const item = buckets.get(hour) ?? { hour, pass: 0, fail: 0, pending: 0, error: 0 };
    item[row.outcome.toLowerCase() as 'pass' | 'fail' | 'pending' | 'error']++;
    buckets.set(hour, item);
  }
  return [...buckets.values()].sort((a, b) => a.hour.localeCompare(b.hour));
}
export function paginate<T>(rows: readonly T[], requested: number, pageSize = 8) {
  const size = Number.isFinite(pageSize) && pageSize >= 1 ? Math.floor(pageSize) : 8;
  const pageCount = Math.max(1, Math.ceil(rows.length / size));
  const page = Math.min(pageCount, Math.max(1, Number.isFinite(requested) ? Math.floor(requested) : 1));
  return { items: rows.slice((page - 1) * size, page * size), page, pageCount, total: rows.length,
    start: rows.length ? (page - 1) * size + 1 : 0, end: Math.min(page * size, rows.length) };
}
export const displayDateTime = (iso: string) => new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short', timeStyle: 'short' }).format(new Date(iso));
export const displayTime = (iso: string) => new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', hour: '2-digit', minute: '2-digit' }).format(new Date(iso));
export function faceProgressStatus(session: AdminSession): AdminStepStatus {
  const states = [session.steps.liveness, session.steps.face];
  if (states.includes('ERROR')) return 'ERROR';
  if (states.includes('FAILED')) return 'FAILED';
  if (states.every((s) => s === 'PASSED')) return 'PASSED';
  return states.every((s) => s === 'IDLE') ? 'IDLE' : 'PENDING';
}

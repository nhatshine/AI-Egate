import { isVerificationErrorCode, VerificationError } from '../api/errorMapping.ts';
import { dateRangeError } from './model.ts';
import { adminLatencyKeys } from './types.ts';
import type { AdminFilters } from './types.ts';
import type { AdminLog, AdminMetricsSnapshot, AdminReadIssue } from './contractTypes.ts';

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('ADMIN_INVALID_RESPONSE');
  return value as Record<string, unknown>;
}
function text(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) throw new Error('ADMIN_INVALID_RESPONSE');
  return value;
}
function optionalText(value: unknown): string | null { return value === undefined || value === null ? null : text(value); }
function measurement(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) throw new Error('ADMIN_INVALID_RESPONSE');
  return value;
}
function count(value: unknown): number {
  const number = measurement(value);
  if (!Number.isSafeInteger(number)) throw new Error('ADMIN_INVALID_RESPONSE');
  return number;
}
const businessCodes = new Set(['TICKET_NOT_FOUND', 'TICKET_TIME_INVALID', 'TICKET_INVALID_STATUS', 'ID_MISMATCH', 'NAME_MISMATCH', 'LIVENESS_FAIL', 'FACE_MISMATCH']);
function timestamp(value: unknown) {
  const raw = text(value);
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-]\d{2}:\d{2})?$/.exec(raw);
  if (!match || dateRangeError(raw.slice(0, 10), '') || +match[4] > 23 || +match[5] > 59 || +match[6] > 59) throw new Error('ADMIN_INVALID_RESPONSE');
  const hasOffset = !!match[7];
  if (hasOffset && !Number.isFinite(Date.parse(raw))) throw new Error('ADMIN_INVALID_RESPONSE');
  return { raw, hasOffset };
}
export function adminCalendarDate(value: string): string | null {
  if (!timestamp(value).hasOffset) return null;
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(value));
  const part = (type: string) => parts.find((p) => p.type === type)!.value;
  return `${part('year')}-${part('month')}-${part('day')}`;
}
export function formatAdminTimestamp(value: string): string {
  if (!timestamp(value).hasOffset) return `${value} · Chưa rõ múi giờ`;
  return `${new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', dateStyle: 'short', timeStyle: 'medium' }).format(new Date(value))} (+07:00)`;
}
export function mapAdminSessions(value: unknown): AdminLog[] {
  const body = object(value);
  if (!Array.isArray(body.items)) throw new Error('ADMIN_INVALID_RESPONSE');
  const seen = new Set<string>();
  return body.items.map((item) => {
    const row = object(item); const id = text(row.session_id);
    if (seen.has(id) || row.result !== 'PASS' && row.result !== 'FAIL') throw new Error('ADMIN_INVALID_RESPONSE');
    seen.add(id);
    const failCode = optionalText(row.fail_reason);
    const rawLatency = row.latency === undefined ? {} : object(row.latency);
    // Validate the open map; unknown keys are not displayed, never folded into total_ms.
    Object.values(rawLatency).forEach(measurement);
    const latency: AdminLog['latency'] = {};
    for (const key of adminLatencyKeys) if (Object.hasOwn(rawLatency, key)) latency[key] = measurement(rawLatency[key]);
    const masked = optionalText(row.id_number_masked);
    return { id, outcome: row.result, createdAt: timestamp(row.created_at).raw, ticketCode: optionalText(row.ticket_id),
      idNumberMasked: masked === null ? null : /^\*{4}\d{4}$/.test(masked) ? masked : 'Đã che',
      issue: row.result === 'FAIL' && failCode ? { code: failCode,
        message: businessCodes.has(failCode) && isVerificationErrorCode(failCode) ? new VerificationError(failCode).message : 'Mã lý do chưa có mô tả trong giao diện.' } : null,
      latency };
  });
}
export function mapAdminMetrics(value: unknown): AdminMetricsSnapshot {
  const body = object(value);
  const total = count(body.total_sessions); const pass = count(body.pass_count); const fail = count(body.fail_count);
  if (pass + fail !== total) throw new Error('ADMIN_INVALID_RESPONSE');
  const rawLatency = object(body.latency); const latency: AdminMetricsSnapshot['latency'] = {};
  for (const key of adminLatencyKeys) {
    if (!Object.hasOwn(rawLatency, key)) continue;
    const stats = object(rawLatency[key]); const samples = count(stats.count);
    if (samples > total) throw new Error('ADMIN_INVALID_RESPONSE');
    latency[key] = { count: samples, medianMs: stats.median_ms == null ? null : measurement(stats.median_ms), p95Ms: stats.p95_ms == null ? null : measurement(stats.p95_ms) };
  }
  return { total, pass, fail, latency };
}
const normalize = (value: string) => value.normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/gi, 'd').toLowerCase().trim();
export function filterAdminLogs(rows: readonly AdminLog[], filters: AdminFilters): AdminLog[] {
  if (dateRangeError(filters.from, filters.to)) return [];
  const query = normalize(filters.query);
  const filtered = rows.filter((row) => {
    const day = adminCalendarDate(row.createdAt);
    return (filters.outcome === 'ALL' || row.outcome === filters.outcome)
      && (!(filters.from || filters.to) || day !== null && (!filters.from || day >= filters.from) && (!filters.to || day <= filters.to))
      && (!query || normalize([row.id, row.ticketCode ?? '', row.idNumberMasked ?? '', row.outcome, row.issue?.code ?? '', row.issue?.message ?? ''].join(' ')).includes(query));
  });
  // Retain source order if any row lacks timezone; never invent an instant to sort by.
  return rows.every((row) => adminCalendarDate(row.createdAt) !== null)
    ? filtered.sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt) || b.id.localeCompare(a.id)) : filtered;
}
export function mapAdminReadError(status: number | null, _body: unknown, retryAfter?: string): AdminReadIssue {
  const seconds = retryAfter && /^\d+$/.test(retryAfter) && Number.isSafeInteger(Number(retryAfter)) && Number(retryAfter) >= 1 ? Number(retryAfter) : null;
  if (status === 401) return { kind: 'unauthorized', title: 'Chưa được cấp quyền quản trị', message: 'Dừng tải dữ liệu. Nhờ người vận hành kiểm tra kênh truy cập; không nhập token vào giao diện.', canRetry: false, retryAfterSeconds: null };
  if (status === 404) return { kind: 'routing', title: 'Đường dẫn quản trị đang bị chặn hoặc chưa có', message: 'Caddy hiện chặn Admin API. Phản hồi không nhất thiết là JSON; 404 không chứng minh token sai.', canRetry: false, retryAfterSeconds: null };
  if (status === 422) return { kind: 'invalid-request', title: 'Yêu cầu chưa hợp lệ', message: 'Kiểm tra tham số limit (1–200). Không gửi lại cùng input chưa được sửa.', canRetry: false, retryAfterSeconds: null };
  if (status === 429) return { kind: 'rate-limit', title: 'Đã vượt giới hạn lượt đọc', message: seconds ? `Chờ ít nhất ${seconds} giây theo Retry-After trước khi tải lại.` : 'Chưa đọc được Retry-After hợp lệ. Nhờ người vận hành kiểm tra trước khi thử lại.', canRetry: seconds !== null, retryAfterSeconds: seconds };
  if (status === null) return { kind: 'network', title: 'Chưa kết nối được nguồn quản trị', message: 'Lỗi mạng hoặc TLS không có phản hồi HTTP. Đây không phải kết quả FAIL của hành khách.', canRetry: true, retryAfterSeconds: null };
  return { kind: 'service', title: 'Nguồn quản trị chưa sẵn sàng', message: 'Lỗi kỹ thuật khi đọc dữ liệu. Không tăng số phiên FAIL, không thay thế bằng dữ liệu giả.', canRetry: true, retryAfterSeconds: null };
}

import { mapAdminMetrics, mapAdminReadError, mapAdminSessions } from './contractMapping.ts';
import type { AdminFixtureSource } from './contractTypes.ts';
import { AdminReadError } from './readError.ts';
import { defaultAdminReadScheduler, readAdminWithDeadline } from './readDeadline.ts';

const sessionsPath = '/api/v1/admin/sessions';
const metricsPath = '/api/v1/admin/metrics';

/** Retry-After accepts delta seconds or an HTTP date. Invalid/missing values fail closed. */
function retrySeconds(raw: string | null, now: number): string | undefined {
  if (!raw) return undefined;
  const value = raw.trim();
  if (/^\d+$/.test(value)) return Number.isSafeInteger(Number(value)) && Number(value) <= Math.floor((8_640_000_000_000_000 - now) / 1000) ? String(Math.max(1, Number(value))) : undefined;
  if (!/^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} GMT$/.test(value)) return undefined;
  const at = Date.parse(value);
  return Number.isFinite(at) ? String(Math.max(1, Math.ceil((at - now) / 1000))) : undefined;
}

/** Separate live read source; no credential management, fixture fallback or mutation. */
export function createAdminHttpSource(fetcher: typeof fetch = globalThis.fetch.bind(globalThis), scheduler = defaultAdminReadScheduler, now = Date.now): AdminFixtureSource {
  async function read<T>(path: typeof sessionsPath | typeof metricsPath, map: (value: unknown) => T, signal: AbortSignal): Promise<T> {
    let response: Response;
    try {
      response = await fetcher(path, { method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', mode: 'same-origin', signal, headers: { Accept: 'application/json' } });
    } catch (error) {
      if (signal.aborted) throw error;
      throw new AdminReadError(mapAdminReadError(null, null));
    }
    if (!response.ok) {
      // Do not parse/display upstream error bodies (Caddy may return plain text).
      // Cancel without waiting for the error body, and never follow redirects.
      void response.body?.cancel().catch(() => {});
      const status = response.status;
      if (status === 401) throw new AdminReadError({ ...mapAdminReadError(401, null), message: 'Đã dừng tự làm mới. Xác thực lại bằng Basic Auth của trình duyệt rồi mở lại trang; không nhập token vào giao diện.' });
      if (status === 422) throw new AdminReadError({ ...mapAdminReadError(422, null), message: 'Gateway đã cố định tham số truy vấn. Kiểm tra contract và cấu hình trước khi mở lại trang.' });
      if (status >= 400 && status < 500 && ![404, 422, 429].includes(status)) throw new AdminReadError({ kind: 'invalid-request', title: 'Gateway từ chối lượt đọc', message: 'Kiểm tra quyền và cấu hình Gateway trước khi mở lại trang.', canRetry: false, retryAfterSeconds: null });
      throw new AdminReadError(mapAdminReadError(status, null, retrySeconds(response.headers.get('Retry-After'), now())));
    }
    // Keep the PR #186 deadline active through body consumption and schema mapping.
    let body: string;
    try { body = await response.text(); }
    catch (error) { if (signal.aborted) throw error; throw new AdminReadError(mapAdminReadError(null, null)); }
    if (signal.aborted) throw new DOMException('Read cancelled', 'AbortError');
    return map(JSON.parse(body));
  }
  return { async load(parent) {
    const group = new AbortController();
    const cancel = () => group.abort();
    if (parent?.aborted) cancel(); else parent?.addEventListener('abort', cancel, { once: true });
    try {
      const [rows, metrics] = await Promise.allSettled([
        readAdminWithDeadline((signal) => read(sessionsPath, mapAdminSessions, signal), group.signal, scheduler),
        readAdminWithDeadline((signal) => read(metricsPath, mapAdminMetrics, signal), group.signal, scheduler),
      ]);
      if (group.signal.aborted) throw new DOMException('Read cancelled', 'AbortError');
      // A round can have two different HTTP errors. Auth/fail-closed must win;
      // otherwise honor the longest observed rate-limit before any retry.
      const errors = [rows, metrics].flatMap((result) => result.status === 'rejected' ? [result.reason as unknown] : []);
      const issues = errors.filter((error): error is AdminReadError => error instanceof AdminReadError);
      const terminal = issues.find((error) => error.issue.kind === 'unauthorized') ?? issues.find((error) => !error.issue.canRetry);
      if (terminal) throw terminal;
      const limited = issues.filter((error) => error.issue.kind === 'rate-limit').sort((a, b) => (b.issue.retryAfterSeconds ?? 0) - (a.issue.retryAfterSeconds ?? 0))[0];
      if (limited) throw limited;
      if (rows.status === 'rejected') throw rows.reason;
      if (metrics.status === 'rejected') throw metrics.reason;
      return { rows: rows.value.slice(0, 50), metrics: metrics.value };
    } catch (error) { cancel(); throw error; }
    finally { parent?.removeEventListener('abort', cancel); }
  } };
}

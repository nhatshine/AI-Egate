import { AdminReadError } from './readError.ts';

export const ADMIN_READ_TIMEOUT_MS = 10_000;
export interface AdminReadScheduler { schedule(run: () => void, delayMs: number): () => void }
export const defaultAdminReadScheduler: AdminReadScheduler = {
  schedule: (run, ms) => { const timer = setTimeout(run, ms); return () => clearTimeout(timer); },
};
/** One deadline per resource read, not a shared timeout for sessions + metrics. */
export function readAdminWithDeadline<T>(read: (signal: AbortSignal) => Promise<T>, parent?: AbortSignal, scheduler = defaultAdminReadScheduler): Promise<T> {
  return new Promise((resolve, reject) => {
    const request = new AbortController(); let done = false; let cancelTimer = () => {};
    const finish = (complete: () => void) => {
      if (done) return;
      done = true; cancelTimer(); parent?.removeEventListener('abort', cancelled); complete();
    };
    const cancelled = () => finish(() => { request.abort(); reject(new DOMException('Read cancelled', 'AbortError')); });
    if (parent?.aborted) { cancelled(); return; }
    parent?.addEventListener('abort', cancelled, { once: true });
    cancelTimer = scheduler.schedule(() => finish(() => {
      request.abort();
      reject(new AdminReadError({ kind: 'timeout', title: 'Đọc dữ liệu quá 10 giây',
        message: 'Lượt đọc đã được hủy. Giao diện sẽ thử lại theo lịch; đây không phải kết quả FAIL của hành khách.', canRetry: true, retryAfterSeconds: null }));
    }), ADMIN_READ_TIMEOUT_MS);
    try { void read(request.signal).then((value) => finish(() => resolve(value)), (error: unknown) => finish(() => reject(error))); }
    catch (error) { finish(() => reject(error)); }
  });
}

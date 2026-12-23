import mixed from './fixtures/admin-sessions-mixed.json' with { type: 'json' };
import pass from './fixtures/admin-sessions-pass.json' with { type: 'json' };
import fail from './fixtures/admin-sessions-fail.json' with { type: 'json' };
import empty from './fixtures/admin-sessions-empty.json' with { type: 'json' };
import metrics from './fixtures/admin-metrics.json' with { type: 'json' };
import emptyMetrics from './fixtures/admin-metrics-empty.json' with { type: 'json' };
import error401 from './fixtures/error-401.json' with { type: 'json' };
import error422 from './fixtures/error-422.json' with { type: 'json' };
import error429 from './fixtures/error-429.json' with { type: 'json' };
import error500 from './fixtures/error-500.json' with { type: 'json' };
import error503 from './fixtures/error-503-db.json' with { type: 'json' };
import { mapAdminMetrics, mapAdminReadError, mapAdminSessions } from './contractMapping.ts';
import type { AdminFixtureMode, AdminFixtureSource } from './contractTypes.ts';
import { AdminReadError } from './readError.ts';
import { defaultAdminReadScheduler, readAdminWithDeadline } from './readDeadline.ts';
import type { AdminReadScheduler } from './readDeadline.ts';

// Compatibility export for existing fixture consumers; future adapters share the same read error.
export { AdminReadError as AdminFixtureError } from './readError.ts';
const errorBodies = { '401': error401, '404': 'Not Found', '422': error422, '429': error429, '500': error500, '503': error503 };
function fixtureRead<T>(value: () => T, delayMs: number, signal: AbortSignal, scheduler: AdminReadScheduler): Promise<T> {
  return new Promise((resolve, reject) => {
    let cancelTimer = () => {};
    const cancelled = () => { cancelTimer(); signal.removeEventListener('abort', cancelled); reject(new DOMException('Read cancelled', 'AbortError')); };
    if (signal.aborted) { cancelled(); return; }
    signal.addEventListener('abort', cancelled, { once: true });
    cancelTimer = scheduler.schedule(() => {
      signal.removeEventListener('abort', cancelled);
      if (signal.aborted) { cancelled(); return; }
      try { resolve(value()); } catch (error) { reject(error); }
    }, delayMs);
  });
}
/** Two offline resource reads, each with the agreed 10s deadline. No Admin HTTP. */
export function createAdminFixtureSource(mode: AdminFixtureMode = 'mixed', delayMs = 180, limit = 50, scheduler = defaultAdminReadScheduler): AdminFixtureSource {
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 200) throw new Error('ADMIN_INVALID_LIMIT');
  const checkError = () => {
    if (mode === 'network') throw new AdminReadError(mapAdminReadError(null, null));
    if (Object.hasOwn(errorBodies, mode)) {
      // 3s is a UI fixture header, not a fixed Backend Retry-After value.
      throw new AdminReadError(mapAdminReadError(Number(mode), errorBodies[mode as keyof typeof errorBodies], mode === '429' ? '3' : undefined));
    }
  };
  return { load: async (signal) => {
    const group = new AbortController(); const cancel = () => group.abort();
    if (signal?.aborted) cancel(); else signal?.addEventListener('abort', cancel, { once: true });
    try {
      const [rows, summary] = await Promise.all([
        readAdminWithDeadline((readSignal) => fixtureRead(() => {
          checkError(); const body = mode === 'pass' ? pass : mode === 'fail' ? fail : mode === 'empty' ? empty : mixed;
          return mapAdminSessions(structuredClone(body)).slice(0, limit);
        }, mode === 'timeout' ? 12_000 : delayMs, readSignal, scheduler), group.signal, scheduler),
        readAdminWithDeadline((readSignal) => fixtureRead(() => {
          checkError(); return mode === 'mixed' || mode === 'timeout' ? mapAdminMetrics(structuredClone(metrics)) : mode === 'empty' ? mapAdminMetrics(structuredClone(emptyMetrics)) : null;
        }, delayMs, readSignal, scheduler), group.signal, scheduler),
      ]);
      return { rows, metrics: summary };
    } catch (error) { cancel(); throw error; }
    finally { signal?.removeEventListener('abort', cancel); }
  } };
}

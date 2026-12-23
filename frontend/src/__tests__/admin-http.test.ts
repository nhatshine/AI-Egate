import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createAdminHttpSource } from '../admin/httpSource.ts';
import { AdminReadError } from '../admin/readError.ts';
import { formatAdminTimestamp } from '../admin/contractMapping.ts';
import { AdminRefreshController } from '../admin/AdminRefreshController.ts';

const fixture = (name: string) => JSON.parse(readFileSync(new URL(`../../docs/contracts/admin-2026-11-29/EXAMPLES/${name}.json`, import.meta.url), 'utf8'));
const isSessions = (input: RequestInfo | URL) => String(input).endsWith('/sessions');
const response = (input: RequestInfo | URL) => Response.json(fixture(isSessions(input) ? 'admin-sessions-mixed' : 'admin-metrics'));
const flush = () => new Promise<void>((resolve) => setImmediate(resolve));
function clock() {
  let now = 0; let id = 0; let hidden = false;
  const timers = new Map<number, { at: number; run: () => void }>(); const listeners = new Set<() => void>();
  const setTimer = (run: () => void, ms: number) => { const key = ++id; timers.set(key, { at: now + ms, run }); return key; };
  return { now: () => now, hidden: () => hidden, setTimer, clearTimer: (id: number) => { timers.delete(id); },
    subscribeVisibility(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
    visibility(value: boolean) { hidden = value; for (const fn of listeners) fn(); },
    schedule(run: () => void, ms: number) { const key = setTimer(run, ms); return () => { timers.delete(key); }; },
    advance(ms: number) { now += ms; for (const [key, item] of [...timers]) if (timers.has(key) && item.at <= now) { timers.delete(key); item.run(); } }, pending: () => timers.size,
  };
}
function issue(kind: string, canRetry: boolean, seconds?: number) {
  return (error: unknown) => { assert.ok(error instanceof AdminReadError); assert.equal(error.issue.kind, kind); assert.equal(error.issue.canRetry, canRetry); if (seconds !== undefined) assert.equal(error.issue.retryAfterSeconds, seconds); return true; };
}

test('HTTP sends only exact relative GETs with browser credentials and no token', async () => {
  const paths: string[] = [];
  const source = createAdminHttpSource(async (input, init) => {
    paths.push(String(input)); assert.equal(init?.method, 'GET'); assert.equal(init?.credentials, 'same-origin'); assert.equal(init?.mode, 'same-origin'); assert.equal(init?.redirect, 'error'); assert.equal(init?.cache, 'no-store'); assert.equal(init?.body, undefined);
    assert.deepEqual([...new Headers(init?.headers)], [['accept', 'application/json']]); assert.ok(init?.signal); return response(input);
  });
  const snapshot = await source.load(); assert.deepEqual(paths, ['/api/v1/admin/sessions', '/api/v1/admin/metrics']);
  assert.equal(snapshot.rows[0].outcome, 'FAIL'); assert.equal(snapshot.metrics!.total, 2);
});
test('HTTP preserves backend order, cap 50 and independent metrics; timezone follows contract', async () => {
  const body = fixture('admin-sessions-mixed'); body.items = Array.from({ length: 60 }, (_, i) => ({ ...body.items[0], session_id: `s-${i}`, created_at: i ? '2026-11-29T02:00:00Z' : '2026-11-29T02:00:00' }));
  const snapshot = await createAdminHttpSource(async (input) => Response.json(isSessions(input) ? body : fixture('admin-metrics'))).load();
  assert.equal(snapshot.rows.length, 50); assert.equal(snapshot.rows[49].id, 's-49'); assert.equal(snapshot.metrics!.total, 2);
  assert.match(formatAdminTimestamp(snapshot.rows[0].createdAt), /^2026-11-29T02:00:00 · Chưa rõ múi giờ$/);
  assert.match(formatAdminTimestamp(snapshot.rows[1].createdAt), /09:00:00.*\(\+07:00\)/);
});
for (const [status, kind, retry] of [[401, 'unauthorized', false], [404, 'routing', false], [405, 'invalid-request', false], [422, 'invalid-request', false], [500, 'service', true], [503, 'service', true]] as const) {
  test(`HTTP ${status} non-JSON is a technical issue, never a FAIL row`, async () => {
    await assert.rejects(createAdminHttpSource(async (input) => isSessions(input) ? new Response('private error text', { status }) : response(input)).load(), issue(kind, retry));
  });
}
test('Retry-After supports delta, HTTP date and zero; missing or invalid stops', async () => {
  const now = Date.parse('2026-11-29T02:00:00Z');
  for (const [header, seconds] of [['30', 30], ['Sun, 29 Nov 2026 02:01:00 GMT', 60], ['0', 1], ['invalid', undefined], [null, undefined]] as const) {
    const source = createAdminHttpSource(async (input) => isSessions(input) ? new Response('', { status: 429, headers: header === null ? {} : { 'Retry-After': header } }) : response(input), undefined, () => now);
    await assert.rejects(source.load(), issue('rate-limit', seconds !== undefined, seconds));
  }
});
test('network error or malformed response has no fixture fallback', async () => {
  await assert.rejects(createAdminHttpSource(async () => { throw new TypeError('network'); }).load(), issue('network', true));
  await assert.rejects(createAdminHttpSource(async () => new Response('<html>wrong page</html>')).load(), SyntaxError);
  await assert.rejects(createAdminHttpSource(async () => Response.json({ items: [] })).load(), /ADMIN_INVALID_RESPONSE/);
});
test('independent deadlines include stalled response bodies', async () => {
  const env = clock(); const signals: AbortSignal[] = [];
  const source = createAdminHttpSource(async (_input, init) => { signals.push(init!.signal!); return new Response(new ReadableStream({ start(controller) { init!.signal!.addEventListener('abort', () => controller.error(new DOMException('cancelled', 'AbortError')), { once: true }); } })); }, env);
  const promise = source.load(); const rejected = assert.rejects(promise, issue('timeout', true)); await flush();
  env.advance(9999); assert.ok(signals.every((signal) => !signal.aborted)); env.advance(1); await rejected;
  assert.equal(signals.length, 2); assert.ok(signals.every((signal) => signal.aborted)); assert.equal(env.pending(), 0);
});
test('parent abort cancels both reads; pre-abort starts no fetch', async () => {
  const env = clock(); const signals: AbortSignal[] = [];
  const source = createAdminHttpSource((_input, init) => { signals.push(init!.signal!); return new Promise(() => {}); }, env);
  const abort = new AbortController(); const read = source.load(abort.signal); abort.abort(); await assert.rejects(read, { name: 'AbortError' });
  assert.equal(signals.length, 2); assert.ok(signals.every((signal) => signal.aborted)); await assert.rejects(source.load(abort.signal), { name: 'AbortError' }); assert.equal(signals.length, 2); assert.equal(env.pending(), 0);
});
test('HTTP + controller: 15s polling, hidden abort, visible refresh, stale on 503, 401 stops', async () => {
  const env = clock(); let state = 'ok'; let calls = 0; const slow: AbortSignal[] = [];
  const source = createAdminHttpSource(async (input, init) => { calls++; if (state === 'slow') { slow.push(init!.signal!); return new Promise(() => {}); } if (state === '503' || state === '401') return new Response('', { status: +state }); return response(input); }, env);
  const controller = new AdminRefreshController(source, env); controller.start(); await flush(); assert.equal(calls, 2);
  env.advance(14999); assert.equal(calls, 2); state = 'slow'; env.advance(1); assert.equal(calls, 4); controller.refresh(); assert.equal(calls, 4);
  env.visibility(true); await flush(); assert.ok(slow.every((s) => s.aborted)); env.advance(60000); assert.equal(calls, 4);
  state = '503'; env.visibility(false); await flush(); assert.equal(calls, 6); assert.equal(controller.getSnapshot().stale, true); assert.equal(controller.getSnapshot().data!.metrics!.total, 2);
  state = '401'; env.advance(15000); await flush(); assert.equal(controller.getSnapshot().automatic, 'stopped'); env.visibility(true); env.visibility(false); env.advance(60000); assert.equal(calls, 8); controller.stop(); assert.equal(env.pending(), 0);
});
test('HTTP + controller respects Retry-After across hide/show and manual refresh', async () => {
  const env = clock(); let calls = 0; const source = createAdminHttpSource(async () => { calls++; return new Response('', { status: 429, headers: { 'Retry-After': '30' } }); }, env, env.now);
  const controller = new AdminRefreshController(source, env); controller.start(); await flush(); env.advance(15000); controller.refresh(); env.visibility(true); env.visibility(false); await flush(); assert.equal(calls, 2); env.advance(14999); assert.equal(calls, 2); env.advance(1); await flush(); assert.equal(calls, 4); controller.stop();
});

test('Concurrent errors prioritize auth and the longest observed Retry-After', async () => {
  const source = createAdminHttpSource(async (input) => new Response('', { status: 429, headers: { 'Retry-After': isSessions(input) ? '15' : '60' } }));
  await assert.rejects(source.load(), issue('rate-limit', true, 60));
  const auth = createAdminHttpSource(async (input) => new Response('', { status: isSessions(input) ? 503 : 401 }));
  await assert.rejects(auth.load(), issue('unauthorized', false));
});

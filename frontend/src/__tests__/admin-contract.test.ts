import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const mapping = await import('../admin/contractMapping.ts');
const fixture = (name: string) => JSON.parse(readFileSync(new URL(`../../docs/contracts/admin-2026-11-29/EXAMPLES/${name}.json`, import.meta.url), 'utf8'));
const ready = () => assert.ok(mapping, 'Admin contract mapper must exist');
const source = await import('../admin/fixtureSource.ts');

test('Admin maps final log items without inventing steps, kiosk or technical sessions', () => {
  ready(); const rows = mapping.mapAdminSessions(fixture('admin-sessions-mixed'));
  assert.equal(rows.length, 2); assert.equal(rows[0].id, 'synthetic-admin-fail-002');
  assert.equal(rows[0].outcome, 'FAIL'); assert.equal(rows[0].issue!.code, 'ID_MISMATCH');
  assert.equal(rows[0].issue!.message, 'Số định danh không khớp');
  assert.equal(rows[0].idNumberMasked, '****0002');
  assert.equal(rows[0].latency.liveness_ms, undefined); assert.equal(rows[0].latency.total_ms, 60);
  assert.equal('steps' in rows[0], false); assert.equal('kiosk' in rows[0], false);
  assert.equal(rows[1].outcome, 'PASS'); assert.equal(rows[1].issue, null);
  assert.deepEqual(mapping.mapAdminSessions(fixture('admin-sessions-empty')), []);
});

test('Admin preserves zero/missing latency, null ticket and future fail codes without guessing', () => {
  ready(); const body = fixture('admin-sessions-fail');
  Object.assign(body.items[0], { ticket_id: null, id_number_masked: null, fail_reason: 'FUTURE_RULE' });
  body.items[0].latency = { total_ms: 0, future_module_ms: 15 };
  const row = mapping.mapAdminSessions(body)[0];
  assert.equal(row.ticketCode, null); assert.equal(row.idNumberMasked, null);
  assert.equal(row.latency.total_ms, 0); assert.equal(row.latency.qr_ticket_ms, undefined);
  assert.equal(row.issue!.code, 'FUTURE_RULE'); assert.match(row.issue!.message, /chưa có mô tả/i);
  assert.deepEqual(Object.keys(row.latency), ['total_ms']);
});

test('Admin rejects invalid log results and malformed responses rather than rendering a decision', () => {
  ready();
  for (const invalid of [null, {}, { items: {} }, { items: [fixture('kiosk-session-processing')] }]) {
    assert.throws(() => mapping.mapAdminSessions(invalid));
  }
  for (const patch of [{ result: 'ERROR' }, { result: 'PENDING' }, { created_at: '2026-02-30T02:00:00Z' }, { latency: { total_ms: -1 } }, { latency: { total_ms: null } }]) {
    const body = fixture('admin-sessions-pass'); Object.assign(body.items[0], patch);
    assert.throws(() => mapping.mapAdminSessions(body));
  }
});

test('Admin metrics keep Backend cohort, per-field count, median and P95 independently of list size', () => {
  ready(); const body = fixture('admin-metrics');
  const metrics = mapping.mapAdminMetrics(body);
  assert.equal(metrics.total, 2); assert.equal(metrics.pass, 1); assert.equal(metrics.fail, 1);
  assert.equal(metrics.latency.total_ms!.medianMs, 155); assert.equal(metrics.latency.total_ms!.p95Ms, 250);
  assert.equal(metrics.latency.liveness_ms!.count, 1);
  body.total_sessions = 900; body.pass_count = 800; body.fail_count = 100;
  assert.equal(mapping.mapAdminMetrics(body).total, 900);
  const empty = mapping.mapAdminMetrics(fixture('admin-metrics-empty'));
  assert.equal(empty.total, 0); assert.equal(empty.latency.total_ms!.medianMs, null);
  assert.equal(empty.latency.total_ms!.p95Ms, null);
  body.latency.total_ms.median_ms = 0; assert.equal(mapping.mapAdminMetrics(body).latency.total_ms!.medianMs, 0);
  assert.throws(() => mapping.mapAdminMetrics({ ...body, pass_count: -1 }));
});

test('Admin dates convert explicit offsets and preserve ambiguous DB timestamps without guessing', () => {
  ready();
  assert.equal(mapping.adminCalendarDate('2026-11-28T19:00:00Z'), '2026-11-29');
  assert.equal(mapping.adminCalendarDate('2026-11-29T02:00:00+07:00'), '2026-11-29');
  assert.equal(mapping.adminCalendarDate('2026-11-29T02:00:00'), null);
  assert.equal(mapping.formatAdminTimestamp('2026-11-29T02:00:00'), '2026-11-29T02:00:00 · Chưa rõ múi giờ');
  const body = fixture('admin-sessions-mixed'); body.items[0].created_at = '2026-11-29T02:01:00';
  const rows = mapping.mapAdminSessions(body);
  assert.equal(mapping.filterAdminLogs(rows, { query: '', outcome: 'ALL', from: '', to: '' }).length, 2);
  const dated = mapping.filterAdminLogs(rows, { query: '', outcome: 'ALL', from: '2026-11-29', to: '2026-11-29' });
  assert.equal(dated.length, 1); assert.equal(dated[0].outcome, 'PASS');
  assert.equal(mapping.filterAdminLogs(rows, { query: 'SO DINH DANH KHONG KHOP', outcome: 'ALL', from: '', to: '' }).length, 1);
});

test('Admin error mapping handles detail, JSON envelope and blocked non-JSON routes without a business FAIL', () => {
  ready();
  const unauthorized = mapping.mapAdminReadError(401, fixture('error-401'));
  assert.equal(unauthorized.kind, 'unauthorized'); assert.equal(unauthorized.canRetry, false);
  assert.equal(mapping.mapAdminReadError(404, '<html>Not Found</html>').kind, 'routing');
  assert.equal(mapping.mapAdminReadError(422, fixture('error-422')).canRetry, false);
  const limited = mapping.mapAdminReadError(429, fixture('error-429'), '7');
  assert.equal(limited.kind, 'rate-limit'); assert.equal(limited.retryAfterSeconds, 7);
  for (const [status, name] of [[500, 'error-500'], [503, 'error-503-db']] as const) {
    const error = mapping.mapAdminReadError(status, fixture(name));
    assert.equal(error.kind, 'service'); assert.equal('outcome' in error, false);
  }
  assert.equal(mapping.mapAdminReadError(null, null).kind, 'network');
});

test('A mixed-timezone batch retains source order even when filters hide the ambiguous row', () => {
  const body = fixture('admin-sessions-mixed');
  const earlier = body.items[1]; const later = body.items[0];
  const ambiguous = { ...later, session_id: 'ambiguous-row', created_at: '2026-11-29T02:02:00', ticket_id: 'OTHER' };
  const rows = mapping.mapAdminSessions({ items: [earlier, ambiguous, later] });
  const filtered = mapping.filterAdminLogs(rows, { query: 'SYNTH-TICKET', outcome: 'ALL', from: '', to: '' });
  assert.deepEqual(filtered.map((row) => row.id), ['synthetic-admin-pass-001', 'synthetic-admin-fail-002']);
});

test('Admin fixtures load offline, use a bounded batch and keep metrics independent', async () => {
  assert.ok(source, 'Admin fixture source must exist');
  const oldFetch = globalThis.fetch;
  globalThis.fetch = () => { throw new Error('No Admin HTTP calls allowed'); };
  try {
    const api = source.createAdminFixtureSource('mixed', 0, 1);
    const a = await api.load(); const b = await api.load();
    assert.equal(a.rows.length, 1); assert.equal(a.metrics!.total, 2);
    assert.notEqual(a.rows, b.rows); assert.notEqual(a.rows[0], b.rows[0]);
    assert.deepEqual(Object.keys(api), ['load']);
    assert.equal((await source.createAdminFixtureSource('pass', 0).load()).metrics, null);
    assert.equal((await source.createAdminFixtureSource('fail', 0).load()).rows[0].outcome, 'FAIL');
    const empty = await source.createAdminFixtureSource('empty', 0).load();
    assert.deepEqual(empty.rows, []); assert.equal(empty.metrics!.total, 0);
    for (const limit of [0, 201, 1.5]) assert.throws(() => source.createAdminFixtureSource('mixed', 0, limit));
  } finally { globalThis.fetch = oldFetch; }
});

test('Admin fixture loads abort without stale completion; error fixtures remain source errors', async () => {
  assert.ok(source, 'Admin fixture source must exist');
  const abort = new AbortController(); const promise = source.createAdminFixtureSource('mixed', 100).load(abort.signal);
  abort.abort(); await assert.rejects(promise, { name: 'AbortError' });
  for (const mode of ['401', '404', '422', '429', '500', '503', 'network'] as const) {
    await assert.rejects(source.createAdminFixtureSource(mode, 0).load(), (error: unknown) => {
      assert.ok(error instanceof source.AdminFixtureError);
      assert.equal('rows' in (error as object), false);
      return true;
    });
  }
});

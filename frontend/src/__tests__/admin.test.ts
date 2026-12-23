import test from 'node:test';
import assert from 'node:assert/strict';

const model = await import('../admin/model.ts').catch(() => null);
const demo = await import('../admin/demoApi.ts').catch(() => null);
const routes = await import('../admin/routes.ts').catch(() => null);
const ready = () => { assert.ok(model, 'admin model must exist'); assert.ok(demo, 'read-only DEMO source must exist'); assert.ok(routes, 'admin routes must exist'); };

test('admin source is synthetic, read-only and returns isolated snapshots', async () => {
  ready(); const api = demo!.createAdminDemoApi('normal', 0);
  const a = await api.listSessions(); const b = await api.listSessions();
  assert.equal(a.length, 36); assert.notEqual(a, b);
  assert.ok(a.every((s) => s.id.startsWith('DEMO-') && s.source === 'demo'));
  assert.ok(a.every((s) => !('name' in s) && !('idNumber' in s) && !('image' in s)));
  assert.deepEqual(Object.keys(api).sort(), ['getSession', 'listSessions']);
  assert.equal(await api.getSession('unknown'), null);
});

test('filter searches without accents or case and preserves newest-first order', async () => {
  ready(); const rows = await demo!.createAdminDemoApi('normal', 0).listSessions();
  const filtered = model!.filterSessions(rows, { ...model!.emptyFilters, query: '  demo-20261125-001  ' });
  assert.equal(filtered.length, 1); assert.equal(filtered[0].id, 'DEMO-20261125-001');
  const unreadable = model!.filterSessions(rows, { ...model!.emptyFilters, query: 'KHONG DOC DUOC' });
  assert.ok(unreadable.length > 0); assert.ok(unreadable.every((s) => s.issue?.code === 'QR_UNREADABLE'));
  const all = model!.filterSessions(rows, model!.emptyFilters);
  assert.ok(all.every((s, i) => i === 0 || Date.parse(all[i - 1].createdAt) >= Date.parse(s.createdAt)));
});

test('date and outcome filters combine using the recorded local date', async () => {
  ready(); const rows = await demo!.createAdminDemoApi('normal', 0).listSessions();
  const today = model!.filterSessions(rows, { ...model!.emptyFilters, from: '2026-11-25', to: '2026-11-25' });
  assert.equal(today.length, 24);
  const passed = model!.filterSessions(rows, { ...model!.emptyFilters, from: '2026-11-25', to: '2026-11-25', outcome: 'PASS' });
  assert.equal(passed.length, 15);
  assert.ok(model!.dateRangeError('2026-11-26', '2026-11-25'));
  assert.ok(model!.dateRangeError('2026-02-30', ''));
  assert.equal(model!.filterSessions(rows, { ...model!.emptyFilters, from: '2026-11-26', to: '2026-11-25' }).length, 0);
});

test('summary and chart account for errors separately and never manufacture latency', async () => {
  ready(); const rows = await demo!.createAdminDemoApi('normal', 0).listSessions();
  const summary = model!.summarizeSessions(rows);
  assert.equal(summary.total, summary.pass + summary.fail + summary.pending + summary.error);
  assert.ok(summary.error > 0); assert.ok(summary.pending > 0);
  const buckets = model!.hourlyBuckets(rows);
  assert.equal(buckets.reduce((n, b) => n + b.pass + b.fail + b.pending + b.error, 0), rows.length);
  const pending = rows.find((s) => s.outcome === 'PENDING')!;
  assert.equal(pending.latency.total_ms, null);
  assert.ok(rows.some((s) => s.latency.qr_ticket_ms === 0));
  const counts = model!.summarizeSessions([]);
  assert.equal(counts.total, 0); assert.equal(counts.passRate, null);
});

test('Face and Liveness progress cannot appear completed when Face has a technical error', async () => {
  ready(); const rows = await demo!.createAdminDemoApi('normal', 0).listSessions();
  const faceError = rows.find((s) => s.issue?.code === 'FACE_NOT_DETECTED')!;
  assert.ok(faceError); assert.equal(model!.faceProgressStatus(faceError), 'ERROR');
  const liveError = rows.find((s) => s.issue?.code === 'LIVENESS_INSUFFICIENT_DATA')!;
  assert.equal(model!.faceProgressStatus(liveError), 'ERROR');
  assert.equal(model!.faceProgressStatus(rows.find((s) => s.outcome === 'PASS')!), 'PASSED');
  assert.equal(model!.faceProgressStatus(rows.find((s) => s.outcome === 'PENDING')!), 'PENDING');
});

test('pagination clamps stale page numbers and never creates an empty last page', () => {
  ready(); const values = [1, 2, 3, 4, 5];
  assert.deepEqual(model!.paginate(values, 99, 2), { items: [5], page: 3, pageCount: 3, total: 5, start: 5, end: 5 });
  assert.equal(model!.paginate(values, -5, 2).page, 1);
  assert.deepEqual(model!.paginate([], 3, 8), { items: [], page: 1, pageCount: 1, total: 0, start: 0, end: 0 });
});

test('DEMO loading is abortable, with explicit empty and technical error modes', async () => {
  ready(); const abort = new AbortController();
  const pending = demo!.createAdminDemoApi('normal', 1000).listSessions(abort.signal);
  abort.abort(); await assert.rejects(pending, { name: 'AbortError' });
  assert.equal((await demo!.createAdminDemoApi('empty', 0).listSessions()).length, 0);
  await assert.rejects(demo!.createAdminDemoApi('error', 0).listSessions(), { message: 'DEMO_SOURCE_ERROR' });
});

test('direct routes round-trip IDs, isolate Kiosk and reject malformed admin URLs', () => {
  ready(); assert.deepEqual(routes!.parseAdminRoute('/admin'), { page: 'overview' });
  assert.deepEqual(routes!.parseAdminRoute('/admin/sessions/'), { page: 'sessions' });
  const id = 'DEMO-20261125-001';
  assert.deepEqual(routes!.parseAdminRoute(routes!.sessionHref(id)), { page: 'detail', id });
  assert.deepEqual(routes!.parseAdminRoute('/admin/sessions/%E0%A4%A'), { page: 'not-found' });
  assert.deepEqual(routes!.parseAdminRoute('/admin/login'), { page: 'not-found' });
  assert.equal(routes!.isAdminPath('/administrator'), false);
  assert.equal(routes!.isAdminPath('/'), false);
});

test('detail URLs retain list search, status, dates and page across browser Back and Forward', () => {
  ready(); const filters = { query: 'mã vé DEMO', outcome: 'ERROR' as const, from: '2026-11-24', to: '2026-11-25' };
  const list = routes!.adminListHref(filters, 2);
  const detail = routes!.adminDetailHref('DEMO-20261125-023', filters, 2);
  const url = new URL(detail, 'http://localhost');
  assert.deepEqual(routes!.parseAdminFilters(url.search), filters);
  assert.equal(routes!.readAdminPage(url.search), 2);
  assert.equal(routes!.adminListHref(routes!.parseAdminFilters(url.search), routes!.readAdminPage(url.search)), list);
  assert.equal(routes!.readAdminPage('?page=-5'), 1);
  assert.equal(routes!.readAdminPage('?page=oops'), 1);
});

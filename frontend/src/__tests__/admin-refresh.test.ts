import test from 'node:test';
import assert from 'node:assert/strict';
import type { AdminSnapshot, AdminFixtureSource } from '../admin/contractTypes.ts';
import { AdminFixtureError, createAdminFixtureSource } from '../admin/fixtureSource.ts';
import { mapAdminReadError } from '../admin/contractMapping.ts';

const refresh = await import('../admin/AdminRefreshController.ts');
const data = (): AdminSnapshot => ({ rows: [], metrics: { total: 9, pass: 8, fail: 1, latency: {} } });
const settle = async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); };
function environment() {
  let now = 100_000; let hidden = false; let index = 0;
  const timers = new Map<number, { at: number; fn: () => void }>();
  const listeners = new Set<() => void>();
  return { now: () => now, hidden: () => hidden,
    setTimer: (fn: () => void, ms: number) => { timers.set(++index, { at: now + ms, fn }); return index; },
    clearTimer: (id: number) => { timers.delete(id); },
    subscribeVisibility: (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; },
    advance(ms: number) { now += ms; for (const [id, timer] of [...timers]) if (timer.at <= now) { timers.delete(id); timer.fn(); } },
    visibility(value: boolean) { hidden = value; for (const listener of listeners) listener(); },
    pendingTimers: () => timers.size, listeners: () => listeners.size,
  };
}
const ready = () => assert.ok(refresh, 'Admin refresh controller must exist');

test('Admin refreshes after 15 seconds and manual refresh resets the schedule without overlap', async () => {
  ready(); const env = environment(); let loads = 0;
  const source: AdminFixtureSource = { load: async () => { loads++; return data(); } };
  const controller = new refresh.AdminRefreshController(source, env);
  controller.start(); await settle();
  assert.equal(loads, 1); assert.equal(controller.getSnapshot().updatedAt, 100_000);
  env.advance(14_999); await settle(); assert.equal(loads, 1);
  env.advance(1); await settle(); assert.equal(loads, 2); assert.equal(controller.getSnapshot().updatedAt, 115_000);
  controller.refresh(); controller.refresh(); await settle(); assert.equal(loads, 3);
  env.advance(14_999); await settle(); assert.equal(loads, 3);
  controller.stop(); env.advance(30_000); await settle(); assert.equal(loads, 3);
  assert.equal(env.pendingTimers(), 0); assert.equal(env.listeners(), 0);
});

test('A hidden tab aborts its request, ignores stale completion and reloads only when visible', async () => {
  ready(); const env = environment(); let loads = 0;
  let complete!: (value: AdminSnapshot) => void; let captured: AbortSignal | undefined;
  const source: AdminFixtureSource = { load: (signal) => { loads++; captured = signal; return new Promise((resolve) => { complete = resolve; }); } };
  const controller = new refresh.AdminRefreshController(source, env);
  controller.start(); const staleComplete = complete;
  env.visibility(true); assert.equal(captured?.aborted, true);
  staleComplete(data()); await settle(); assert.equal(controller.getSnapshot().data, null);
  env.advance(60_000); await settle(); assert.equal(loads, 1);
  env.visibility(false); assert.equal(loads, 2);
  complete(data()); await settle(); assert.equal(controller.getSnapshot().updatedAt, 160_000);
  controller.stop();
});

test('Refresh errors retain the last good snapshot and timestamp while marking it stale', async () => {
  ready(); const env = environment(); let fail = false;
  const source: AdminFixtureSource = { load: async () => { if (fail) throw new AdminFixtureError(mapAdminReadError(503, null)); return data(); } };
  const controller = new refresh.AdminRefreshController(source, env);
  controller.start(); await settle(); fail = true;
  env.advance(15_000); await settle();
  const state = controller.getSnapshot();
  assert.equal(state.data!.metrics!.total, 9); assert.equal(state.updatedAt, 100_000);
  assert.equal(state.stale, true); assert.equal(state.issue!.kind, 'service');
  fail = false; env.advance(15_000); await settle();
  assert.equal(controller.getSnapshot().stale, false); assert.equal(controller.getSnapshot().updatedAt, 130_000);
  controller.stop();
});

test('Admin auth/routing/input errors stop automatic reads and visibility does not bypass them', async () => {
  ready();
  for (const status of [401, 404, 422]) {
    const env = environment(); let loads = 0;
    const controller = new refresh.AdminRefreshController({ load: async () => { loads++; throw new AdminFixtureError(mapAdminReadError(status, null)); } }, env);
    controller.start(); await settle(); env.advance(90_000); env.visibility(true); env.visibility(false);
    controller.refresh(); await settle(); assert.equal(loads, 1);
    assert.equal(controller.getSnapshot().automatic, 'stopped'); controller.stop();
  }
});

test('Admin rate limits obey Retry-After even across manual reads and hide/show', async () => {
  ready(); const env = environment(); let loads = 0;
  const source: AdminFixtureSource = { load: async () => { loads++; if (loads === 1) throw new AdminFixtureError(mapAdminReadError(429, null, '30')); return data(); } };
  const controller = new refresh.AdminRefreshController(source, env);
  controller.start(); await settle(); env.advance(15_000); controller.refresh();
  env.visibility(true); env.visibility(false); await settle(); assert.equal(loads, 1);
  env.advance(14_999); await settle(); assert.equal(loads, 1);
  env.advance(1); await settle(); assert.equal(loads, 2);
  controller.stop();
});

test('Admin reads at most 50 rows while preserving separate metrics and cancellation on stop', async () => {
  ready(); const env = environment(); const snapshot = data();
  snapshot.rows = Array.from({ length: 70 }, (_, i) => ({ id: `synthetic-${i}`, createdAt: '2026-11-29T02:00:00Z', outcome: 'PASS', ticketCode: null, idNumberMasked: null, issue: null, latency: {} }));
  const controller = new refresh.AdminRefreshController({ load: async () => snapshot }, env);
  controller.start(); await settle(); const state = controller.getSnapshot();
  assert.equal(state.data!.rows.length, 50); assert.equal(state.data!.rows[49].id, 'synthetic-49');
  assert.equal(state.data!.metrics!.total, 9); assert.equal(snapshot.rows.length, 70);
  controller.stop();
});

test('A real fixture deadline keeps prior data stale and schedules polling 15 seconds after timeout', async () => {
  const env = environment();
  const clock = { schedule: (run: () => void, ms: number) => { const id = env.setTimer(run, ms); return () => env.clearTimer(id); } };
  const mixed = createAdminFixtureSource('mixed', 180, 50, clock);
  const slow = createAdminFixtureSource('timeout', 180, 50, clock);
  let loads = 0;
  const controller = new refresh.AdminRefreshController({ load: (signal) => (++loads === 1 ? mixed : slow).load(signal) }, env);
  const flush = () => new Promise<void>((resolve) => setImmediate(resolve));
  controller.start(); env.advance(180); await flush();
  assert.equal(controller.getSnapshot().updatedAt, 100_180);
  env.advance(15_000); env.advance(180); await flush();
  env.advance(9_820); await flush();
  const state = controller.getSnapshot();
  assert.equal(state.issue!.kind, 'timeout'); assert.equal(state.stale, true);
  assert.equal(state.data!.rows.length, 2); assert.equal(state.updatedAt, 100_180);
  assert.equal(state.nextRefreshAt, 140_180); assert.equal(loads, 2);
  controller.stop(); assert.equal(env.pendingTimers(), 0);
});

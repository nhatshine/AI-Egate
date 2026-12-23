import test from 'node:test';
import assert from 'node:assert/strict';
import { createAdminFixtureSource } from '../admin/fixtureSource.ts';

const deadline = await import('../admin/readDeadline.ts');
function scheduler() {
  let now = 0; let id = 0;
  const timers = new Map<number, { at: number; run: () => void }>();
  return {
    schedule(run: () => void, ms: number) { const key = ++id; timers.set(key, { at: now + ms, run }); return () => { timers.delete(key); }; },
    advance(ms: number) { now += ms; for (const [key, item] of [...timers]) if (timers.has(key) && item.at <= now) { timers.delete(key); item.run(); } },
    pending: () => timers.size,
  };
}
const ready = () => assert.ok(deadline, 'Per-read 10-second deadline must exist');
const isTimeout = (error: unknown) => {
  assert.equal((error as { issue: { kind: string } }).issue.kind, 'timeout'); return true;
};

test('Each Admin read aborts at exactly ten seconds and ignores late completion', async () => {
  ready(); const clock = scheduler(); let signal!: AbortSignal; let complete!: (value: string) => void;
  const read = deadline.readAdminWithDeadline((input: AbortSignal) => { signal = input; return new Promise<string>((resolve) => { complete = resolve; }); }, undefined, clock);
  const rejected = assert.rejects(read, isTimeout);
  clock.advance(9_999); assert.equal(signal.aborted, false);
  clock.advance(1); await rejected; assert.equal(signal.aborted, true);
  complete('late'); await Promise.resolve(); assert.equal(clock.pending(), 0);
});

test('Successful Admin reads clear their timer; cancellation and synchronous failures clean up', async () => {
  ready(); const clock = scheduler(); let complete!: (value: number) => void;
  const read = deadline.readAdminWithDeadline(() => new Promise<number>((resolve) => { complete = resolve; }), undefined, clock);
  clock.advance(9_999); complete(7); assert.equal(await read, 7); assert.equal(clock.pending(), 0);
  const parent = new AbortController(); let signal!: AbortSignal;
  const cancelled = deadline.readAdminWithDeadline((input: AbortSignal) => { signal = input; return new Promise(() => {}); }, parent.signal, clock);
  parent.abort(); await assert.rejects(cancelled, { name: 'AbortError' });
  assert.equal(signal.aborted, true); assert.equal(clock.pending(), 0);
  await assert.rejects(deadline.readAdminWithDeadline(() => { throw new Error('SOURCE_FAILURE'); }, undefined, clock), { message: 'SOURCE_FAILURE' });
  assert.equal(clock.pending(), 0);
});

test('Sessions and metrics have independent per-read deadlines rather than one shared cycle timer', async () => {
  ready(); const clock = scheduler(); let metricSignal!: AbortSignal;
  const sessions = deadline.readAdminWithDeadline(() => new Promise(() => {}), undefined, clock);
  const sessionsRejected = assert.rejects(sessions, isTimeout);
  clock.advance(9_000);
  const metrics = deadline.readAdminWithDeadline((signal: AbortSignal) => { metricSignal = signal; return new Promise(() => {}); }, undefined, clock);
  const metricsRejected = assert.rejects(metrics, isTimeout);
  clock.advance(1_000); await sessionsRejected; assert.equal(metricSignal.aborted, false);
  clock.advance(8_999); assert.equal(metricSignal.aborted, false);
  clock.advance(1); await metricsRejected; assert.equal(metricSignal.aborted, true);
});

test('The slow fixture exercises the same deadline and cancels sibling reads without leaking timers', async () => {
  ready(); const clock = scheduler();
  const fixture = createAdminFixtureSource('timeout', 180, 50, clock);
  const read = fixture.load(); const rejected = assert.rejects(read, isTimeout);
  clock.advance(180); await Promise.resolve(); await Promise.resolve();
  clock.advance(9_820); await rejected; assert.equal(clock.pending(), 0);
});

import test from 'node:test';
import assert from 'node:assert/strict';
import { VerificationController } from '../state/VerificationController.ts';
import type { VerificationApi, VerificationResponse } from '../api/types.ts';

function setup() {
  let now = Date.parse('2026-11-14T09:00:00Z'); let sequence = 0;
  const timers = new Map<number, { due: number; callback: () => void }>();
  const clock = {
    now: () => now,
    setTimer: (callback: () => void, delay: number) => { const id = ++sequence; timers.set(id, { callback, due: now + delay }); return id as unknown as ReturnType<typeof setTimeout>; },
    clearTimer: (id: ReturnType<typeof setTimeout>) => { timers.delete(id as unknown as number); },
  };
  const advance = (ms: number) => { now += ms; for (const [id, timer] of [...timers]) if (timer.due <= now) { timers.delete(id); timer.callback(); } };
  let ids = 0; let released = 0;
  const api: VerificationApi = {
    createSession: async (): Promise<VerificationResponse> => ({
      sessionId: `server-${++ids}`, source: 'backend', backendStatus: 'CREATED', demo: true, createdAt: new Date(now).toISOString(), expiresAt: new Date(now + 120000).toISOString(),
      currentStep: 'ticket', sessionStatus: 'ACTIVE', ticketStatus: 'IDLE', identityStatus: 'IDLE', faceStatus: 'IDLE', livenessStatus: 'IDLE',
      finalDecision: null, errorCode: null, latency: [], allowedNext: null, retry: { allowed: false, target: null },
    }),
    verifyTicket: async () => { throw new Error('no payload after expiry'); },
    verifyIdentity: async () => { throw new Error('not reached'); },
    verifyFaceAndLiveness: async () => { throw new Error('not reached'); },
    getSessionResult: async () => { throw new Error('not reached'); },
    cancelSession: async () => { released++; },
  };
  const controller = new VerificationController(api, clock);
  return { controller, api, advance, delayTimers: (ms: number) => { now += ms; }, timers, released: () => released };
}

test('idle Backend session expires at the server deadline without waiting for another request', async () => {
  const { controller, advance, released } = setup(); await controller.start();
  advance(119999); assert.equal(controller.getSnapshot().session?.sessionStatus, 'ACTIVE');
  advance(1); assert.equal(controller.getSnapshot().session?.sessionStatus, 'EXPIRED');
  assert.equal(controller.getSnapshot().issue?.code, 'SESSION_EXPIRED'); assert.equal(controller.getSnapshot().session?.finalDecision, null);
  assert.equal(await controller.verify({ kind: 'qr-image', image: new Blob(['fixture'], { type: 'image/jpeg' }) }), false);
  assert.equal(await controller.next(), false); assert.equal(released(), 1);
});

test('an expired session aborts its in-flight request and ignores late backend output', async () => {
  const { controller, api, advance } = setup(); let capturedSignal: AbortSignal | undefined; let resolve!: (value: VerificationResponse) => void;
  api.verifyTicket = (_id, _input, signal) => { capturedSignal = signal; return new Promise((yes) => { resolve = yes; }); };
  await controller.start(); const snapshot = controller.getSnapshot().session!; const pending = controller.verify();
  advance(120000); assert.equal(capturedSignal?.aborted, true);
  resolve({ ...snapshot, ticketStatus: 'PASSED', allowedNext: 'identity' });
  assert.equal(await pending, false); assert.equal(controller.getSnapshot().session?.sessionStatus, 'EXPIRED');
  assert.equal(controller.getSnapshot().session?.ticketStatus, 'TIMEOUT');
});

test('reset cancels the old deadline and a fresh session receives its own lifetime', async () => {
  const { controller, advance, timers } = setup(); await controller.start(); advance(60000); controller.startOver();
  assert.equal(timers.size, 0); await controller.start(); advance(60000);
  assert.equal(controller.getSnapshot().session?.sessionId, 'server-2'); assert.equal(controller.getSnapshot().session?.sessionStatus, 'ACTIVE');
  advance(60000); assert.equal(controller.getSnapshot().session?.sessionStatus, 'EXPIRED');
});

test('a late response cannot defeat expiry when the browser delays timer callbacks', async () => {
  const { controller, api, delayTimers } = setup();
  await controller.start(); const snapshot = controller.getSnapshot().session!;
  api.verifyTicket = async () => { delayTimers(120001); return { ...snapshot, ticketStatus: 'PASSED', allowedNext: 'identity' }; };
  assert.equal(await controller.verify(), false);
  assert.equal(controller.getSnapshot().session?.sessionStatus, 'EXPIRED');
  assert.equal(controller.getSnapshot().session?.finalDecision, null);
});

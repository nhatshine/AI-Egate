import test from 'node:test';
import assert from 'node:assert/strict';
import { BackendVerificationApi } from '../api/BackendVerificationApi.ts';
import { VerificationController } from '../state/VerificationController.ts';
import { mapVerificationError, recoveryActionFor } from '../api/errorMapping.ts';
import { finalResult } from '../api/backendMapping.ts';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';

const snapshot = () => ({ session_id: '0123456789abcdef0123456789abcdef', status: 'CREATED', created_at: new Date().toISOString(), expires_at: new Date(Date.now() + 120000).toISOString() });
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json' } });
const qr = { kind: 'qr-image', image: new Blob(['synthetic-qr'], { type: 'image/jpeg' }) } as const;

test('default transport uses relative same-origin API without auth or automatic requests', async (t) => {
  const calls: { url: string; options?: RequestInit }[] = [];
  t.mock.method(globalThis, 'fetch', async (url: string, options?: RequestInit) => { calls.push({ url, options }); return json(snapshot(), 201); });
  const api = new BackendVerificationApi(); assert.equal(calls.length, 0);
  const session = await api.createSession();
  assert.equal(calls[0].url, '/api/v1/sessions'); assert.equal(calls.length, 1);
  assert.equal(calls[0].options?.method, 'POST'); assert.equal(calls[0].options?.credentials, 'omit');
  assert.deepEqual(calls[0].options?.headers, { Accept: 'application/json' });
  assert.equal(session.source, 'backend'); assert.equal(session.demo, true); assert.equal(session.finalDecision, null);
});

test('unavailable and HTML gateway responses never create a mock session or business FAIL', async (t) => {
  let count = 0;
  t.mock.method(globalThis, 'fetch', async () => { count++; return count === 1 ? json({ error: { code: 'INTERNAL_ERROR', message: 'private diagnostics' } }, 503) : new Response('<html>gateway</html>', { status: 502 }); });
  const controller = new VerificationController(new BackendVerificationApi());
  for (let i = 0; i < 2; i++) { assert.equal(await controller.start(), false); assert.equal(controller.getSnapshot().session, null); assert.equal(controller.getSnapshot().issue?.category, 'technical'); controller.startOver(); }
  assert.equal(count, 2); assert.doesNotMatch(controller.getSnapshot().issue?.message ?? '', /private diagnostics|<html>/);
});

test('5xx create responses may follow a commit and require explicit restart before another POST', async (t) => {
  for (const [status, body] of [[500, '{"error":{"code":"INTERNAL_ERROR","message":"private"}}'], [502, '<html>gateway</html>'], [503, '{"error":{"code":"INTERNAL_ERROR"}}'], [504, 'gateway timeout']] as const) {
    let calls = 0;
    t.mock.method(globalThis, 'fetch', async () => { calls++; return calls === 1 ? new Response(body, { status }) : json(snapshot(), 201); });
    const controller = new VerificationController(new BackendVerificationApi());
    assert.equal(await controller.start(), false); assert.equal(controller.getSnapshot().issue?.code, 'SESSION_CREATION_UNCERTAIN', `${status}`);
    assert.equal(await controller.start(), false); assert.equal(calls, 1); assert.equal(controller.getSnapshot().session, null);
    controller.startOver(); assert.equal(await controller.start(), true); assert.equal(calls, 2); controller.dispose();
  }
});

test('lost create response locks Start until explicit Start Over; unknown ID is never guessed or replayed', async (t) => {
  let count = 0;
  t.mock.method(globalThis, 'fetch', async () => { count++; if (count === 1) throw new TypeError('connection lost after commit'); return json(snapshot(), 201); });
  const controller = new VerificationController(new BackendVerificationApi());
  assert.equal(await controller.start(), false); assert.equal(controller.getSnapshot().session, null);
  assert.equal(controller.getSnapshot().issue?.code, 'SESSION_CREATION_UNCERTAIN');
  assert.equal(await controller.start(), false); assert.equal(count, 1);
  controller.startOver(); assert.equal(await controller.start(), true); assert.equal(count, 2); controller.dispose();
});

test('malformed successful create response requires explicit restart instead of creating another orphan', async (t) => {
  let count = 0; t.mock.method(globalThis, 'fetch', async () => { count++; return json({ status: 'CREATED' }, 201); });
  const controller = new VerificationController(new BackendVerificationApi());
  assert.equal(await controller.start(), false); assert.equal(controller.getSnapshot().issue?.code, 'SESSION_CREATION_UNCERTAIN');
  assert.equal(await controller.start(), false); assert.equal(count, 1);
});

test('explicit 413 upload rejection allows corrected fresh evidence without treating it as a committed POST', async (t) => {
  const state = snapshot(); let posts = 0;
  t.mock.method(globalThis, 'fetch', async (url: string, options?: RequestInit) => {
    if (url === '/api/v1/sessions') return json(state, 201);
    if (options?.method === 'GET') return json(state);
    posts++; return posts === 1 ? json({ error: { code: 'INVALID_REQUEST', message: 'too large' } }, 413)
      : json({ session_id: state.session_id, status: 'TICKET_OK', ticket: { ticket_id: 'TK000002', departure_time: '2026-11-27T09:30:00' }, result: null });
  });
  const api = new BackendVerificationApi(); await api.createSession();
  await assert.rejects(api.verifyTicket(state.session_id, qr), (error: unknown) => { const issue = mapVerificationError(error); assert.equal(recoveryActionFor(issue), 'capture'); return true; });
  assert.equal(posts, 1); assert.equal((await api.verifyTicket(state.session_id, qr)).ticketStatus, 'PASSED'); assert.equal(posts, 2);
});

test('lost evidence response cannot repost even while GET reports the old state; DONE recovers only through GET', async (t) => {
  const state = snapshot(); let done = false; const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', async (url: string, options?: RequestInit) => {
    calls.push(`${options?.method} ${url}`);
    if (url === '/api/v1/sessions') return json(state, 201);
    if (options?.method === 'POST') throw new TypeError('lost after commit');
    if (url.endsWith('/result')) return json({ session_id: state.session_id, result: 'FAIL', fail_code: 'TICKET_INVALID_STATUS', fail_message: 'Vé đã bị hủy hoặc không còn hiệu lực', latency: { qr_ticket_ms: 0, db_lookup_ms: 1, qr_identity_ms: null, text_match_ms: null, liveness_ms: null, face_verify_ms: null, total_ms: 19 } });
    return json({ ...state, status: done ? 'DONE' : 'CREATED' });
  });
  const api = new BackendVerificationApi(); await api.createSession();
  await assert.rejects(api.verifyTicket(state.session_id, qr));
  await assert.rejects(api.resumeSession(state.session_id), { code: 'RESPONSE_PENDING' });
  await assert.rejects(api.verifyTicket(state.session_id, qr), { code: 'INVALID_STATE' });
  done = true; const result = await api.resumeSession(state.session_id);
  assert.equal(result.finalDecision, 'FAIL'); assert.equal(result.errorCode, 'TICKET_INVALID_STATUS'); assert.equal(result.latency[0].valueMs, 0);
  assert.equal(calls.filter((c) => c.startsWith('POST') && c.endsWith('/ticket')).length, 1);
  assert.ok(calls.at(-1)?.endsWith('/result'));
});

test('client deadline aborts unknown create response at 15 seconds without retrying', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] }); let count = 0;
  t.mock.method(globalThis, 'fetch', (_url: string, options: RequestInit) => { count++; return new Promise<Response>((_resolve, reject) => options.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true })); });
  const result = new BackendVerificationApi().createSession();
  let rejected = false;
  const check = result.then(() => null, (error: unknown) => { rejected = true; return mapVerificationError(error); });
  t.mock.timers.tick(15000);
  for (let i = 0; i < 10; i++) await Promise.resolve();
  const atDeadline = rejected;
  t.mock.timers.tick(15000); const issue = await check;
  assert.equal(atDeadline, true); assert.equal(issue?.code, 'SESSION_CREATION_UNCERTAIN'); assert.equal(count, 1);
});

test('plain Caddy 413 permits a smaller fresh upload while preserving the active session', async (t) => {
  const state = snapshot();
  t.mock.method(globalThis, 'fetch', async (url: string, options?: RequestInit) => {
    if (url === '/api/v1/sessions') return json(state, 201);
    return options?.method === 'GET' ? json(state) : new Response('request body too large', { status: 413 });
  });
  const api = new BackendVerificationApi(); await api.createSession();
  await assert.rejects(api.verifyTicket(state.session_id, qr), (error: unknown) => { const issue = mapVerificationError(error); assert.equal(issue.code, 'INVALID_REQUEST'); assert.equal(recoveryActionFor(issue), 'capture'); return true; });
  assert.equal((await api.resumeSession(state.session_id)).sessionStatus, 'ACTIVE');
});

test('OpenAPI nullable optional fail fields are accepted without fabricating result or mock reason', async (t) => {
  const state = snapshot(); t.mock.method(globalThis, 'fetch', async () => json(state, 201));
  const previous = await new BackendVerificationApi().createSession();
  const latency = { qr_ticket_ms: 0, db_lookup_ms: 1, qr_identity_ms: 2, text_match_ms: 3, liveness_ms: 4, face_verify_ms: 5, total_ms: 19 };
  assert.equal(finalResult({ session_id: state.session_id, result: 'PASS', latency }, previous, 'face').finalDecision, 'PASS');
  const fail = finalResult({ session_id: state.session_id, result: 'FAIL', fail_code: 'TICKET_NOT_FOUND', fail_message: null, latency }, previous, 'ticket');
  assert.equal(fail.finalDecision, 'FAIL'); assert.equal(fail.failMessage, undefined);
  assert.throws(() => finalResult({ session_id: state.session_id, result: 'FAIL', latency }, previous, 'ticket'), { code: 'INVALID_RESPONSE' });
});

test('HTTP image flow matches the handed-over OpenAPI paths, multipart schemas and terminal result', async (t) => {
  const bytes = await readFile(new URL('../../docs/contracts/openapi-int01a.json', import.meta.url));
  assert.equal(createHash('sha256').update(bytes).digest('hex'), '78fd116eab7173d511745b7c27fe6bb6cb9040e8b67a85ec05d245b45b6db8a1');
  const contract = JSON.parse(bytes.toString('utf8'));
  const state = snapshot(); let status = 'CREATED'; const methods: string[] = [];
  const bodyNames: Record<string, string> = { ticket: 'image', identity: 'image', liveness: 'frames', face: 'image' };
  t.mock.method(globalThis, 'fetch', async (url: string, options: RequestInit) => {
    const path = url.replace(state.session_id, '{session_id}'); const operation = contract.paths[path]?.[options.method!.toLowerCase()];
    assert.ok(operation, `request outside snapshot: ${options.method} ${path}`); methods.push(`${options.method} ${path}`);
    if (url === '/api/v1/sessions') return json(state, 201);
    if (options.method === 'GET') return json({ ...state, status });
    const step = url.split('/').at(-1)!;
    const schemaRef = operation.requestBody.content['multipart/form-data'].schema.$ref.split('/').at(-1);
    const properties = contract.components.schemas[schemaRef].properties;
    const fields = [...(options.body as FormData).keys()];
    assert.ok(fields.every((name) => Object.hasOwn(properties, name)));
    assert.deepEqual(fields, step === 'liveness' ? ['frames', 'frames'] : [bodyNames[step]]);
    status = ({ ticket: 'TICKET_OK', identity: 'IDENTITY_OK', liveness: 'LIVENESS_OK', face: 'DONE' } as Record<string, string>)[step];
    return json({ session_id: state.session_id, status, ...(step === 'ticket' ? { ticket: { ticket_id: 'TK000002', departure_time: '2026-11-27T09:30:00' } } : {}), result: step !== 'face' ? null : { session_id: state.session_id, result: 'PASS', fail_code: null, fail_message: null, latency: { qr_ticket_ms: 0, db_lookup_ms: 1, qr_identity_ms: 2, text_match_ms: 3, liveness_ms: 4, face_verify_ms: 5, total_ms: 19 } } });
  });
  const api = new BackendVerificationApi(); await api.createSession();
  await api.verifyTicket(state.session_id, qr); await api.verifyIdentity(state.session_id, qr);
  await api.verifyLiveness(state.session_id, { kind: 'liveness-frames', frames: [qr.image, qr.image] });
  const result = await api.verifyFaceAndLiveness(state.session_id, { kind: 'face-image', image: qr.image });
  assert.equal(result.finalDecision, 'PASS'); assert.equal(result.demo, true);
  assert.equal(result.latency.length, 7); assert.equal(result.latency[6].valueMs, 19);
  assert.equal(methods.length, 9); assert.ok(methods.every((path) => !path.includes('finalize') && !path.includes('/admin')));
});

import test from 'node:test';
import type { TestContext } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { BackendVerificationApi } from '../api/BackendVerificationApi.ts';
import { VerificationController } from '../state/VerificationController.ts';
import { mapVerificationError, recoveryActionFor } from '../api/errorMapping.ts';

const state = { session_id: 'session-image', status: 'CREATED', created_at: new Date().toISOString(), expires_at: new Date(Date.now() + 120000).toISOString() };
const latency = { qr_ticket_ms: 0, db_lookup_ms: 1, qr_identity_ms: 2, text_match_ms: 3, liveness_ms: 4, face_verify_ms: 5, total_ms: 20 };
const messages: Record<string, string> = { TICKET_NOT_FOUND: 'Không tìm thấy vé', ID_MISMATCH: 'Số định danh không khớp', NAME_MISMATCH: 'Họ tên không khớp', LIVENESS_FAIL: 'Liveness không đạt', FACE_MISMATCH: 'Khuôn mặt không khớp' };
const jpeg = (text = 'test-image') => new Blob([text], { type: 'image/jpeg' });
const qr = { kind: 'qr-image', image: jpeg() } as const;
const frames = { kind: 'liveness-frames', frames: [jpeg('frame-0'), jpeg('frame-1'), jpeg('frame-2')] } as const;
const face = { kind: 'face-image', image: jpeg('face-test-only') } as const;
const final = (code: string | null = null) => ({ session_id: state.session_id, result: code ? 'FAIL' : 'PASS', fail_code: code, fail_message: code ? messages[code] : null, latency });
type Operation = 'ticket' | 'identity' | 'liveness' | 'face';
interface Options { onRead?: () => void; fail?: Partial<Record<Operation, string>>; errors?: Partial<Record<Operation, string>>; override?: Partial<Record<Operation, unknown>>; drop?: Operation; delay?: Operation; corrupt?: { operation: Operation; status: number; body: string; contentType?: string } }

async function fixture(t: TestContext, options: Options = {}) {
  let status = 'CREATED'; let result: ReturnType<typeof final> | null = null;
  const calls: { method: string; path: string; fields: { name: string; type: string; text: string }[] }[] = [];
  let started!: () => void; const received = new Promise<void>((resolve) => { started = resolve; });
  const server = createServer(async (req, res) => {
    const chunks: Buffer[] = []; for await (const chunk of req) chunks.push(Buffer.from(chunk));
    const body = Buffer.concat(chunks).toString('utf8');
    const path = req.url ?? ''; const method = req.method ?? '';
    const fields: { name: string; type: string; text: string }[] = [];
    if (body) {
      const form = await new Request('http://fixture.local', { method: 'POST', headers: { 'content-type': req.headers['content-type'] ?? '' }, body }).formData();
      for (const [name, value] of form) fields.push({ name, type: typeof value === 'string' ? 'text' : value.type, text: typeof value === 'string' ? value : await value.text() });
    }
    calls.push({ method, path, fields }); res.setHeader('content-type', 'application/json');
    const send = (payload: unknown, httpStatus = 200) => { res.statusCode = httpStatus; res.end(JSON.stringify(payload)); };
    if (path === '/api/v1/sessions' && method === 'POST') { send(state, 201); return; }
    if (path === `/api/v1/sessions/${state.session_id}` && method === 'GET') { options.onRead?.(); send({ ...state, status }); return; }
    if (path.endsWith('/result') && method === 'GET') {
      send(result ?? { error: { code: 'INVALID_STATE', message: 'not done' } }, result ? 200 : 409); return;
    }
    const operation = path.split('/').at(-1) as Operation;
    if (method !== 'POST' || !['ticket', 'identity', 'liveness', 'face'].includes(operation)) { send({}, 404); return; }
    started();
    if (options.errors?.[operation]) { send({ error: { code: options.errors[operation], message: 'do not display raw diagnostics' } }, 422); return; }
    const code = options.fail?.[operation] ?? null;
    status = code || operation === 'face' ? 'DONE' : operation === 'ticket' ? 'TICKET_OK' : operation === 'identity' ? 'IDENTITY_OK' : 'LIVENESS_OK';
    result = status === 'DONE' ? final(code) : null;
    const payload = options.override?.[operation] ?? {
      session_id: state.session_id, status, ...(operation === 'ticket' ? { ticket: code ? null : { ticket_id: 'TK000001', departure_time: '2026-12-01T12:00:00' } } : {}), result,
    };
    if (options.corrupt?.operation === operation) { res.statusCode = options.corrupt.status; res.setHeader('content-type', options.corrupt.contentType ?? 'application/json'); res.end(options.corrupt.body); return; }
    if (options.drop === operation) { res.write('{"session_id":'); setTimeout(() => res.destroy(), 5); return; }
    if (options.delay === operation) { setTimeout(() => send(payload), 40); return; }
    send(payload);
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); return new Promise<void>((resolve) => server.close(() => resolve())); });
  const address = server.address(); assert.ok(address && typeof address !== 'string');
  return { api: new BackendVerificationApi({ baseUrl: `http://127.0.0.1:${address.port}/api/v1` }), calls, options, received,
    setStatus: (value: string) => { status = value; } };
}

async function throughIdentity(api: BackendVerificationApi) {
  await api.createSession(); await api.verifyTicket(state.session_id, qr); await api.verifyIdentity(state.session_id, qr);
}

test('image flow sends exactly one QR image and ordered repeated frames, final decision only from face', async (t) => {
  const { api, calls } = await fixture(t); await throughIdentity(api);
  const live = await api.verifyLiveness(state.session_id, frames);
  assert.equal(live.currentStep, 'face'); assert.equal(live.livenessStatus, 'PASSED'); assert.equal(live.faceStatus, 'IDLE'); assert.equal(live.finalDecision, null);
  const result = await api.verifyFaceAndLiveness(state.session_id, face);
  assert.equal(result.finalDecision, 'PASS'); assert.equal(result.sessionStatus, 'COMPLETED'); assert.equal(result.currentStep, 'result');
  assert.equal(result.latency.length, 7); assert.equal(result.latency[0].valueMs, 0);
  for (const op of ['ticket', 'identity', 'face']) {
    const post = calls.find((call) => call.method === 'POST' && call.path.endsWith('/' + op));
    assert.ok(post); assert.deepEqual(post.fields.map((field) => field.name), ['image']); assert.equal(post.fields[0].type, 'image/jpeg');
  }
  assert.deepEqual(calls.find((call) => call.path.endsWith('/liveness'))?.fields.map((field) => [field.name, field.text]), [['frames', 'frame-0'], ['frames', 'frame-1'], ['frames', 'frame-2']]);
  assert.ok(!calls.some((call) => call.path.includes('finalize')));
});

test('manual ticket accepts six digits and never sends a second input alongside ticket_code', async (t) => {
  const { api, calls } = await fixture(t); await api.createSession();
  const result = await api.verifyTicket(state.session_id, { kind: 'manual-ticket', ticketCode: ' TK000001 ' });
  assert.equal(result.ticket?.ticketId, 'TK000001'); assert.equal(result.finalDecision, null);
  assert.deepEqual(calls.find((call) => call.path.endsWith('/ticket'))?.fields, [{ name: 'ticket_code', type: 'text', text: 'TK000001' }]);
});

test('a preflight that finishes after expiry never uploads evidence', async (t) => {
  const { api, calls } = await fixture(t, { onRead: () => { t.mock.method(Date, 'now', () => Date.parse(state.expires_at) + 1); } });
  await api.createSession();
  await assert.rejects(api.verifyTicket(state.session_id, qr), { code: 'SESSION_EXPIRED' });
  assert.equal(calls.filter((call) => call.method === 'POST' && call.path.endsWith('/ticket')).length, 0);
});

for (const [op, code] of [['ticket', 'TICKET_NOT_FOUND'], ['identity', 'ID_MISMATCH'], ['identity', 'NAME_MISMATCH'], ['liveness', 'LIVENESS_FAIL'], ['face', 'FACE_MISMATCH']] as const) {
  test(`${op} business ${code} is Backend FAIL, and liveness rejection never calls face`, async (t) => {
    const { api, calls } = await fixture(t, { fail: { [op]: code } }); await api.createSession();
    let result = await api.verifyTicket(state.session_id, qr);
    if (op !== 'ticket') result = await api.verifyIdentity(state.session_id, qr);
    if (op === 'liveness' || op === 'face') result = await api.verifyLiveness(state.session_id, frames);
    if (op === 'face') result = await api.verifyFaceAndLiveness(state.session_id, face);
    assert.equal(result.finalDecision, 'FAIL'); assert.equal(result.errorCode, code); assert.equal(result.failMessage, messages[code]);
    if (op !== 'face') assert.ok(!calls.some((call) => call.path.endsWith('/face')));
  });
}

for (const [op, code] of [['ticket', 'QR_UNREADABLE'], ['identity', 'QR_UNREADABLE'], ['liveness', 'LIVENESS_INSUFFICIENT_DATA'], ['face', 'FACE_NOT_DETECTED'], ['face', 'MULTIPLE_FACES']] as const) {
  test(`${op} 422 ${code} allows fresh evidence in the same session`, async (t) => {
    const { api, options } = await fixture(t, { errors: { [op]: code } }); await api.createSession();
    if (op !== 'ticket') await api.verifyTicket(state.session_id, qr);
    if (op === 'liveness' || op === 'face') await api.verifyIdentity(state.session_id, qr);
    if (op === 'face') await api.verifyLiveness(state.session_id, frames);
    const submit = () => op === 'ticket' ? api.verifyTicket(state.session_id, qr) : op === 'identity' ? api.verifyIdentity(state.session_id, qr)
      : op === 'liveness' ? api.verifyLiveness(state.session_id, frames) : api.verifyFaceAndLiveness(state.session_id, face);
    await assert.rejects(submit(), { code }); delete options.errors?.[op];
    const next = await submit(); assert.equal(next.sessionId, state.session_id); assert.notEqual(next.finalDecision, 'FAIL');
  });
}

for (const [name, input] of [
  ['zero frames', { kind: 'liveness-frames', frames: [] }],
  ['151 frames', { kind: 'liveness-frames', frames: Array.from({ length: 151 }, () => jpeg()) }],
  ['oversized frame', { kind: 'liveness-frames', frames: [new Blob([new Uint8Array(5 * 1024 * 1024 + 1)], { type: 'image/jpeg' })] }],
  ['PNG liveness frame', { kind: 'liveness-frames', frames: [new Blob(['png'], { type: 'image/png' })] }],
  ['total over 30MiB', { kind: 'liveness-frames', frames: [...Array.from({ length: 6 }, () => new Blob([new Uint8Array(5 * 1024 * 1024)], { type: 'image/jpeg' })), jpeg()] }],
] as const) {
  test(`invalid batch (${name}) is blocked before sending any liveness payload`, async (t) => {
    const { api, calls } = await fixture(t); await throughIdentity(api);
    await assert.rejects(api.verifyLiveness(state.session_id, input), { code: 'INVALID_REQUEST' });
    assert.ok(!calls.some((call) => call.path.endsWith('/liveness')));
  });
}

test('cannot submit face before a Backend liveness acknowledgement', async (t) => {
  const { api, calls } = await fixture(t); await throughIdentity(api);
  await assert.rejects(api.verifyFaceAndLiveness(state.session_id, face), { code: 'STEP_NOT_ALLOWED' });
  assert.ok(!calls.some((call) => call.path.endsWith('/face')));
});

for (const op of ['ticket', 'identity', 'liveness', 'face'] as const) {
  test(`lost ${op} response reconciles without repeating POST`, async (t) => {
    const { api, calls } = await fixture(t, { drop: op }); await api.createSession();
    if (op !== 'ticket') await api.verifyTicket(state.session_id, qr);
    if (op === 'liveness' || op === 'face') await api.verifyIdentity(state.session_id, qr);
    if (op === 'face') await api.verifyLiveness(state.session_id, frames);
    const submit = op === 'ticket' ? () => api.verifyTicket(state.session_id, qr) : op === 'identity' ? () => api.verifyIdentity(state.session_id, qr)
      : op === 'liveness' ? () => api.verifyLiveness(state.session_id, frames) : () => api.verifyFaceAndLiveness(state.session_id, face);
    await assert.rejects(submit(), { code: 'NETWORK_ERROR' });
    const recovered = await api.resumeSession(state.session_id);
    assert.equal(recovered.sessionId, state.session_id);
    assert.equal(recovered.finalDecision, op === 'face' ? 'PASS' : null);
    assert.equal(calls.filter((call) => call.method === 'POST' && call.path.endsWith('/' + op)).length, 1);
    if (op === 'face') assert.ok(calls.some((call) => call.path.endsWith('/result')));
  });
}

test('lost liveness FAIL retrieves Backend result and never runs face', async (t) => {
  const { api, calls } = await fixture(t, { drop: 'liveness', fail: { liveness: 'LIVENESS_FAIL' } }); await throughIdentity(api);
  await assert.rejects(api.verifyLiveness(state.session_id, frames), { code: 'NETWORK_ERROR' });
  assert.equal((await api.resumeSession(state.session_id)).errorCode, 'LIVENESS_FAIL');
  assert.ok(!calls.some((call) => call.path.endsWith('/face')));
});

test('ambiguous pre-step state remains pending, not a second POST', async (t) => {
  const { api, setStatus, calls } = await fixture(t, { drop: 'ticket' }); await api.createSession();
  await assert.rejects(api.verifyTicket(state.session_id, qr), { code: 'NETWORK_ERROR' }); setStatus('CREATED');
  await assert.rejects(api.resumeSession(state.session_id), { code: 'RESPONSE_PENDING' });
  assert.equal(calls.filter((call) => call.method === 'POST' && call.path.endsWith('/ticket')).length, 1);
});

test('controller supports liveness then face inside one UI step and accepts Backend final PASS', async (t) => {
  const { api } = await fixture(t); const controller = new VerificationController(api);
  assert.equal(await controller.start(), true); assert.equal(await controller.verify(qr), true); await controller.next();
  assert.equal(await controller.verify(qr), true); await controller.next();
  assert.equal(await controller.verify(frames), true);
  assert.equal(controller.getSnapshot().session?.currentStep, 'face'); assert.equal(controller.getSnapshot().session?.livenessStatus, 'PASSED');
  assert.equal(await controller.next(), false); assert.equal(await controller.verify(face), true);
  assert.equal(controller.getSnapshot().session?.finalDecision, 'PASS'); assert.equal(controller.getSnapshot().session?.currentStep, 'result');
});

test('reset while a terminal response is pending cannot resurrect a session or PASS', async (t) => {
  const { api, received } = await fixture(t, { delay: 'ticket', fail: { ticket: 'TICKET_NOT_FOUND' } });
  const controller = new VerificationController(api); assert.equal(await controller.start(), true);
  const pending = controller.verify(qr); await received; controller.startOver();
  assert.equal(await pending, false); assert.equal(controller.getSnapshot().session, null);
});

test('controller recaptures on 422 and keeps liveness accepted when retrying face', async (t) => {
  const { api, options } = await fixture(t, { errors: { face: 'FACE_NOT_DETECTED' } }); const controller = new VerificationController(api);
  await controller.start(); await controller.verify(qr); await controller.next(); await controller.verify(qr); await controller.next();
  assert.equal(await controller.verify(frames), true); assert.equal(await controller.verify(face), false);
  assert.equal(controller.getSnapshot().issue?.code, 'FACE_NOT_DETECTED');
  assert.equal(controller.getSnapshot().session?.livenessStatus, 'PASSED');
  delete options.errors?.face;
  assert.equal(controller.prepareRetry(), true); assert.equal(controller.getSnapshot().session?.livenessStatus, 'PASSED');
  assert.equal(await controller.verify(face), true); assert.equal(controller.getSnapshot().session?.finalDecision, 'PASS');
});

test('controller can reconcile a lost final response without resending camera evidence', async (t) => {
  const { api, calls } = await fixture(t, { drop: 'face' }); const controller = new VerificationController(api);
  await controller.start(); await controller.verify(qr); await controller.next(); await controller.verify(qr); await controller.next(); await controller.verify(frames);
  assert.equal(await controller.verify(face), false); assert.equal(await controller.reconcile(), true);
  assert.equal(controller.getSnapshot().session?.finalDecision, 'PASS');
  assert.equal(calls.filter((call) => call.path.endsWith('/face')).length, 1);
});

test('controller accepts terminal liveness FAIL without requesting face or a fabricated finalize', async (t) => {
  const { api, calls } = await fixture(t, { fail: { liveness: 'LIVENESS_FAIL' } }); const controller = new VerificationController(api);
  await controller.start(); await controller.verify(qr); await controller.next(); await controller.verify(qr); await controller.next();
  assert.equal(await controller.verify(frames), true); assert.equal(controller.getSnapshot().session?.currentStep, 'result');
  assert.equal(controller.getSnapshot().session?.finalDecision, 'FAIL');
  assert.ok(!calls.some((call) => call.path.endsWith('/face') || call.path.includes('finalize')));
});

for (const [name, status, body, contentType] of [
  ['gateway HTML', 502, '<html>upstream lost response</html>', 'text/html'],
  ['broken JSON', 200, '{"session_id":', 'application/json'],
  ['unrecognized 422', 422, '{}', 'application/json'],
  ['wrong-operation 422', 422, '{"error":{"code":"QR_UNREADABLE"}}', 'application/json'],
] as const) {
  test(`${name} after face committed permits GET-only recovery, never a new POST`, async (t) => {
    const { api, calls } = await fixture(t, { corrupt: { operation: 'face', status, body, contentType } });
    await throughIdentity(api); await api.verifyLiveness(state.session_id, frames);
    try { await api.verifyFaceAndLiveness(state.session_id, face); assert.fail('must reject corrupted response'); }
    catch (error) { assert.equal(recoveryActionFor(mapVerificationError(error)), 'reconcile'); }
    assert.equal((await api.resumeSession(state.session_id)).finalDecision, 'PASS');
    assert.equal(calls.filter((call) => call.path.endsWith('/face')).length, 1);
  });
}

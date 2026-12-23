import test from 'node:test';
import type { TestContext } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { TicketBackendApi } from '../api/TicketBackendApi.ts';
import { VerificationController } from '../state/VerificationController.ts';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import ManualTicketInput from '../components/ManualTicketInput.tsx';

const session = { session_id: 'session-1', status: 'CREATED', created_at: new Date().toISOString(), expires_at: new Date(Date.now() + 120000).toISOString() };
const accepted = { session_id: 'session-1', status: 'TICKET_OK', ticket: { ticket_id: 'TK0001', departure_time: '2026-12-01T12:00:00' }, result: null };
const input = { kind: 'manual-ticket', ticketCode: 'TK0001' } as const;
const manualProps = { value: 'TK0001', canSubmit: true, onChange: () => {}, onSubmit: () => {} };
const failure = (code = 'TICKET_NOT_FOUND', message = 'Không tìm thấy vé') => ({
  session_id: 'session-1', status: 'DONE', ticket: null,
  result: { session_id: 'session-1', result: 'FAIL', fail_code: code, fail_message: message,
    latency: { qr_ticket_ms: null, db_lookup_ms: 0, qr_identity_ms: null, text_match_ms: null, liveness_ms: null, face_verify_ms: null, total_ms: 1.25 } },
});

interface FixtureOptions { ticket?: unknown; create?: unknown; getStatus?: string; httpError?: number; errorCode?: string; delayMs?: number; invalidJson?: boolean; dropBody?: boolean }
async function fixture(t: TestContext, options: FixtureOptions = {}) {
  const calls: { method: string; path: string; contentType: string; body: string }[] = [];
  let received!: () => void;
  const ticketReceived = new Promise<void>((resolve) => { received = resolve; });
  const server = createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(Buffer.from(chunk));
    const body = Buffer.concat(chunks).toString('utf8');
    const path = req.url ?? '';
    calls.push({ method: req.method ?? '', path, contentType: req.headers['content-type'] ?? '', body });
    res.setHeader('content-type', 'application/json');
    if (req.method === 'POST' && path === '/api/v1/sessions') { res.statusCode = 201; res.end(JSON.stringify(options.create ?? session)); return; }
    if (req.method === 'GET' && path === '/api/v1/sessions/session-1') {
      if (options.httpError) { res.statusCode = options.httpError; res.end(JSON.stringify({ error: { code: options.errorCode, message: 'private diagnostic must not reach UI' } })); return; }
      res.end(JSON.stringify({ ...session, status: options.getStatus ?? 'CREATED' })); return;
    }
    if (req.method === 'POST' && path === '/api/v1/sessions/session-1/ticket') {
      received();
      if (options.dropBody) { res.write('{"session_id":'); setTimeout(() => res.destroy(), 10); return; }
      if (options.delayMs) await new Promise((resolve) => setTimeout(resolve, options.delayMs));
      res.end(options.invalidJson ? '{bad json' : JSON.stringify(options.ticket ?? accepted)); return;
    }
    res.statusCode = 404; res.end('{}');
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); return new Promise<void>((resolve) => server.close(() => resolve())); });
  const address = server.address();
  assert.ok(address && typeof address !== 'string');
  const baseUrl = `http://127.0.0.1:${address.port}/api/v1`;
  return { api: new TicketBackendApi({ baseUrl }), baseUrl, calls, ticketReceived };
}

test('manual ticket uses a real session and multipart form, never JSON or URL query', async (t) => {
  const { api, calls } = await fixture(t, { ticket: { ...accepted, ticket: { ...accepted.ticket, ticket_id: 'TK +&0001' } } });
  const created = await api.createSession();
  assert.equal(created.source, 'backend'); assert.equal(created.demo, true);
  assert.equal(created.sessionId, 'session-1'); assert.equal(created.expiresAt, session.expires_at);
  const result = await api.verifyTicket(created.sessionId, { kind: 'manual-ticket', ticketCode: ' TK +&0001 ' });
  assert.equal(result.ticketStatus, 'PASSED'); assert.equal(result.finalDecision, null);
  assert.equal(result.allowedNext, 'identity'); assert.deepEqual(result.ticket, { ticketId: 'TK +&0001', departureTime: '2026-12-01T12:00:00' });
  const post = calls.find((call) => call.path.endsWith('/ticket'));
  assert.ok(post); assert.equal(post.method, 'POST'); assert.match(post.contentType, /^multipart\/form-data; boundary=/);
  const data = await new Request('http://fixture.local', { method: 'POST', headers: { 'content-type': post.contentType }, body: post.body }).formData();
  assert.equal(data.get('ticket_code'), 'TK +&0001'); assert.equal([...data.keys()].length, 1);
  assert.ok(calls.every((call) => !call.path.includes('finalize')));
});

for (const [code, message] of [
  ['TICKET_NOT_FOUND', 'Không tìm thấy vé'], ['TICKET_TIME_INVALID', 'Vé không hợp lệ theo thời gian'],
  ['TICKET_INVALID_STATUS', 'Vé đã bị hủy hoặc không còn hiệu lực'],
]) {
  test(`HTTP 200 ${code} reaches Result as Backend FAIL with its reason and measured latency`, async (t) => {
    const { api } = await fixture(t, { ticket: failure(code, message) });
    const controller = new VerificationController(api);
    assert.equal(await controller.start(), true); assert.equal(await controller.verify(input), true);
    const result = controller.getSnapshot().session;
    assert.equal(result?.currentStep, 'result'); assert.equal(result?.sessionStatus, 'COMPLETED');
    assert.equal(result?.finalDecision, 'FAIL'); assert.equal(result?.errorCode, code); assert.equal(result?.failMessage, message);
    assert.equal(result?.ticketStatus, 'FAILED'); assert.equal(result?.retry.allowed, false);
    assert.deepEqual(result?.latency.find((metric) => metric.name === 'db_lookup_ms'), { name: 'db_lookup_ms', valueMs: 0 });
    assert.equal(await controller.next(), false);
  });
}

test('empty input and mock markers never submit a real ticket', async (t) => {
  const { api, calls } = await fixture(t); await api.createSession();
  await assert.rejects(api.verifyTicket('session-1', { kind: 'manual-ticket', ticketCode: '  ' }), { code: 'INVALID_REQUEST' });
  await assert.rejects(api.verifyTicket('session-1', { kind: 'mock-marker' }), { code: 'INVALID_REQUEST' });
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 0);
});

test('double submit is locked by the controller while the real ticket request is pending', async (t) => {
  const { api, calls } = await fixture(t, { delayMs: 20 }); const controller = new VerificationController(api);
  await controller.start(); const first = controller.verify(input); const second = controller.verify(input);
  assert.equal(await second, false); assert.equal(await first, true);
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 1);
  assert.equal(controller.getSnapshot().session?.finalDecision, null);
});

test('an unexpectedly accepted session without a local submission cannot accept the current input', async (t) => {
  const { api, calls } = await fixture(t, { getStatus: 'TICKET_OK' }); await api.createSession();
  await assert.rejects(api.verifyTicket('session-1', input), { code: 'INVALID_STATE' });
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 0);
});

test('retry reconciles the original ambiguous submission once the Backend reports TICKET_OK', async (t) => {
  const options: FixtureOptions = { delayMs: 200 };
  const { baseUrl, calls } = await fixture(t, options); const api = new TicketBackendApi({ baseUrl, requestTimeoutMs: 80 });
  await api.createSession(); await assert.rejects(api.verifyTicket('session-1', input), { code: 'REQUEST_TIMEOUT' });
  options.getStatus = 'TICKET_OK';
  const result = await api.resumeSession('session-1');
  assert.equal(result.ticketStatus, 'PASSED'); assert.equal(result.finalDecision, null); assert.equal(result.ticket, undefined);
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 1);
});

test('CREATED after an ambiguous POST never causes a duplicate non-idempotent submission', async (t) => {
  const { baseUrl, calls } = await fixture(t, { delayMs: 200 }); const api = new TicketBackendApi({ baseUrl, requestTimeoutMs: 80 });
  await api.createSession(); await assert.rejects(api.verifyTicket('session-1', input), { code: 'REQUEST_TIMEOUT' });
  await assert.rejects(api.verifyTicket('session-1', input), { code: 'INVALID_STATE' });
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 1);
});

test('reconciliation refuses a different code from the original ambiguous submission', async (t) => {
  const options: FixtureOptions = { delayMs: 200 };
  const { baseUrl, calls } = await fixture(t, options); const api = new TicketBackendApi({ baseUrl, requestTimeoutMs: 80 });
  await api.createSession(); await assert.rejects(api.verifyTicket('session-1', input), { code: 'REQUEST_TIMEOUT' });
  options.getStatus = 'TICKET_OK';
  await assert.rejects(api.verifyTicket('session-1', { kind: 'manual-ticket', ticketCode: 'TK9999' }), { code: 'INVALID_STATE' });
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 1);
});

test('a lost terminal response requires Start Over, never fabricated FAIL or replay', async (t) => {
  const { api, calls } = await fixture(t, { getStatus: 'DONE' }); await api.createSession();
  await assert.rejects(api.verifyTicket('session-1', input), { code: 'INVALID_STATE' });
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 0);
});

for (const [status, backendCode, expectedCode] of [
  [404, 'SESSION_NOT_FOUND', 'INVALID_SESSION'], [410, 'SESSION_EXPIRED', 'SESSION_EXPIRED'],
  [409, 'INVALID_STATE', 'INVALID_STATE'], [422, 'INVALID_REQUEST', 'INVALID_REQUEST'], [503, 'INTERNAL_ERROR', 'SERVICE_UNAVAILABLE'],
] as const) {
  test(`HTTP ${status} ${backendCode} is a technical issue, not verification FAIL`, async (t) => {
    const { api } = await fixture(t, { httpError: status, errorCode: backendCode });
    const controller = new VerificationController(api); await controller.start();
    assert.equal(await controller.verify(input), false);
    assert.equal(controller.getSnapshot().issue?.code, expectedCode);
    assert.equal(controller.getSnapshot().session?.finalDecision, null);
    assert.doesNotMatch(controller.getSnapshot().issue?.message ?? '', /private diagnostic/);
  });
}

for (const [name, ticket] of [
  ['wrong outer session', { ...accepted, session_id: 'other' }],
  ['missing ticket', { ...accepted, ticket: null }],
  ['mismatched ticket preview', { ...accepted, ticket: { ...accepted.ticket, ticket_id: 'TK9999' } }],
  ['unknown status', { ...accepted, status: 'PASS' }],
  ['missing result field', { session_id: 'session-1', status: 'TICKET_OK', ticket: accepted.ticket }],
  ['premature PASS', { ...failure(), result: { ...failure().result, result: 'PASS' } }],
  ['wrong inner session', { ...failure(), result: { ...failure().result, session_id: 'other' } }],
  ['negative latency', { ...failure(), result: { ...failure().result, latency: { ...failure().result.latency, total_ms: -1 } } }],
] as const) {
  test(`malformed ticket response (${name}) fails closed`, async (t) => {
    const { api } = await fixture(t, { ticket }); await api.createSession();
    await assert.rejects(api.verifyTicket('session-1', input), { code: 'INVALID_RESPONSE' });
  });
}

test('invalid JSON is a response error without leaking response content', async (t) => {
  const { api } = await fixture(t, { invalidJson: true }); await api.createSession();
  await assert.rejects(api.verifyTicket('session-1', input), { code: 'INVALID_RESPONSE' });
});

test('a dropped HTTP 200 body is recoverable by state reconciliation, never a second POST', async (t) => {
  const options: FixtureOptions = { dropBody: true };
  const { api, calls } = await fixture(t, options); await api.createSession();
  await assert.rejects(api.verifyTicket('session-1', input), { code: 'NETWORK_ERROR' });
  options.getStatus = 'TICKET_OK';
  const result = await api.resumeSession('session-1');
  assert.equal(result.ticketStatus, 'PASSED'); assert.equal(result.finalDecision, null);
  assert.equal(calls.filter((call) => call.path.endsWith('/ticket')).length, 1);
});

test('network failure while creating a session requires explicit restart without a fabricated FAIL', async () => {
  const api = new TicketBackendApi({ baseUrl: 'http://127.0.0.1:1/api/v1' });
  await assert.rejects(api.createSession(), { code: 'SESSION_CREATION_UNCERTAIN' });
});

test('aborting/resetting while POST is pending discards its late decision', async (t) => {
  const { api, ticketReceived } = await fixture(t, { ticket: failure(), delayMs: 40 });
  const controller = new VerificationController(api); assert.equal(await controller.start(), true); const pending = controller.verify(input);
  await ticketReceived; controller.cancel(); assert.equal(await pending, false);
  assert.equal(controller.getSnapshot().session, null); assert.equal(controller.getSnapshot().request, null);
});

test('request timeout is technical and does not accept late ticket output', async (t) => {
  const { baseUrl } = await fixture(t, { delayMs: 60 }); const api = new TicketBackendApi({ baseUrl, requestTimeoutMs: 20 });
  await api.createSession(); await assert.rejects(api.verifyTicket('session-1', input), { code: 'REQUEST_TIMEOUT' });
});

test('out-of-order downstream operations never call mock, finalize or send payloads', async (t) => {
  const { api, calls } = await fixture(t); await api.createSession();
  const image = { kind: 'qr-image', image: new Blob(['fixture'], { type: 'image/jpeg' }) } as const;
  await assert.rejects(api.verifyIdentity('session-1', image), { code: 'STEP_NOT_ALLOWED' });
  await assert.rejects(api.verifyFaceAndLiveness('session-1', { kind: 'face-image', image: image.image }), { code: 'STEP_NOT_ALLOWED' });
  await assert.rejects(api.getSessionResult('session-1'), { code: 'RESULT_NOT_READY' });
  await api.cancelSession('session-1');
  await assert.rejects(api.verifyTicket('session-1', input), { code: 'INVALID_SESSION' });
  assert.equal(calls.length, 1);
});

test('manual input exposes an associated label, required text field and submit action for keyboard use', () => {
  const html = renderToStaticMarkup(createElement(ManualTicketInput, manualProps));
  assert.match(html, /<form/); assert.match(html, /name="ticket_code"/); assert.match(html, /required=""/);
  const labelId = html.match(/<label for="([^"]+)"/);
  assert.ok(labelId); assert.ok(html.includes(`id="${labelId[1]}"`));
  assert.match(html, /type="submit"/); assert.match(html, /value="TK0001"/);
  assert.match(html, /autoComplete="off"/i);
});

test('manual input blocks empty or busy submissions instead of sending an invalid ticket', () => {
  for (const props of [{ ...manualProps, value: '  ' }, { ...manualProps, busy: true }, { ...manualProps, canSubmit: false }]) {
    const html = renderToStaticMarkup(createElement(ManualTicketInput, props));
    assert.match(html, /<button[^>]*disabled=""/);
  }
  const busyHtml = renderToStaticMarkup(createElement(ManualTicketInput, { ...manualProps, busy: true }));
  assert.match(busyHtml, /<input[^>]*disabled=""/);
});

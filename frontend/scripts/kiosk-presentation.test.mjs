import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
import { fileURLToPath, URL } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const vite = await createServer({ root, appType: 'custom', server: { middlewareMode: true, hmr: false } });
after(() => vite.close());
const load = async (path) => (await vite.ssrLoadModule(`/src/${path}`)).default;
const BackendVerificationApi = (await vite.ssrLoadModule('/src/api/BackendVerificationApi.ts')).BackendVerificationApi;
const finalResult = (await vite.ssrLoadModule('/src/api/backendMapping.ts')).finalResult;
const KioskHeader = await load('components/KioskHeader.tsx');
const KioskLayout = await load('components/KioskLayout.tsx');
const WelcomePage = await load('pages/Welcome.tsx');
const TicketScanPage = await load('pages/ScanTicket.tsx');
const IdentityScanPage = await load('pages/ScanIdentity.tsx');
const FaceVerifyPage = await load('pages/FaceCapture.tsx');
const ResultPage = await load('pages/Result.tsx');

const backendStep = {
  status: 'PASSED', demo: false, hideVerify: true, hideCancel: true,
  label: '', issue: null, busy: false, canVerify: false, canRetry: false, canShowResult: false,
  onVerify() {}, onRetry() {}, onShowResult() {}, onCancel() {},
};

test('explicit REAL test build marks Backend sessions as non-demo without changing the API request', async (t) => {
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url) => {
    calls.push(url);
    return new globalThis.Response(JSON.stringify({
      session_id: '0123456789abcdef0123456789abcdef', status: 'CREATED',
      created_at: '2026-11-30T09:00:00Z', expires_at: '2026-11-30T09:02:00Z',
    }), { status: 201, headers: { 'content-type': 'application/json' } });
  });
  const session = await new BackendVerificationApi({ demo: false }).createSession();
  assert.equal(session.source, 'backend');
  assert.equal(session.demo, false);
  const finished = finalResult({
    session_id: session.sessionId, result: 'PASS', fail_code: null, fail_message: null,
    latency: { qr_ticket_ms: 1, db_lookup_ms: 1, qr_identity_ms: 1, text_match_ms: 1,
      liveness_ms: 1, face_verify_ms: 1, total_ms: 6 },
  }, session, 'face');
  assert.equal(finished.demo, false);
  assert.deepEqual(calls, ['/api/v1/sessions']);
});

test('backend identity success omits the empty passenger placeholder and does not claim MOCK', () => {
  const html = renderToStaticMarkup(createElement(IdentityScanPage, { verification: backendStep, showPreviewNote: false, showPassengerPlaceholder: false }));
  assert.match(html, /Đã đối chiếu với vé/);
  assert.doesNotMatch(html, /MOCK|DEMO|mô phỏng|Chưa có thông tin hành khách|Họ và tên/);
});

test('production pages omit development notes while preserving guidance and result', () => {
  const welcome = renderToStaticMarkup(createElement(WelcomePage, { disclaimer: null }));
  const ticket = renderToStaticMarkup(createElement(TicketScanPage, { verification: backendStep }));
  const face = renderToStaticMarkup(createElement(FaceVerifyPage, { verification: backendStep, showPreviewNote: false }));
  const result = renderToStaticMarkup(createElement(ResultPage, {
    result: { status: 'PASS', demo: false, message: '' }, onStartOver() {}, showIntro: false,
  }));
  assert.doesNotMatch(welcome, /MOCK|DEMO|Chưa nghiệm thu/);
  assert.doesNotMatch(ticket, /MOCK|DEMO/);
  assert.doesNotMatch(face, /MOCK|DEMO/);
  assert.match(face, /chớp mắt vài lần/);
  assert.doesNotMatch(result, /DEMO|Kết quả minh họa|Kết quả xác thực được hiển thị/);
  assert.match(result, /PASS/);
});

test('clean layout omits empty status and footer note with no dangling aria reference', () => {
  const header = renderToStaticMarkup(createElement(KioskHeader, { subtitle: 'Xác thực hành khách', status: null }));
  const layout = renderToStaticMarkup(createElement(KioskLayout, {
    header: { subtitle: 'Xác thực hành khách', status: null }, footerNote: null,
    children: createElement('div', null, 'Nội dung'),
  }));
  assert.doesNotMatch(header, /Bản xem trước|mô phỏng/);
  assert.doesNotMatch(layout, /navigation-note|footer-note|Bản xem trước/);
});

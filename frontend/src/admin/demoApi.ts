import type { AdminOutcome, AdminReadApi, AdminSession, DemoMode } from './types.ts';

const outcomes: AdminOutcome[] = ['PASS', 'PASS', 'FAIL', 'PASS', 'PENDING', 'PASS', 'ERROR', 'PASS'];
const failureReasons = [
  { code: 'TICKET_INVALID_STATUS', message: 'Vé đã bị hủy hoặc không còn hiệu lực', category: 'business' as const },
  { code: 'LIVENESS_FAIL', message: 'Không đạt yêu cầu kiểm tra sống', category: 'business' as const },
  { code: 'FACE_MISMATCH', message: 'Khuôn mặt không khớp dữ liệu tham chiếu', category: 'business' as const },
];
const technicalReasons = [
  { code: 'QR_UNREADABLE', message: 'Không đọc được mã QR. Cần chụp lại.', category: 'technical' as const },
  { code: 'LIVENESS_INSUFFICIENT_DATA', message: 'Chưa đủ dữ liệu kiểm tra sống. Cần thu lại.', category: 'technical' as const },
  { code: 'FACE_NOT_DETECTED', message: 'Chưa phát hiện khuôn mặt. Cần chụp lại.', category: 'technical' as const },
  { code: 'MULTIPLE_FACES', message: 'Có nhiều khuôn mặt trong ảnh. Cần chụp lại.', category: 'technical' as const },
];
/** Entirely synthetic records, never populated by passenger camera or the real verification adapter. */
const records: AdminSession[] = Array.from({ length: 36 }, (_, i) => {
  const day = i < 24 ? '25' : '24'; const index = i % 24; const outcome = outcomes[i % outcomes.length];
  const issue = outcome === 'FAIL' ? failureReasons[Math.floor(i / 8) % 3] : outcome === 'ERROR' ? technicalReasons[Math.floor(i / 8) % 4] : null;
  const done = outcome === 'PASS' || outcome === 'FAIL';
  const ticketFailed = issue?.code === 'TICKET_INVALID_STATUS'; const liveFailed = issue?.code === 'LIVENESS_FAIL';
  return { id: `DEMO-202611${day}-${String(i + 1).padStart(3, '0')}`, source: 'demo',
    createdAt: `2026-11-${day}T${String(8 + Math.floor(index / 3)).padStart(2, '0')}:${String(index % 3 * 20).padStart(2, '0')}:00+07:00`,
    kiosk: `KIOSK-0${i % 3 + 1}`, ticketCode: `DEMO-TK${String(i + 1).padStart(6, '0')}`, outcome, issue,
    steps: outcome === 'ERROR' ? issue?.code === 'QR_UNREADABLE' ? { ticket: 'ERROR', identity: 'IDLE', liveness: 'IDLE', face: 'IDLE' }
      : issue?.code === 'LIVENESS_INSUFFICIENT_DATA' ? { ticket: 'PASSED', identity: 'PASSED', liveness: 'ERROR', face: 'IDLE' }
      : { ticket: 'PASSED', identity: 'PASSED', liveness: 'PASSED', face: 'ERROR' }
      : outcome === 'PENDING' ? { ticket: 'PASSED', identity: 'PASSED', liveness: 'PENDING', face: 'IDLE' }
      : { ticket: ticketFailed ? 'FAILED' : 'PASSED', identity: ticketFailed ? 'IDLE' : 'PASSED',
        liveness: ticketFailed ? 'IDLE' : liveFailed ? 'FAILED' : 'PASSED', face: ticketFailed || liveFailed ? 'IDLE' : outcome === 'FAIL' ? 'FAILED' : 'PASSED' },
    latency: { qr_ticket_ms: i === 0 ? 0 : 35 + i * 2, db_lookup_ms: outcome === 'ERROR' ? null : 18 + i,
      qr_identity_ms: ticketFailed || outcome === 'ERROR' ? null : 42 + i,
      text_match_ms: ticketFailed || outcome === 'ERROR' ? null : 12 + i,
      liveness_ms: done && !ticketFailed ? 430 + i * 9 : null,
      face_verify_ms: done && !ticketFailed && !liveFailed ? 310 + i * 7 : null,
      total_ms: done ? 1120 + i * 23 : null },
  };
});
export function createAdminDemoApi(mode: DemoMode = 'normal', delayMs = 180): AdminReadApi {
  const load = (signal?: AbortSignal): Promise<AdminSession[]> => new Promise((resolve, reject) => {
    const cancelled = () => { clearTimeout(timer); reject(new DOMException('Request cancelled', 'AbortError')); };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', cancelled);
      if (mode === 'error') reject(new Error('DEMO_SOURCE_ERROR'));
      else resolve(mode === 'empty' ? [] : structuredClone(records));
    }, delayMs);
    if (signal?.aborted) cancelled(); else signal?.addEventListener('abort', cancelled, { once: true });
  });
  return { listSessions: load, getSession: async (id, signal) => (await load(signal)).find((s) => s.id === id) ?? null };
}

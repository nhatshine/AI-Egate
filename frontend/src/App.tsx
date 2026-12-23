import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import KioskLayout from './components/KioskLayout';
import WelcomePage from './pages/Welcome';
import TicketScanPage from './pages/ScanTicket';
import IdentityScanPage from './pages/ScanIdentity';
import FaceVerifyPage from './pages/FaceCapture';
import ResultPage from './pages/Result';
import type { VerificationApi, VerificationStep } from './api/types';
import { finalReasonForCode } from './api/errorMapping';
import { mapLatency } from './api/latencyMapping';
import { useSession } from './hooks/useSession';
import { canContinue, canRetry, stepFailed, stepPassed } from './state/verificationReducer';
import type { VerificationStepControlsProps } from './components/VerificationStepControls';
import ErrorMessage from './components/ErrorMessage';
import KioskButton from './components/KioskButton';
import LoadingState from './components/LoadingState';
import LatencyPanel from './components/LatencyPanel';
import { useCamera } from './hooks/useCamera';
import { useFrameCapture } from './hooks/useFrameCapture';
import CameraVideo from './components/CameraVideo';
import CameraControls from './components/CameraControls';
import type { CameraMode, CameraProvider } from './camera/types';
import type { CameraPresentation } from './components/CameraFrame';
import ManualTicketInput from './components/ManualTicketInput';
import ImageVerificationControls from './components/ImageVerificationControls';
import FrameBurstMetrics from './components/FrameBurstMetrics';
import { useFrameBurst } from './hooks/useFrameBurst';
import { useEvidenceSubmission } from './hooks/useEvidenceSubmission';
import { recoveryActionFor } from './api/errorMapping';

export interface AppProps {
  api: VerificationApi;
  cameraProvider?: CameraProvider;
  developerControls?: ReactNode;
  technicalMode?: boolean;
  /** Chỉ truyền panel với dữ liệu/quyền đã được lớp tích hợp kiểm tra. */
  technicalPanel?: ReactNode;
  /** Development Backend integration; never silently mix in mock decisions. */
  backendTicket?: boolean;
  production?: boolean;
  /** Presentation only. The deployment operator chooses a matching STUB or REAL test bundle. */
  testMode?: 'stub' | 'real-test';
}

export default function App({ api, cameraProvider, developerControls, technicalMode = false, technicalPanel, backendTicket = false, production = false, testMode = 'stub' }: AppProps) {
  const { state, controller } = useSession(api);
  const { session, request, issue } = state;
  const screen = session?.currentStep ?? 'welcome';
  const mode: CameraMode = screen === 'ticket' ? 'TICKET_QR' : screen === 'identity' ? 'IDENTITY_QR' : screen === 'face' ? 'FACE' : 'IDLE';
  const camera = useCamera({ sessionId: session?.sessionId ?? null, active: session?.sessionStatus === 'ACTIVE', mode }, cameraProvider);
  const capture = useFrameCapture(camera.provider, `${state.generation}:${session?.sessionId ?? ''}:${mode}`, camera.state.stream);
  const burst = useFrameBurst(camera.provider, capture.videoRef, `${state.generation}:${session?.sessionId ?? ''}:${mode}`, camera.state.stream);
  const evidence = useEvidenceSubmission(state, controller, capture, burst);
  const pageRoot = useRef<HTMLDivElement>(null);
  const previousScreen = useRef(screen);
  const [ticketCode, setTicketCode] = useState('');
  const [ticketSubmitted, setTicketSubmitted] = useState(false);
  const input = backendTicket ? { kind: 'manual-ticket' as const, ticketCode } : { kind: 'mock-marker' as const };
  const clearTicket = () => { setTicketCode(''); setTicketSubmitted(false); };
  const stopCapture = () => { evidence.cancel(); burst.cancel(); camera.stopCamera(); };
  const startOver = () => { clearTicket(); stopCapture(); controller.startOver(); };
  const cancel = () => { clearTicket(); stopCapture(); controller.cancel(); };
  const back = () => { clearTicket(); stopCapture(); controller.back(); };
  const busy = request !== null || evidence.acquiring || burst.running;
  const uncertainCreation = issue?.code === 'SESSION_CREATION_UNCERTAIN';

  useEffect(() => {
    if (previousScreen.current !== screen) {
      pageRoot.current?.querySelector('h1')?.focus();
      previousScreen.current = screen;
    }
  }, [screen]);

  useEffect(() => {
    if (session?.sessionStatus === 'EXPIRED') { setTicketCode(''); setTicketSubmitted(false); }
    else if (!request && (issue && recoveryActionFor(issue) === 'capture' || !issue && session?.ticketStatus === 'IDLE')) setTicketSubmitted(false);
  }, [session?.sessionStatus, session?.ticketStatus, issue, request]);

  useEffect(() => {
    if (issue?.code === 'SESSION_EXPIRED' || issue?.code === 'INVALID_SESSION') camera.stopCamera();
  }, [issue?.code, camera.stopCamera]);

  useEffect(() => {
    // Also clear raw input when a business FAIL navigates directly to Result.
    if (screen !== 'ticket') { setTicketCode(''); setTicketSubmitted(false); }
  }, [screen]);

  const controlsFor = (step: VerificationStep): VerificationStepControlsProps => ({
    status: session?.[`${step}Status`] ?? 'IDLE',
    demo: !backendTicket, hideVerify: backendTicket, hideCancel: backendTicket,
    label: step === 'ticket' ? 'Mock Scan / Verify' : step === 'identity' ? 'Mock Verify Identity' : 'Mock Face & Liveness',
    issue: backendTicket ? null : issue, busy, canVerify: !busy && !issue && session?.sessionStatus === 'ACTIVE'
      && ['IDLE', 'SCANNING'].includes(session[`${step}Status`]),
    canRetry: canRetry(state), canShowResult: !backendTicket && !!session && session.sessionStatus === 'ACTIVE' && stepFailed(session, step),
    onVerify: () => { void controller.verify(input); }, onRetry: () => { void controller.retry(input); },
    onShowResult: () => { void controller.showResult(); }, onCancel: cancel,
  });
  const phase = screen === 'face' ? session?.livenessStatus === 'PASSED' ? 'face' : 'liveness' : screen === 'identity' ? 'identity' : 'ticket';
  const cameraView: CameraPresentation = {
    preview: <CameraVideo camera={camera.state} videoRef={capture.videoRef} onReady={capture.setReady} mirrored={mode === 'FACE'} />,
    controls: session?.sessionStatus === 'ACTIVE' ? <><CameraControls camera={camera.state}
      canCapture={capture.ready && camera.state.status === 'READY' && !busy && !capture.capturing}
      capturing={capture.capturing} metadata={backendTicket ? null : capture.metadata} captureIssue={backendTicket ? null : capture.issue}
      showCapture={!backendTicket}
      note={production ? null : backendTicket ? 'Ảnh chỉ gửi tới Backend cùng hệ thống, không lưu ảnh tại Kiosk. QR không lật; Face chỉ lật preview, canvas giữ hướng gốc.' : undefined}
      onStart={(deviceId) => { if (!controller.ensureActive()) return; evidence.cancel(); burst.cancel(); void camera.startCamera(deviceId); }} onStop={stopCapture} onCapture={() => { void capture.capture(); }} />
      {backendTicket && <ImageVerificationControls phase={phase} ready={capture.ready && camera.state.status === 'READY'} busy={busy}
        accepted={screen !== 'face' && !!session && session[`${screen === 'identity' ? 'identity' : 'ticket'}Status`] === 'PASSED'}
        collecting={burst.running} progress={burst.progress} issue={issue} notice={evidence.notice ?? capture.issue?.message ?? burst.issue?.message}
        onCapture={() => { clearTicket(); void evidence.submit(); }} onReconcile={() => { void controller.reconcile(); }} onCancel={cancel} />}
      {backendTicket && technicalMode && <FrameBurstMetrics measurement={burst.measurement} />}
    </> : null,
  };
  const content = screen === 'welcome' ? <WelcomePage
    disclaimer={production ? null : backendTicket ? 'TÍCH HỢP / DEMO · Gửi ảnh QR, kiểm tra sống và khuôn mặt qua Backend trên dữ liệu thử. Chưa nghiệm thu REAL; kết quả không cấp quyền đi qua cửa. Chỉ dùng dữ liệu được phép.' : undefined}
    feedback={request || issue ? <>
    {request && <><LoadingState title={backendTicket ? 'Đang tạo phiên với Backend…' : 'Đang tạo phiên MOCK…'} /><KioskButton variant="outline" size="compact" onClick={cancel}>Cancel</KioskButton></>}
    {issue && <ErrorMessage title="Thông báo phiên" message={issue.message} />}
  </> : undefined} />
    : screen === 'ticket' ? <TicketScanPage verification={controlsFor('ticket')} camera={cameraView} ticket={session?.ticket}
      manualEntry={backendTicket && !production ? <details className="manual-ticket-fallback"><summary>Nhập mã vé thủ công · thử nghiệm</summary><ManualTicketInput value={ticketCode} onChange={setTicketCode}
        canSubmit={!busy && (!issue || recoveryActionFor(issue) === 'capture') && session?.sessionStatus === 'ACTIVE' && session.ticketStatus !== 'PASSED'} busy={busy} disabled={ticketSubmitted || session?.ticketStatus === 'PASSED' || session?.sessionStatus !== 'ACTIVE'}
        onSubmit={() => { if (evidence.locked()) return; if (issue && !controller.prepareRetry()) return; setTicketSubmitted(true); void controller.verify(input); }} /></details> : undefined} />
    : screen === 'identity' ? <IdentityScanPage verification={controlsFor('identity')} camera={cameraView} showPreviewNote={!production} showPassengerPlaceholder={!production} />
    : screen === 'face' ? <FaceVerifyPage verification={controlsFor('face')} livenessStatus={session?.livenessStatus} camera={cameraView} showPreviewNote={!production} />
    : <ResultPage result={session?.finalDecision ? {
      status: session.finalDecision, demo: session.source === 'mock' || session.demo === true,
      message: session.source === 'mock' ? 'Quyết định do Mock Backend trả về; không có giá trị xác thực hành khách thật.'
        : session.demo ? 'Kết quả kiểm thử STUB do Backend trả về.' : '',
      reason: session.finalDecision === 'FAIL' ? { message: session.failMessage ?? finalReasonForCode(session.errorCode), code: session.errorCode ?? undefined } : undefined,
    } : null} onStartOver={startOver} showIntro={!production} />;
  const completedSteps = session ? (['ticket', 'identity', 'face'] as const).filter((step) => stepPassed(session, step)) : [];
  const errorSteps = session ? (['ticket', 'identity', 'face'] as const).filter((step) => stepFailed(session, step) || screen === step && !!issue) : [];

  return (
    <KioskLayout
      header={{ subtitle: production ? 'Xác thực hành khách' : undefined,
        status: production ? testMode === 'real-test'
          ? { status: 'idle', label: 'Kiểm thử REAL', announce: false }
          : { status: 'warning', label: 'STUB · Dữ liệu thử', announce: false }
          : { status: 'warning', label: backendTicket ? 'Backend · Tích hợp DEMO' : 'MOCK / DEMO · Không xác thực thật', announce: false },
        onStartOver: screen === 'welcome' && !busy && !uncertainCreation ? undefined : startOver }}
      progress={screen === 'welcome' ? null : { currentStep: screen, completedSteps, errorSteps }}
      footerNote={production ? null : backendTicket ? 'DEMO · Chỉ gửi ảnh khi bạn chọn xác thực. Ảnh không lưu tại Kiosk. Cancel/Start Over hủy tại giao diện; phiên Backend tự hết hạn.'
        : screen === 'welcome' ? 'MOCK / DEMO · Start tạo phiên mô phỏng. Camera chỉ bật khi bạn chọn; không lưu hoặc gửi hình ảnh.'
        : screen === 'ticket' ? 'MOCK / DEMO · Continue chỉ mở sau Ticket PASSED. Back hủy phiên và về Welcome.'
        : 'MOCK / DEMO · Continue theo kết quả adapter. Back đang khóa; dùng Start Over để tạo luồng mới.'}
      backAction={{ disabled: busy || screen !== 'ticket', onClick: back }}
      continueAction={{
        label: screen === 'welcome' ? 'Start Verification' : request?.kind === 'result' ? 'Đang lấy kết quả…' : 'Continue',
        loading: screen === 'welcome' && busy || request?.kind === 'result',
        disabled: screen === 'welcome' ? busy || uncertainCreation : busy || !canContinue(state),
        onClick: () => {
          if (screen === 'ticket' && canContinue(state)) clearTicket();
          void (screen === 'welcome' ? controller.start() : controller.next());
        },
      }}
    >
      <div ref={pageRoot} className="kiosk-screen" data-screen={screen}>
        {content}
        {session?.sessionStatus === 'EXPIRED' && issue && <div className="page-error"><ErrorMessage title="Phiên không còn hiệu lực" message={issue.message} /></div>}
        {developerControls}
        {screen !== 'welcome' && technicalMode && <aside className="page-technical-slot" aria-label="Thông tin kỹ thuật">
          <LatencyPanel metrics={mapLatency(session?.latency ?? [])} demo={session?.source === 'mock' || session?.demo === true}
            note={backendTicket ? 'DEMO · Số đo Backend trả về trên dữ liệu mẫu. Chỉ hiện số đã được cung cấp; không tự tính tổng.' : 'DEMO · Fixture từ adapter, không phải số đo thật.'} />
          {technicalPanel}
        </aside>}
      </div>
    </KioskLayout>
  );
}

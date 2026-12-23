import { issueForCode, mapVerificationError, VerificationError } from '../api/errorMapping.ts';
import type { VerificationIssue } from '../api/errorMapping.ts';
import { validateResponse } from '../api/validation.ts';
import type { FacePhase, VerificationApi, VerificationInput, VerificationResponse, VerificationStep } from '../api/types.ts';
import {
  canContinue, canEnterStep, canRetry, createInitialState, stepFailed, stepPassed, stepStatusFor, verificationReducer,
} from './verificationReducer.ts';
import type { RequestToken, VerificationAction, VerificationState } from './verificationReducer.ts';

/** Một owner cho request/session. Không có HTTP, dữ liệu camera hoặc luật xác thực tại đây. */
export interface SessionClock {
  now(): number;
  setTimer(callback: () => void, ms: number): ReturnType<typeof setTimeout>;
  clearTimer(timer: ReturnType<typeof setTimeout>): void;
}
const defaultClock: SessionClock = { now: () => Date.now(), setTimer: (fn, ms) => setTimeout(fn, ms), clearTimer: (timer) => clearTimeout(timer) };
export class VerificationController {
  private state: VerificationState = createInitialState();
  private sequence = 0;
  private active: { token: RequestToken; abort: AbortController } | null = null;
  private readonly listeners = new Set<() => void>();
  private readonly api: VerificationApi;
  private readonly clock: SessionClock;
  private expiry: ReturnType<typeof setTimeout> | null = null;

  constructor(api: VerificationApi, clock: SessionClock = defaultClock) { this.api = api; this.clock = clock; }
  getSnapshot = () => this.state;
  ensureActive = (): boolean => {
    const session = this.state.session;
    if (!session || session.sessionStatus !== 'ACTIVE') return false;
    if (session.expiresAt && Date.parse(session.expiresAt) <= this.clock.now()) { this.expireSession(); return false; }
    return true;
  };
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };

  private dispatch(action: VerificationAction) {
    const next = verificationReducer(this.state, action);
    if (next !== this.state) { this.state = next; this.listeners.forEach((listener) => listener()); }
  }

  start = async (): Promise<boolean> => {
    if (this.active || this.state.session || this.state.issue?.code === 'SESSION_CREATION_UNCERTAIN') return false;
    return this.request('create', undefined, (signal) => this.api.createSession(signal));
  };

  beginStep = (phase?: FacePhase): boolean => {
    const step = this.state.session?.currentStep;
    if (!step || step === 'result') return false;
    const previous = this.state;
    this.dispatch({ type: 'BEGIN_STEP', step, phase });
    return this.state !== previous;
  };

  verify = async (input: VerificationInput = { kind: 'mock-marker' }): Promise<boolean> => {
    const session = this.state.session;
    const phase = input.kind === 'liveness-frames' ? 'liveness' : input.kind === 'face-image' ? 'face' : undefined;
    if (this.active || !session || session.currentStep === 'result' || this.state.issue
      || !canEnterStep(session, session.currentStep) || !['IDLE', 'SCANNING'].includes(stepStatusFor(session, session.currentStep, phase))
      || phase === 'face' && session.livenessStatus !== 'PASSED') return false;
    const step = session.currentStep;
    this.beginStep(phase);
    return this.request('step', step, (signal) => step === 'ticket' ? this.api.verifyTicket(session.sessionId, input, signal)
      : step === 'identity' ? this.api.verifyIdentity(session.sessionId, input, signal)
      : phase === 'liveness' ? this.api.verifyLiveness ? this.api.verifyLiveness(session.sessionId, input, signal) : Promise.reject(new VerificationError('SERVICE_UNAVAILABLE'))
      : this.api.verifyFaceAndLiveness(session.sessionId, input, signal), phase);
  };

  next = async (): Promise<boolean> => {
    if (this.active || !canContinue(this.state)) return false;
    if (this.state.session?.allowedNext === 'result') return this.showResult();
    this.dispatch({ type: 'NAVIGATE_NEXT' });
    return true;
  };

  retry = async (input: VerificationInput = { kind: 'mock-marker' }): Promise<boolean> => {
    if (this.active || !canRetry(this.state)) return false;
    if (this.state.failedOperation === 'result') return this.showResult();
    this.prepareRetry();
    return this.verify(input);
  };

  prepareRetry = (): boolean => {
    if (this.active || !canRetry(this.state)) return false;
    this.dispatch({ type: 'RETRY_STEP' }); return true;
  };

  reconcile = async (): Promise<boolean> => {
    const session = this.state.session;
    if (this.active || !session || session.source !== 'backend' || session.currentStep === 'result' || !this.api.resumeSession) return false;
    return this.request('reconcile', session.currentStep, (signal) => this.api.resumeSession!(session.sessionId, signal),
      session.currentStep === 'face' ? session.livenessStatus === 'PASSED' ? 'face' : 'liveness' : undefined);
  };

  showResult = async (): Promise<boolean> => {
    const session = this.state.session;
    if (this.active || !session || session.sessionStatus !== 'ACTIVE' || session.currentStep === 'result') return false;
    const eligible = stepFailed(session, session.currentStep)
      || session.currentStep === 'face' && stepPassed(session, 'face') && session.allowedNext === 'result';
    if (!eligible) return false;
    return this.request('result', undefined, (signal) => this.api.getSessionResult(session.sessionId, signal));
  };

  back = (): boolean => {
    if (this.active || this.state.session?.currentStep !== 'ticket') return false;
    this.startOver();
    return true;
  };
  cancel = () => this.reset('CANCEL_SESSION');
  startOver = () => this.reset('START_OVER');
  dispose = () => this.reset('START_OVER');

  private reset(type: 'CANCEL_SESSION' | 'START_OVER') {
    this.clearExpiry();
    const sessionId = this.state.session?.sessionId;
    const active = this.active;
    this.active = null;
    // Vô hiệu generation trước abort/cancel (adapter có thể bỏ qua AbortSignal).
    this.dispatch({ type });
    active?.abort.abort();
    if (sessionId) void this.releaseSession(sessionId);
  }

  private clearExpiry() { if (this.expiry !== null) this.clock.clearTimer(this.expiry); this.expiry = null; }
  private armExpiry() {
    this.clearExpiry();
    const session = this.state.session;
    if (session?.source !== 'backend' || !session.expiresAt || session.sessionStatus !== 'ACTIVE') return;
    const deadline = Date.parse(session.expiresAt);
    if (!Number.isFinite(deadline)) return;
    const generation = this.state.generation; const id = session.sessionId;
    const expire = () => { if (this.state.generation === generation && this.state.session?.sessionId === id) this.expireSession(); };
    if (deadline <= this.clock.now()) { expire(); return; }
    this.expiry = this.clock.setTimer(expire, deadline - this.clock.now());
    if (typeof this.expiry === 'object' && 'unref' in this.expiry) this.expiry.unref();
  }
  private expireSession(issue: VerificationIssue = issueForCode('SESSION_EXPIRED')) {
    const session = this.state.session;
    if (!session || session.sessionStatus !== 'ACTIVE') return;
    this.clearExpiry(); const active = this.active; this.active = null;
    this.dispatch({ type: 'EXPIRE_SESSION', generation: this.state.generation, sessionId: session.sessionId, issue });
    active?.abort.abort(); void this.releaseSession(session.sessionId);
  }

  private async releaseSession(sessionId: string) {
    try { await this.api.cancelSession(sessionId); } catch { /* Local reset không phụ thuộc cancel ack hoặc sync throw. */ }
  }

  private async request(kind: RequestToken['kind'], step: VerificationStep | undefined,
    operation: (signal: AbortSignal) => Promise<VerificationResponse>, phase?: FacePhase): Promise<boolean> {
    const deadline = this.state.session?.expiresAt;
    if (kind !== 'create' && deadline && Date.parse(deadline) <= this.clock.now()) { this.expireSession(); return false; }
    const token: RequestToken = { id: ++this.sequence, generation: this.state.generation, kind, step, ...(phase ? { phase } : {}) };
    const active = { token, abort: new AbortController() };
    const previous = this.state.session;
    this.active = active; // Khóa đồng bộ trước dispatch hoặc await để chặn double click cùng tick.
    this.dispatch({ type: kind === 'create' ? 'START_SESSION' : kind === 'step' ? 'PROCESS_STEP' : 'REQUEST_RESULT', token });
    let response: VerificationResponse | undefined;
    try {
      response = await operation(active.abort.signal);
      if (this.active !== active || this.state.generation !== token.generation) {
        if (kind === 'create' && response?.sessionId) void this.releaseSession(response.sessionId);
        return false;
      }
      validateResponse(response, previous?.sessionId);
      if (kind !== 'create' && !this.ensureActive()) return false;
      if (previous && (response.source !== previous.source || response.createdAt !== previous.createdAt)) throw new VerificationError('INVALID_RESPONSE');
      if ((kind === 'step' || kind === 'reconcile') && response.source === 'backend') {
        if (!previous || response.currentStep === 'result' && !this.validBackendFinal(previous, response, step, phase)) throw new VerificationError('INVALID_RESPONSE');
        if (response.currentStep === 'result') { this.clearExpiry(); this.dispatch({ type: 'SET_FINAL_RESULT', token, session: response }); return true; }
        if (kind === 'reconcile') {
          if (response.currentStep !== previous.currentStep || response.sessionStatus !== 'ACTIVE' || response.finalDecision !== null || response.errorCode !== null) throw new VerificationError('INVALID_RESPONSE');
          this.dispatch({ type: 'SESSION_RECONCILED', token, session: response }); return true;
        }
      }
      if (kind === 'create' && (response.currentStep !== 'ticket' || response.sessionStatus !== 'ACTIVE'
        || response.finalDecision !== null || response.ticketStatus !== 'IDLE' || response.identityStatus !== 'IDLE'
        || response.faceStatus !== 'IDLE' || response.livenessStatus !== 'IDLE' || response.errorCode !== null
        || response.allowedNext !== null || response.retry.allowed)) throw new VerificationError('INVALID_RESPONSE');
      if (kind === 'step' && (response.currentStep !== step || response.finalDecision !== null)) throw new VerificationError('INVALID_RESPONSE');
      if (kind === 'step' && response.sessionStatus !== 'CANCELLED') {
        if (response.sessionStatus !== 'ACTIVE'
          || step !== 'ticket' && response.ticketStatus !== previous?.ticketStatus
          || step === 'face' && response.identityStatus !== previous?.identityStatus
          || step === 'ticket' && response.identityStatus !== 'IDLE'
          || step !== 'face' && (response.faceStatus !== 'IDLE' || response.livenessStatus !== 'IDLE')) {
          throw new VerificationError('INVALID_RESPONSE');
        }
      }
      if (kind === 'result' && (response.finalDecision === null || response.currentStep !== 'result'
        || response.sessionStatus !== 'COMPLETED')) throw new VerificationError('INVALID_RESPONSE');
      if (kind === 'step' && response.sessionStatus !== 'CANCELLED' && step
        && !stepPassed(response, step) && !stepFailed(response, step)
        && !(phase === 'liveness' && response.source === 'backend' && response.livenessStatus === 'PASSED' && response.faceStatus === 'IDLE' && response.allowedNext === null)) throw new VerificationError('INVALID_RESPONSE');
      this.dispatch({ type: kind === 'create' ? 'SESSION_CREATED' : kind === 'result' ? 'SET_FINAL_RESULT'
        : response.sessionStatus === 'CANCELLED' ? 'SESSION_CANCELLED' : step && stepFailed(response, step) ? 'STEP_FAILED' : 'STEP_PASSED', token, session: response });
      if (kind === 'create') this.armExpiry();
      if (response.sessionStatus !== 'ACTIVE') this.clearExpiry();
      return true;
    } catch (error) {
      if (kind === 'create' && response && typeof response.sessionId === 'string' && response.sessionId) void this.releaseSession(response.sessionId);
      if (this.active !== active || this.state.generation !== token.generation) return false;
      if (kind !== 'create' && !this.ensureActive()) return false;
      const issue = mapVerificationError(error);
      if (this.state.session && (issue.code === 'SESSION_EXPIRED' || issue.code === 'INVALID_SESSION')) { this.expireSession(issue); return false; }
      this.dispatch({ type: issue.code === 'REQUEST_TIMEOUT' ? 'STEP_TIMEOUT' : kind === 'step' ? 'STEP_ERROR' : 'SESSION_ERROR', token, issue });
      return false;
    } finally {
      if (this.active === active) this.active = null;
    }
  }

  private validBackendFinal(previous: VerificationResponse, response: VerificationResponse, step?: VerificationStep, phase?: FacePhase): boolean {
    if (response.sessionStatus !== 'COMPLETED' || response.backendStatus !== 'DONE' || response.allowedNext !== null || response.retry.allowed) return false;
    if (response.finalDecision === 'PASS') return step === 'face' && phase === 'face' && previous.livenessStatus === 'PASSED'
      && response.errorCode === null && response.ticketStatus === 'PASSED' && response.identityStatus === 'PASSED' && response.faceStatus === 'PASSED' && response.livenessStatus === 'PASSED';
    if (response.finalDecision !== 'FAIL' || response.errorCode === null) return false;
    if (step === 'ticket') return response.ticketStatus === 'FAILED' && response.identityStatus === 'IDLE' && response.faceStatus === 'IDLE' && response.livenessStatus === 'IDLE';
    if (step === 'identity') return previous.ticketStatus === 'PASSED' && response.identityStatus === 'FAILED' && response.faceStatus === 'IDLE' && response.livenessStatus === 'IDLE';
    if (phase === 'liveness') return previous.identityStatus === 'PASSED' && response.errorCode === 'LIVENESS_FAIL' && response.livenessStatus === 'FAILED' && response.faceStatus === 'IDLE';
    return step === 'face' && phase === 'face' && previous.livenessStatus === 'PASSED';
  }
}

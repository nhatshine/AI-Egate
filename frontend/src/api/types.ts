/** Contract nội bộ FE; KHÔNG phải DTO/endpoint FastAPI đã được xác nhận. */
export type VerificationStep = 'ticket' | 'identity' | 'face';
export type KioskScreen = 'welcome' | VerificationStep | 'result';
export type StepStatus = 'IDLE' | 'SCANNING' | 'PROCESSING' | 'PASSED' | 'FAILED' | 'ERROR' | 'TIMEOUT' | 'CANCELLED';
export type SessionStatus = 'ACTIVE' | 'COMPLETED' | 'CANCELLED' | 'EXPIRED';
export type FinalDecision = 'PASS' | 'FAIL';
export type BackendSessionStatus = 'CREATED' | 'TICKET_OK' | 'IDENTITY_OK' | 'LIVENESS_OK' | 'DONE';
export type FacePhase = 'liveness' | 'face';
export type MockScenario = 'ALL_PASS' | 'INVALID_TICKET' | 'IDENTITY_MISMATCH' | 'FACE_MISMATCH' | 'LIVENESS_FAILED' | 'REQUEST_TIMEOUT' | 'NETWORK_ERROR' | 'SESSION_CANCELLED';
export type VerificationErrorCode = 'INVALID_TICKET' | 'IDENTITY_MISMATCH' | 'FACE_MISMATCH' | 'LIVENESS_FAILED'
  | 'REQUEST_TIMEOUT' | 'NETWORK_ERROR' | 'SESSION_CANCELLED' | 'REQUEST_CANCELLED' | 'INVALID_SESSION'
  | 'DUPLICATE_REQUEST' | 'STALE_RESPONSE' | 'STEP_NOT_ALLOWED' | 'RESULT_NOT_READY' | 'INVALID_RESPONSE' | 'UNKNOWN_ERROR'
  | 'SERVICE_UNAVAILABLE' | 'TICKET_NOT_FOUND' | 'TICKET_TIME_INVALID' | 'TICKET_INVALID_STATUS'
  | 'SESSION_EXPIRED' | 'INVALID_REQUEST' | 'INVALID_STATE' | 'QR_UNREADABLE'
  | 'LIVENESS_INSUFFICIENT_DATA' | 'FACE_NOT_DETECTED' | 'MULTIPLE_FACES' | 'RESPONSE_PENDING'
  | 'ID_MISMATCH' | 'NAME_MISMATCH' | 'LIVENESS_FAIL' | 'SESSION_CREATION_UNCERTAIN';

export interface LatencyMeasurement { name: string; valueMs: number | null | undefined }
export interface RetryGrant { allowed: boolean; target: VerificationStep | null }

export interface VerificationSession {
  sessionId: string;
  source: 'mock' | 'backend';
  backendStatus?: BackendSessionStatus;
  currentStep: VerificationStep | 'result';
  sessionStatus: SessionStatus;
  ticketStatus: StepStatus;
  identityStatus: StepStatus;
  faceStatus: StepStatus;
  livenessStatus: StepStatus;
  finalDecision: FinalDecision | null;
  errorCode: VerificationErrorCode | null;
  latency: LatencyMeasurement[];
  createdAt: string;
  expiresAt?: string;
  /** UI label selected with the deployment bundle; the API does not attest STUB or REAL mode. */
  demo?: boolean;
  ticket?: { ticketId: string; departureTime: string };
  failMessage?: string;
  allowedNext: VerificationStep | 'result' | null;
  retry: RetryGrant;
}
export type VerificationResponse = VerificationSession;
export type StepResult = VerificationResponse;
export type FinalResult = VerificationResponse & { finalDecision: FinalDecision };
/** Evidence is transient in RAM; never put image/QR/identity data in logs or storage. */
export type VerificationInput = { kind: 'mock-marker' } | { kind: 'manual-ticket'; ticketCode: string }
  | { kind: 'qr-image'; image: Blob } | { kind: 'liveness-frames'; frames: readonly Blob[] }
  | { kind: 'face-image'; image: Blob };

export interface VerificationApi {
  createSession(signal?: AbortSignal): Promise<VerificationResponse>;
  verifyTicket(sessionId: string, input: VerificationInput, signal?: AbortSignal): Promise<StepResult>;
  verifyIdentity(sessionId: string, input: VerificationInput, signal?: AbortSignal): Promise<StepResult>;
  verifyFaceAndLiveness(sessionId: string, input: VerificationInput, signal?: AbortSignal): Promise<StepResult>;
  verifyLiveness?(sessionId: string, input: VerificationInput, signal?: AbortSignal): Promise<StepResult>;
  resumeSession?(sessionId: string, signal?: AbortSignal): Promise<VerificationResponse>;
  getSessionResult(sessionId: string, signal?: AbortSignal): Promise<FinalResult>;
  cancelSession(sessionId: string, signal?: AbortSignal): Promise<void>;
}

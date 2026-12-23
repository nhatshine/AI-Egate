import type { VerificationErrorCode } from './types.ts';

const messages: Record<VerificationErrorCode, string> = {
  SERVICE_UNAVAILABLE: 'Hệ thống xác thực chưa được kết nối. Vui lòng liên hệ nhân viên hỗ trợ.',
  INVALID_TICKET: 'Mã vé mô phỏng không hợp lệ. Vui lòng thử lại hoặc xem kết quả MOCK.',
  TICKET_NOT_FOUND: 'Không tìm thấy vé',
  TICKET_TIME_INVALID: 'Vé không hợp lệ theo thời gian',
  TICKET_INVALID_STATUS: 'Vé đã bị hủy hoặc không còn hiệu lực',
  SESSION_EXPIRED: 'Phiên đã hết hạn. Vui lòng bắt đầu lại.',
  INVALID_REQUEST: 'Dữ liệu gửi chưa hợp lệ hoặc vượt giới hạn. Vui lòng sửa dữ liệu hoặc thu lại ảnh rồi gửi.',
  SESSION_CREATION_UNCERTAIN: 'Chưa nhận được thông tin phiên đã tạo. Chọn Start Over để bắt đầu lượt mới; phiên cũ nếu có sẽ tự hết hạn.',
  INVALID_STATE: 'Trạng thái phiên đã thay đổi. Vui lòng bắt đầu lại.',
  QR_UNREADABLE: 'Không đọc được mã QR. Vui lòng căn mã trong khung rồi chụp lại.',
  LIVENESS_INSUFFICIENT_DATA: 'Chưa đủ dữ liệu kiểm tra sống. Vui lòng nhìn thẳng, chớp mắt và thu lại 4 giây.',
  FACE_NOT_DETECTED: 'Chưa thấy khuôn mặt. Vui lòng căn mặt trong khung rồi chụp lại.',
  MULTIPLE_FACES: 'Có nhiều khuôn mặt trong ảnh. Vui lòng chỉ để một người trong khung rồi chụp lại.',
  RESPONSE_PENDING: 'Yêu cầu trước chưa có kết quả chắc chắn. Kiểm tra lại phiên hoặc bắt đầu lại; không gửi trùng ảnh.',
  ID_MISMATCH: 'Số định danh không khớp',
  NAME_MISMATCH: 'Họ tên không khớp',
  LIVENESS_FAIL: 'Liveness không đạt',
  IDENTITY_MISMATCH: 'Định danh mô phỏng không khớp với vé. Vui lòng thử lại hoặc nhờ hỗ trợ.',
  FACE_MISMATCH: 'Khuôn mặt không khớp dữ liệu tham chiếu. Vui lòng liên hệ nhân viên hỗ trợ.',
  LIVENESS_FAILED: 'Kịch bản MOCK trả về Liveness không đạt. Vui lòng thử lại hoặc nhờ hỗ trợ.',
  REQUEST_TIMEOUT: 'Dịch vụ phản hồi quá lâu. Có thể thử lại; đây không phải quyết định FAIL.',
  NETWORK_ERROR: 'Chưa thể kết nối dịch vụ. Vui lòng thử lại hoặc bắt đầu phiên mới.',
  SESSION_CANCELLED: 'Phiên đã bị hủy bởi dịch vụ mô phỏng. Vui lòng bắt đầu lại.',
  REQUEST_CANCELLED: 'Yêu cầu đã được hủy. Không sử dụng kết quả đang chờ.',
  INVALID_SESSION: 'Phiên không còn hợp lệ. Vui lòng bắt đầu lại.',
  DUPLICATE_REQUEST: 'Một yêu cầu đang được xử lý. Vui lòng chờ.',
  STALE_RESPONSE: 'Phản hồi cũ đã bị bỏ qua. Vui lòng sử dụng phiên hiện tại.',
  STEP_NOT_ALLOWED: 'Chưa thể mở bước này. Vui lòng hoàn thành bước xác thực trước.',
  RESULT_NOT_READY: 'Dịch vụ chưa có quyết định cuối cùng. Vui lòng hoàn thành bước hiện tại.',
  INVALID_RESPONSE: 'Dữ liệu phản hồi chưa hợp lệ. Vui lòng bắt đầu lại hoặc nhờ hỗ trợ.',
  UNKNOWN_ERROR: 'Hệ thống chưa thể hoàn tất yêu cầu. Vui lòng bắt đầu lại hoặc nhờ hỗ trợ.',
};
const businessCodes: readonly VerificationErrorCode[] = ['INVALID_TICKET', 'IDENTITY_MISMATCH', 'FACE_MISMATCH', 'LIVENESS_FAILED',
  'TICKET_NOT_FOUND', 'TICKET_TIME_INVALID', 'TICKET_INVALID_STATUS', 'ID_MISMATCH', 'NAME_MISMATCH', 'LIVENESS_FAIL'];
export const recaptureCodes: readonly VerificationErrorCode[] = ['QR_UNREADABLE', 'LIVENESS_INSUFFICIENT_DATA', 'FACE_NOT_DETECTED', 'MULTIPLE_FACES', 'INVALID_REQUEST'];
export const isVerificationErrorCode = (value: unknown): value is VerificationErrorCode => typeof value === 'string' && Object.hasOwn(messages, value);

export class VerificationError extends Error {
  readonly code: VerificationErrorCode;
  readonly httpStatus?: number;
  readonly reconcile: boolean;
  constructor(code: VerificationErrorCode, httpStatus?: number, reconcile = false) {
    super(messages[code]);
    this.name = 'VerificationError';
    this.code = code;
    this.httpStatus = httpStatus;
    this.reconcile = reconcile;
  }
}

export interface VerificationIssue {
  code: VerificationErrorCode;
  category: 'business' | 'technical' | 'cancelled';
  message: string;
  recoverable: boolean;
  reconcile?: boolean;
}

export function recoveryActionFor(issue: VerificationIssue | null): 'capture' | 'reconcile' | 'restart' {
  if (!issue) return 'capture';
  if (issue.reconcile || ['NETWORK_ERROR', 'REQUEST_TIMEOUT', 'RESPONSE_PENDING'].includes(issue.code)) return 'reconcile';
  return recaptureCodes.includes(issue.code) ? 'capture' : 'restart';
}

export function mapVerificationError(error: unknown): VerificationIssue {
  const code = error instanceof VerificationError ? error.code : 'UNKNOWN_ERROR';
  return {
    code,
    category: businessCodes.includes(code) ? 'business'
      : code === 'SESSION_CANCELLED' || code === 'REQUEST_CANCELLED' ? 'cancelled' : 'technical',
    message: messages[code],
    recoverable: businessCodes.includes(code) || recaptureCodes.includes(code) || code === 'NETWORK_ERROR' || code === 'REQUEST_TIMEOUT' || code === 'RESPONSE_PENDING' || error instanceof VerificationError && error.reconcile,
    ...(error instanceof VerificationError && error.reconcile ? { reconcile: true } : {}),
  };
}

export const issueForCode = (code: VerificationErrorCode) => mapVerificationError(new VerificationError(code));
const terminalReasons: Partial<Record<VerificationErrorCode, string>> = {
  TICKET_NOT_FOUND: messages.TICKET_NOT_FOUND,
  TICKET_TIME_INVALID: messages.TICKET_TIME_INVALID,
  TICKET_INVALID_STATUS: messages.TICKET_INVALID_STATUS,
  INVALID_TICKET: 'Mã vé trong kịch bản MOCK không hợp lệ.',
  IDENTITY_MISMATCH: 'Định danh trong kịch bản MOCK không khớp với vé.',
  FACE_MISMATCH: messages.FACE_MISMATCH,
  ID_MISMATCH: messages.ID_MISMATCH,
  NAME_MISMATCH: messages.NAME_MISMATCH,
  LIVENESS_FAIL: messages.LIVENESS_FAIL,
  LIVENESS_FAILED: 'Liveness trong kịch bản MOCK không đạt.',
};
export const finalReasonForCode = (code: VerificationErrorCode | null) =>
  (code ? terminalReasons[code] : null) ?? 'Dịch vụ chưa thể xác thực phiên này. Vui lòng bắt đầu lại hoặc nhờ hỗ trợ.';

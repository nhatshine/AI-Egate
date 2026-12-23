import { ScanLine, X } from 'lucide-react';
import type { VerificationIssue } from '../api/errorMapping';
import type { StepStatus } from '../api/types';
import ErrorMessage from './ErrorMessage';
import KioskButton from './KioskButton';
import type { StatusIndicatorProps } from './StatusIndicator';

const statusView: Record<StepStatus, { status: StatusIndicatorProps['status']; label: string }> = {
  IDLE: { status: 'idle', label: 'Sẵn sàng mô phỏng' }, SCANNING: { status: 'processing', label: 'Đang quét mô phỏng' },
  PROCESSING: { status: 'processing', label: 'Đang xử lý mô phỏng' }, PASSED: { status: 'success', label: 'PASSED · MOCK' },
  FAILED: { status: 'failed', label: 'FAILED · MOCK' }, ERROR: { status: 'error', label: 'Lỗi kỹ thuật' },
  TIMEOUT: { status: 'warning', label: 'Quá thời gian phản hồi' }, CANCELLED: { status: 'warning', label: 'Đã hủy' },
};
const backendLabels: Partial<Record<StepStatus, string>> = {
  IDLE: 'Sẵn sàng', SCANNING: 'Đang chuẩn bị', PROCESSING: 'Đang xử lý',
  PASSED: 'Bước đã được chấp nhận', FAILED: 'Bước không đạt',
};
export const statusIndicatorFor = (status: StepStatus, prefix = '', demo = true): StatusIndicatorProps => ({
  ...statusView[status], label: `${prefix}${prefix ? ': ' : ''}${!demo && backendLabels[status] || statusView[status].label}`,
});

export interface VerificationStepControlsProps {
  status: StepStatus;
  demo?: boolean;
  hideVerify?: boolean;
  hideCancel?: boolean;
  label: string;
  issue: VerificationIssue | null;
  busy: boolean;
  canVerify: boolean;
  canRetry: boolean;
  canShowResult: boolean;
  onVerify: () => void;
  onRetry: () => void;
  onShowResult: () => void;
  onCancel: () => void;
}

/** Chỉ trình bày trạng thái và hành động do controller cấp. */
export default function VerificationStepControls(props: VerificationStepControlsProps) {
  if (props.hideVerify && props.hideCancel && !props.issue && !props.canShowResult) return null;
  return (
    <div className="verification-controls">
      {props.issue && <ErrorMessage title={props.issue.category === 'business' ? 'Chưa đạt bước xác thực' : 'Chưa thể tiếp tục'}
        message={props.issue.message} onRetry={props.canRetry ? props.onRetry : undefined} />}
      <div className="verification-actions">
        {!props.issue && !props.hideVerify && <KioskButton onClick={props.onVerify} disabled={!props.canVerify} loading={props.busy} loadingLabel={props.demo === false ? 'Đang xử lý…' : 'Đang xử lý MOCK…'}>
          <ScanLine size={22} aria-hidden="true" />{props.label}
        </KioskButton>}
        {props.canShowResult && <KioskButton variant="outline" onClick={props.onShowResult} disabled={props.busy}>Xem kết quả{props.demo === false ? '' : ' MOCK'}</KioskButton>}
        {!props.hideCancel && <KioskButton variant="secondary" onClick={props.onCancel}><X size={20} aria-hidden="true" />Cancel</KioskButton>}
      </div>
    </div>
  );
}

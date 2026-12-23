import type { VerificationIssue } from '../api/errorMapping';
import { recoveryActionFor } from '../api/errorMapping';
import ErrorMessage from './ErrorMessage';
import KioskButton from './KioskButton';

export interface ImageVerificationControlsProps {
  phase: 'ticket' | 'identity' | 'liveness' | 'face';
  ready: boolean; busy: boolean; accepted: boolean; collecting: boolean; progress: number;
  issue: VerificationIssue | null; notice?: string | null;
  onCapture: () => void; onReconcile: () => void; onCancel: () => void;
}
const labels = { ticket: 'Chụp QR vé và gửi', identity: 'Chụp QR định danh và gửi', liveness: 'Thu 4 giây và kiểm tra sống', face: 'Chụp mặt và xác thực' };

export default function ImageVerificationControls(props: ImageVerificationControlsProps) {
  const action = recoveryActionFor(props.issue);
  const recapture = props.issue && action === 'capture';
  const reconcile = props.issue && action === 'reconcile';
  return <section className="verification-controls" aria-label="Gửi ảnh xác thực">
    {props.issue && <ErrorMessage title={reconcile ? 'Đang chờ kết quả phiên' : 'Chưa thể tiếp tục'} message={props.issue.message} />}
    {props.notice && <ErrorMessage title="Thông báo thu ảnh" message={props.notice} />}
    {props.collecting && <p role="status">Đang thu JPEG theo thứ tự… {Math.round(props.progress * 100)}% · vui lòng chớp mắt trong 4 giây.</p>}
    <div className="verification-actions">
      {(!props.issue || recapture) && <KioskButton disabled={!props.ready || props.busy || props.accepted} loading={props.busy}
        loadingLabel={props.collecting ? 'Đang thu 4 giây…' : 'Đang xử lý…'} onClick={props.onCapture}>
        {recapture ? props.phase === 'liveness' ? 'Thu lại 4 giây' : 'Chụp lại và gửi' : labels[props.phase]}
      </KioskButton>}
      {reconcile && <KioskButton disabled={props.busy} loading={props.busy} onClick={props.onReconcile}>Kiểm tra kết quả phiên</KioskButton>}
      <KioskButton variant="secondary" onClick={props.onCancel}>Cancel</KioskButton>
    </div>
    {props.phase === 'liveness' && <p className="preview-disclaimer">JPEG khoảng 0.8, tối đa 640 × 480, 150 khung và 30 MB. Số khung thực tế phụ thuộc camera; không tự mặc định 120 ảnh.</p>}
  </section>;
}

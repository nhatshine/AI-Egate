import { IdCard } from 'lucide-react';
import CameraFrame from '../components/CameraFrame';
import type { CameraPresentation } from '../components/CameraFrame';
import KioskCard from '../components/KioskCard';
import QrScanFrame from '../components/QrScanFrame';
import VerificationStepControls, { statusIndicatorFor } from '../components/VerificationStepControls';
import type { VerificationStepControlsProps } from '../components/VerificationStepControls';

export default function IdentityScanPage({ verification, camera, showPreviewNote = true, showPassengerPlaceholder = true }: {
  verification?: VerificationStepControlsProps; camera?: CameraPresentation;
  showPreviewNote?: boolean; showPassengerPlaceholder?: boolean;
}) {
  const status = verification ? statusIndicatorFor(verification.status, 'Identity', verification.demo)
    : { status: 'idle' as const, label: 'Chưa đọc hoặc đối chiếu định danh' };
  if (verification?.status === 'PASSED' && verification.demo === false) status.label = 'Đã đối chiếu với vé';
  return (
    <section className="kiosk-page identity-page" aria-labelledby="identity-title">
      <p className="screen-eyebrow">BƯỚC 02 · ĐỊNH DANH</p>
      <h1 id="identity-title" tabIndex={-1}>Verify Identity</h1>
      <p className="page-intro">Đặt mã QR định danh vào khung hướng dẫn.</p>
      <div className={`verification-grid${showPassengerPlaceholder ? '' : ' identity-single'}`}>
        <CameraFrame
          label="Khung QR định danh và preview camera" className="identity-camera"
          placeholder={<span className="camera-placeholder-label">{verification?.demo === false ? 'Camera chưa bật' : 'Camera chưa bật · MOCK / DEMO'}</span>}
          overlay={<QrScanFrame>{!camera && <IdCard size={86} strokeWidth={1.4} className="qr-demo-icon" />}</QrScanFrame>}
          status={{ ...status, announce: !!verification }}
        >{camera?.preview}</CameraFrame>
        {showPassengerPlaceholder && <KioskCard heading="Thông tin hành khách" description="Chưa có thông tin hành khách." className="passenger-placeholder">
          <dl className="passenger-fields">
            <div><dt>Họ và tên</dt><dd>—</dd></div>
            <div><dt>Thông tin định danh</dt><dd>—</dd></div>
            <div><dt>Đối chiếu với vé</dt><dd>{verification?.status === 'PASSED' ? verification.demo === false ? 'Đã đối chiếu với vé' : 'PASSED · MOCK' : 'Chưa có kết quả hợp lệ'}</dd></div>
          </dl>
          {showPreviewNote && <p className="placeholder-note">Vùng thông tin để trống; không có dữ liệu cá nhân trong mô phỏng.</p>}
        </KioskCard>}
      </div>
      {showPreviewNote && <p className="preview-disclaimer">{verification?.demo === false ? 'DEMO · Chụp QR định danh gốc không lật; Backend đọc và đối chiếu, Kiosk không giữ số định danh.' : 'MOCK / DEMO · Chỉ tiếp tục khi adapter mô phỏng chấp nhận bước định danh.'}</p>}
      {camera?.controls}
      {verification && <VerificationStepControls {...verification} />}
    </section>
  );
}

import { CameraOff, Eye, ScanFace } from 'lucide-react';
import CameraFrame from '../components/CameraFrame';
import type { CameraPresentation } from '../components/CameraFrame';
import KioskCard from '../components/KioskCard';
import OvalGuide from '../components/OvalGuide';
import StatusIndicator from '../components/StatusIndicator';
import VerificationStepControls, { statusIndicatorFor } from '../components/VerificationStepControls';
import type { VerificationStepControlsProps } from '../components/VerificationStepControls';
import type { StepStatus } from '../api/types';

export default function FaceVerifyPage({ verification, livenessStatus = 'IDLE', camera, showPreviewNote = true }: { verification?: VerificationStepControlsProps; livenessStatus?: StepStatus; camera?: CameraPresentation; showPreviewNote?: boolean }) {
  return (
    <section className="kiosk-page face-page" aria-labelledby="face-title">
      <p className="screen-eyebrow">BƯỚC 03 · KHUÔN MẶT & LIVENESS</p>
      <h1 id="face-title" tabIndex={-1}>Face &amp; Liveness Verification</h1>
      <p className="page-intro">Nhìn thẳng vào camera và chớp mắt vài lần</p>
      <div className="verification-grid">
        <CameraFrame
          label="Khung hướng dẫn khuôn mặt và preview camera" className="face-camera"
          placeholder={<><span className="camera-placeholder-label">{verification?.demo === false ? 'Camera chưa bật' : 'Camera chưa bật · MOCK / DEMO'}</span><CameraOff size={36} className="face-placeholder-icon" aria-hidden="true" /></>}
          overlay={<OvalGuide />}
          status={{ ...statusIndicatorFor(verification?.status ?? 'IDLE', 'Face', verification?.demo), announce: !!verification }}
        >{camera?.preview}</CameraFrame>
        <KioskCard heading="Hướng dẫn thao tác" className="face-instructions">
          <ol>
            <li><ScanFace size={24} aria-hidden="true" /><div><h3>Nhìn thẳng</h3><p>Giữ khuôn mặt ở giữa khung.</p></div></li>
            <li><Eye size={24} aria-hidden="true" /><div><h3>Chớp mắt vài lần</h3><p>Chủ động chớp mắt trong lúc thu 4 giây.</p></div></li>
          </ol>
          <StatusIndicator {...statusIndicatorFor(livenessStatus, 'Liveness', verification?.demo)} />
        </KioskCard>
      </div>
      {showPreviewNote && <p className="preview-disclaimer">{verification?.demo === false ? 'DEMO · Thu chuỗi 4 giây để kiểm tra sống trước, sau khi Backend chấp nhận mới chụp ảnh so khuôn mặt. Hướng trái/phải theo phía của bạn; preview lật gương, ảnh gửi giữ hướng gốc.' : 'MOCK / DEMO · Preview camera không chạy Face Recognition hoặc Liveness AI.'}</p>}
      {camera?.controls}
      {verification && <VerificationStepControls {...verification} />}
    </section>
  );
}

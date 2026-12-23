import { useRef, useState } from 'react';
import CameraControls from '../components/CameraControls';
import CameraVideo from '../components/CameraVideo';
import CameraFrame from '../components/CameraFrame';
import FrameBurstMetrics from '../components/FrameBurstMetrics';
import KioskButton from '../components/KioskButton';
import ErrorMessage from '../components/ErrorMessage';
import { useCamera } from '../hooks/useCamera';
import { useFrameBurst } from '../hooks/useFrameBurst';

/** Development-only local benchmark. Opening this page never requests camera permission. */
export default function CameraBenchmarkPage() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [ready, setReady] = useState(false);
  const camera = useCamera({ sessionId: 'local-camera-benchmark', active: true, mode: 'FACE' });
  const burst = useFrameBurst(camera.provider, videoRef, 'local-camera-benchmark', camera.state.stream);
  const track = camera.state.stream?.getVideoTracks()[0];
  const settings = track?.getSettings();
  const measure = async () => {
    const result = await burst.collect();
    if (result) result.frames.length = 0;
  };
  return <main className="component-preview camera-benchmark">
    <div className="preview-intro"><div><p className="screen-eyebrow">DEVELOPMENT · CAMERA BENCHMARK</p>
      <h1>Đo capture JPEG trong 4 giây</h1>
      <p>Mục tiêu 30 FPS · JPEG chất lượng 0.8 · tối đa 640 × 480. Ảnh chỉ ở bộ nhớ tạm và được bỏ sau phép đo.</p>
    </div><a className="preview-home" href="/">Về Kiosk</a></div>
    <CameraFrame label="Preview camera đo FPS" className="face-camera">
      <CameraVideo camera={camera.state} videoRef={videoRef} onReady={setReady} mirrored />
    </CameraFrame>
    {track && <p className="preview-disclaimer">Thiết bị: {track.label || 'Camera trình duyệt'} · nguồn {settings?.width} × {settings?.height} · FPS camera khai báo: {settings?.frameRate ?? 'không có'}. Kết quả JPEG thực đo ở bên dưới.</p>}
    <CameraControls camera={camera.state} canCapture={false} capturing={false} metadata={null} captureIssue={null}
      onStart={(deviceId) => { burst.cancel(); void camera.startCamera(deviceId); }}
      onStop={() => { burst.cancel(); camera.stopCamera(); }} onCapture={() => {}} showCapture={false}
      note="BENCHMARK CỤC BỘ · Chỉ bật camera và đo khi bạn yêu cầu. Không gọi Backend, chạy AI hoặc lưu ảnh." />
    <div className="camera-toolbar">
      <KioskButton disabled={!ready || burst.running} loading={burst.running} onClick={() => { void measure(); }}>Đo 4 giây</KioskButton>
      {burst.running && <KioskButton variant="outline" onClick={burst.cancel}>Hủy phép đo</KioskButton>}
    </div>
    {burst.running && <p role="status">Đang thu JPEG… {Math.round(burst.progress * 100)}%</p>}
    {burst.issue && <ErrorMessage title="Thông báo capture" message={burst.issue.message} />}
    <FrameBurstMetrics measurement={burst.measurement} note="Ảnh đã được bỏ. Preview Face được lật bằng CSS; JPEG giữ hướng pixel từ camera. Phép đo này không kiểm chứng độ chính xác AI." />
  </main>;
}

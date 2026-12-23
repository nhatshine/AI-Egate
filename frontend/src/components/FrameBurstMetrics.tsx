import type { FrameBurstMeasurement } from '../utils/collectFrameBurst';
export interface FrameBurstMetricsProps { measurement: FrameBurstMeasurement | null; note?: string }
export default function FrameBurstMetrics({ measurement, note }: FrameBurstMetricsProps) {
  if (!measurement) return null;
  return <section className="capture-metadata" aria-label="Số đo capture JPEG" aria-live="polite">
    <p>{measurement.frameCount} JPEG hoàn tất · {(measurement.elapsedMs / 1000).toFixed(3)} s · {measurement.fps.toFixed(2)} FPS thực đo (mục tiêu {measurement.targetFps})</p>
    <p>{measurement.width} × {measurement.height} · {measurement.totalBytes.toLocaleString('vi-VN')} bytes · {measurement.scheduler} · Dừng: {measurement.stopReason}</p>
    <p>Callback nguồn: {measurement.sourceCallbacks} · Tổng thời gian capture hoàn tất: {measurement.captureMs.toFixed(1)} ms</p>
    <p>{note ?? 'FPS = số JPEG hoàn tất / thời gian thực đo. Đây là số đo capture của trình duyệt, không phải độ chính xác AI hoặc kết quả xác thực.'}</p>
  </section>;
}

import type { MockScenario } from '../api/types';
import { useId } from 'react';

const scenarios: readonly MockScenario[] = ['ALL_PASS', 'INVALID_TICKET', 'IDENTITY_MISMATCH', 'FACE_MISMATCH',
  'LIVENESS_FAILED', 'REQUEST_TIMEOUT', 'NETWORK_ERROR', 'SESSION_CANCELLED'];

export type DevelopmentMode = 'backend-ticket' | 'mock';

export default function DevelopmentControls({ scenario, onScenario, technical, onTechnical, mode, onMode }: {
  mode: DevelopmentMode; onMode: (value: DevelopmentMode) => void;
  scenario: MockScenario; onScenario: (value: MockScenario) => void;
  technical: boolean; onTechnical: (value: boolean) => void;
}) {
  const scenarioId = useId();
  const modeId = useId();
  return <div className="development-controls">
    <div className="development-mode"><label htmlFor={modeId}>Chế độ thử nghiệm</label>
      <select id={modeId} value={mode} onChange={(event) => onMode(event.target.value as DevelopmentMode)}>
        <option value="backend-ticket">Backend ảnh · DEMO</option><option value="mock">Mock · 4 bước DEMO</option>
      </select>
    </div>
    <details><summary>Development · Tùy chọn kiểm thử</summary>
    <div className="development-fields">
      {mode === 'mock' && <div className="scenario-field"><label htmlFor={scenarioId}>Mock scenario</label><select id={scenarioId} value={scenario} onChange={(event) => onScenario(event.target.value as MockScenario)}>
        {scenarios.map((value) => <option key={value} value={value}>{value}</option>)}
      </select></div>}
      <label className="technical-checkbox"><input type="checkbox" checked={technical} onChange={(event) => onTechnical(event.target.checked)} />Technical Mode · DEMO</label>
    </div>
    <p>Đổi chế độ sẽ reset giao diện và dừng camera. Backend dùng dữ liệu mẫu và chế độ AI do Backend cấu hình. Hủy tại giao diện không xóa phiên Backend; phiên tự hết hạn.</p>
    <p><a href="/camera-benchmark">Đo FPS camera trong 4 giây · không gửi ảnh Backend</a></p>
    </details>
  </div>;
}

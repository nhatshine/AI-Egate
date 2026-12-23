import { CheckCheck, CircleAlert, Layers3 } from 'lucide-react';
import AdminSessionTable from '../../admin/AdminSessionTable';
import type { AdminLog, AdminMetricsSnapshot } from '../../admin/contractTypes';

export default function AdminMetrics({ sessions, metrics, live = false }: { sessions: readonly AdminLog[]; metrics: AdminMetricsSnapshot | null; live?: boolean }) {
  const cards = [
    { label: 'Tổng số', value: metrics?.total, icon: Layers3, tone: 'blue' },
    { label: 'PASS', value: metrics?.pass, icon: CheckCheck, tone: 'green' },
    { label: 'FAIL', value: metrics?.fail, icon: CircleAlert, tone: 'red' },
  ];
  return <>
    <div className="admin-stats-grid">{cards.map(({ label, value, icon: Icon, tone }) => <article className="admin-stat" key={label}><div className="admin-stat-top"><span>{label}</span><i className={`admin-icon-${tone}`}><Icon size={19} /></i></div><strong>{value === undefined ? '—' : value.toLocaleString('vi-VN')}</strong></article>)}</div>
    <p className="admin-scope-note">Tổng quan tính trên tối đa 100.000 log theo nguồn metrics, có thể lớn hơn số dòng trong bảng. {!metrics && (live ? 'Chưa có metrics từ Gateway.' : 'Fixture này chưa có metrics tương ứng; không tính tổng nguồn từ batch.')}</p>
    <section className="admin-panel"><div className="admin-panel-header"><div><h2>Kết quả gần nhất</h2><p>Đang hiển thị {Math.min(sessions.length, 50)} / tối đa 50 log cuối trong batch đã tải. Không phải toàn bộ lịch sử.</p></div><span className="admin-read-only-label">Chỉ xem</span></div><AdminSessionTable rows={sessions} live={live} /></section>
  </>;
}

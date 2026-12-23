import { hourlyBuckets, summarizeSessions } from './model';
import type { AdminSession } from './types';

const series = [{ key: 'pass', label: 'PASS', color: '#18a77b' }, { key: 'fail', label: 'FAIL', color: '#ed6977' }, { key: 'pending', label: 'Đang xử lý', color: '#5685ec' }, { key: 'error', label: 'Lỗi kỹ thuật', color: '#e4a34a' }] as const;
export function AdminHourlyChart({ rows }: { rows: readonly AdminSession[] }) {
  const buckets = hourlyBuckets(rows); const max = Math.max(4, ...buckets.map((b) => b.pass + b.fail + b.pending + b.error));
  const width = 640; const height = 210; const plotHeight = 145; const left = 30; const slot = 590 / Math.max(1, buckets.length);
  return <><div className="admin-chart-legend">{series.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}</div>
    <svg className="admin-hourly-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Số phiên DEMO theo giờ: ${buckets.map((b) => `${b.hour}: ${b.pass + b.fail + b.pending + b.error}`).join(', ')}`}>
      {[0, 1, 2, 3, 4].map((n) => { const y = 20 + n * plotHeight / 4; return <g key={n}><line x1={left} y1={y} x2="625" y2={y} stroke="#e9eef5" strokeDasharray="4 4" /><text x="18" y={y + 4} textAnchor="end" fill="#8b98ac" fontSize="11">{Math.round(max * (4 - n) / 4)}</text></g>; })}
      {buckets.map((b, i) => { let offset = 0; return <g key={b.hour}>{series.map((s) => { const h = b[s.key] / max * plotHeight; const y = 20 + plotHeight - offset - h; offset += h;
        return <rect key={s.key} x={left + i * slot + slot * .25} y={y} width={Math.min(28, slot * .5)} height={h} rx="3" fill={s.color} />; })}<text x={left + i * slot + slot * .25 + Math.min(28, slot * .5) / 2} y="190" textAnchor="middle" fill="#7a879c" fontSize="11">{b.hour}</text></g>; })}
      {!buckets.length && <text x="320" y="95" textAnchor="middle" fill="#7a879c" fontSize="14">Chưa có dữ liệu trong ngày này</text>}
    </svg></>;
}
export function AdminDistribution({ rows }: { rows: readonly AdminSession[] }) {
  const summary = summarizeSessions(rows); let current = 0;
  const gradient = series.map((s) => { const start = current; current += summary.total ? summary[s.key] / summary.total * 100 : 0; return `${s.color} ${start}% ${current}%`; }).join(',');
  return <div className="admin-distribution"><div className="admin-donut" style={{ background: summary.total ? `conic-gradient(${gradient})` : '#e9eef5' }} aria-label={`${summary.total} phiên DEMO`} role="img"><div><strong>{summary.total}</strong><span>phiên mẫu</span></div></div>
    <dl>{series.map((s) => <div key={s.key}><dt><i style={{ background: s.color }} />{s.label}</dt><dd>{summary[s.key]} <small>{(summary.total ? summary[s.key] / summary.total * 100 : 0).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%</small></dd></div>)}</dl></div>;
}

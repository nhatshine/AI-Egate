import { Inbox } from 'lucide-react';
import StatusIndicator from '../components/StatusIndicator';
import { outcomeLabels } from './model';
import { formatAdminTimestamp } from './contractMapping';
import type { AdminOutcome } from './types';
import type { AdminLog } from './contractTypes';

export function AdminStatus({ outcome }: { outcome: AdminOutcome }) {
  return <StatusIndicator status={outcome === 'PASS' ? 'success' : outcome === 'FAIL' ? 'failed' : outcome === 'ERROR' ? 'error' : 'processing'} label={outcomeLabels[outcome]} announce={false} className="admin-status" />;
}
export function AdminEmpty({ title = 'Chưa có kết quả trong batch', description = 'Nguồn mẫu chưa có log kết quả cuối. Trang sẽ tiếp tục tự làm mới khi đang hiển thị.', action }: { title?: string; description?: string; action?: () => void }) {
  return <div className="admin-empty"><span><Inbox size={30} /></span><h3>{title}</h3><p>{description}</p>{action && <button type="button" onClick={action}>Xóa bộ lọc</button>}</div>;
}
export default function AdminSessionTable({ rows, live = false }: { rows: readonly AdminLog[]; live?: boolean; navigate?: (href: string) => void; compact?: boolean }) {
  if (!rows.length) return live ? <AdminEmpty description="Gateway chưa trả về log kết quả cuối. Trang sẽ tiếp tục tự làm mới khi đang hiển thị." /> : <AdminEmpty />;
  return <div className="admin-table-scroll" tabIndex={0} role="region" aria-label="Bảng kết quả gần nhất có thể cuộn ngang"><table className="admin-table admin-simple-table">
    <caption className="sr-only">Tối đa 50 log kết quả cuối trong batch {live ? 'Gateway' : 'fixtures'} đã tải</caption>
    <thead><tr><th scope="col">Mã phiên / vé</th><th scope="col">Thời gian tạo</th><th scope="col">Kết quả</th><th scope="col">Lý do FAIL</th></tr></thead>
    <tbody>{rows.slice(0, 50).map((row) => <tr key={row.id}><td><span className="admin-session-id">{row.id}</span><small>{row.ticketCode ?? '—'}</small></td><td><time dateTime={row.createdAt}>{formatAdminTimestamp(row.createdAt)}</time></td><td><AdminStatus outcome={row.outcome} /></td>
      <td className="admin-reason-cell">{row.issue ? <><span>{row.issue.message}</span><small>{row.issue.code}</small></> : row.outcome === 'FAIL' ? 'Chưa có mã lý do' : '—'}</td></tr>)}</tbody>
  </table></div>;
}

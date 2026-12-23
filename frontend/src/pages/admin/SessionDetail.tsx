import { ArrowLeft, CircleAlert } from 'lucide-react';
import KioskCard from '../../components/KioskCard';
import { AdminLink } from '../../admin/AdminLayout';
import { AdminStatus } from '../../admin/AdminSessionTable';
import { formatAdminTimestamp } from '../../admin/contractMapping';
import { adminLatencyKeys } from '../../admin/types';
import type { AdminLog } from '../../admin/contractTypes';

export default function AdminSessionDetail({ session, navigate, backHref }: { session: AdminLog; navigate: (href: string) => void; backHref: string }) {
  return <><AdminLink href={backHref} navigate={navigate} className="admin-back-link"><ArrowLeft size={17} />Quay lại danh sách phiên</AdminLink>
    <section className="admin-panel admin-session-summary"><div><p className="admin-eyebrow">LOG KẾT QUẢ CUỐI · FIXTURE DEMO</p><h2>{session.id}</h2><p>{formatAdminTimestamp(session.createdAt)}</p></div><AdminStatus outcome={session.outcome} /></section>
    {session.outcome === 'FAIL' && <div className="admin-result-notice admin-failure-notice" role="note"><CircleAlert size={23} /><div><h2>Kết quả FAIL · Dữ liệu tổng hợp</h2><p>{session.issue?.message ?? 'Bản ghi chưa cung cấp mã lý do FAIL.'}</p>{session.issue && <code>{session.issue.code}</code>}</div></div>}
    <p className="admin-scope-note">Chi tiết từ item đã tải trong batch, không phải API lịch sử theo ID. API chưa cung cấp timeline/trạng thái từng bước, trạng thái Face/Liveness riêng hoặc thiết bị Kiosk. Không suy ra các trạng thái này từ latency hay PASS/FAIL.</p>
    <div className="admin-detail-grid"><KioskCard heading="Thông tin bản ghi" description="ADMIN-01 · Chỉ đọc các trường có trong contract"><dl className="admin-info-list"><div><dt>Mã vé</dt><dd>{session.ticketCode ?? '—'}</dd></div><div><dt>Định danh đã che</dt><dd>{session.idNumberMasked ?? '—'}</dd></div><div><dt>Thời gian tạo phiên</dt><dd>{formatAdminTimestamp(session.createdAt)}</dd></div><div><dt>Nguồn</dt><dd>JSON fixtures offline · DEMO</dd></div><div><dt>Phạm vi</dt><dd>Batch đã tải, chưa có Admin detail API</dd></div></dl><p className="admin-privacy-note">Không có ảnh mặt, embedding hoặc số định danh nguyên bản. created_at là lúc tạo phiên, không phải lúc hoàn tất.</p></KioskCard>
      <KioskCard heading="Thời gian xử lý" description="DEMO · Bảy trường latency của bản ghi"><div className="admin-table-scroll" tabIndex={0} role="region" aria-label="Latency của bản ghi"><table className="admin-table admin-metrics-table"><caption className="sr-only">Thời gian xử lý, đơn vị milliseconds</caption><thead><tr><th scope="col">Chỉ số</th><th scope="col">ms</th></tr></thead><tbody>{adminLatencyKeys.map((key) => <tr key={key}><th scope="row">{key}</th><td>{session.latency[key] === undefined ? '—' : session.latency[key].toLocaleString('vi-VN', { maximumFractionDigits: 2 })}</td></tr>)}</tbody></table></div><p className="admin-chart-footnote">— là chưa được cung cấp, không phải 0 hay bằng chứng bước chưa chạy. Giữ total_ms từ response; không cộng các module.</p></KioskCard></div>
  </>;
}

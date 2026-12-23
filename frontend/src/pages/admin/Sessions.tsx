import { ChevronLeft, ChevronRight, ListFilter, Search, SlidersHorizontal, X } from 'lucide-react';
import AdminSessionTable, { AdminEmpty } from '../../admin/AdminSessionTable';
import { dateRangeError, paginate } from '../../admin/model';
import { adminCalendarDate, filterAdminLogs } from '../../admin/contractMapping';
import type { AdminFilters } from '../../admin/types';
import type { AdminLog } from '../../admin/contractTypes';

export default function AdminSessions({ sessions, filters, onFilters, page, onPage, navigate, onReset }: {
  sessions: readonly AdminLog[]; filters: AdminFilters; onFilters: (filters: AdminFilters) => void; page: number; onPage: (page: number) => void; navigate: (href: string) => void; onReset: () => void;
}) {
  const error = dateRangeError(filters.from, filters.to); const rows = filterAdminLogs(sessions, filters); const result = paginate(rows, page);
  const ambiguous = sessions.filter((row) => adminCalendarDate(row.createdAt) === null).length;
  const active = !!(filters.query || filters.outcome !== 'ALL' || filters.from || filters.to);
  return <section className="admin-panel admin-history-panel">
    <div className="admin-panel-header"><div><h2>Kết quả cuối đã tải <span className="admin-count">{sessions.length}</span></h2><p>Chỉ tìm/lọc và phân trang trong batch đã tải (limit mặc định 50, tối đa 200). Không phải toàn bộ DB.</p></div><span className="admin-sort-label"><ListFilter size={16} />{ambiguous ? 'Thứ tự nguồn' : 'Mới nhất trước'}</span></div>
    <div className="admin-filters"><label className="admin-search"><Search size={18} /><span className="sr-only">Tìm kiếm phiên</span><input type="search" placeholder="Tìm mã phiên, vé, lý do FAIL…" value={filters.query} onChange={(e) => onFilters({ ...filters, query: e.target.value })} /></label>
      <label><span>Kết quả</span><select value={filters.outcome} onChange={(e) => onFilters({ ...filters, outcome: e.target.value as AdminFilters['outcome'] })}><option value="ALL">Tất cả kết quả</option><option value="PASS">PASS</option><option value="FAIL">FAIL</option></select></label>
      <label><span>Từ ngày</span><input type="date" value={filters.from} aria-invalid={!!error} aria-describedby={error ? 'admin-date-error' : undefined} onChange={(e) => onFilters({ ...filters, from: e.target.value })} /></label>
      <label><span>Đến ngày</span><input type="date" value={filters.to} aria-invalid={!!error} aria-describedby={error ? 'admin-date-error' : undefined} onChange={(e) => onFilters({ ...filters, to: e.target.value })} /></label>
    </div>
    {error && <p className="admin-filter-error" role="alert" id="admin-date-error">{error}</p>}
    <p className="admin-batch-note">Ngày được lọc theo +07:00 khi timestamp có offset. {ambiguous > 0 && `${ambiguous} bản ghi chưa rõ múi giờ sẽ không tham gia bộ lọc ngày.`} API chưa cung cấp phiên đang xử lý hoặc lịch sử lỗi kỹ thuật.</p>
    <div className="admin-filter-summary"><span><SlidersHorizontal size={14} />{active ? 'Bộ lọc local trên batch' : 'Tất cả bản ghi trong batch fixtures'}</span><button disabled={!active} onClick={onReset}><X size={14} />Xóa bộ lọc</button></div>
    {rows.length ? <AdminSessionTable rows={result.items} navigate={navigate} /> : <AdminEmpty title={error ? 'Khoảng ngày chưa hợp lệ' : sessions.length ? 'Không tìm thấy phiên phù hợp' : 'Chưa có phiên xác thực'} description={error ?? (sessions.length ? 'Thay đổi từ khóa hoặc xóa bộ lọc để xem lại danh sách.' : 'Nguồn DEMO đang mô phỏng một danh sách trống.')} action={active ? onReset : undefined} />}
    <div className="admin-pagination"><p role="status" aria-live="polite">Hiển thị <strong>{result.start}–{result.end}</strong> / {result.total} kết quả lọc trong batch</p><div><button disabled={result.page <= 1} onClick={() => onPage(result.page - 1)} aria-label="Trang trước"><ChevronLeft size={16} /></button><span>Trang local <strong>{result.page}</strong> / {result.pageCount}</span><button disabled={result.page >= result.pageCount} onClick={() => onPage(result.page + 1)} aria-label="Trang sau"><ChevronRight size={16} /></button></div></div>
  </section>;
}

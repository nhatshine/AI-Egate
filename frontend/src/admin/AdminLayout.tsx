import { ArrowUpRight, Plane, Radio } from 'lucide-react';
import type { MouseEvent, ReactNode } from 'react';
import type { AdminFixtureMode } from './contractTypes';

// Retained for the earlier pages, which are no longer mounted by the dashboard entry.
export function AdminLink({ href, navigate, children, className, current }: {
  href: string; navigate: (href: string) => void; children: ReactNode; className?: string; current?: boolean;
}) {
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault(); navigate(href);
  };
  return <a href={href} onClick={onClick} className={className} aria-current={current ? 'page' : undefined}>{children}</a>;
}

export default function AdminLayout({ children, demo }: {
  children: ReactNode; demo?: { mode: AdminFixtureMode; onMode: (mode: AdminFixtureMode) => void };
}) {
  return <div className="admin-shell admin-simple">
    <a className="admin-skip" href="#admin-main">Chuyển đến nội dung quản trị</a>
    <header className="admin-simple-topbar"><a href={demo ? "/admin" : "/"} className="admin-brand"><span className="admin-brand-mark"><Plane size={23} /></span><span>AI eGate<small>QUẢN TRỊ · CHỈ ĐỌC</small></span></a>
      {demo && <a href="/" className="admin-text-link">Giao diện hành khách<ArrowUpRight size={16} /></a>}</header>
    <main id="admin-main" className="admin-main">
      <div className="admin-page-heading"><div><p className="admin-eyebrow">QUẢN TRỊ KIOSK</p><h1>Giám sát xác thực</h1><p>Theo dõi kết quả gần nhất tại Kiosk.</p></div><span className="admin-demo-pill"><Radio size={15} /> {demo ? 'DEMO' : 'GATEWAY'}</span></div>
      <div className="admin-demo-notice"><span className="admin-notice-dot" /><p>{demo ? <><strong>Đang xem dữ liệu mẫu.</strong> Tự làm mới JSON fixtures, chưa kết nối Admin API. Các phiên và số liệu không phải dữ liệu vận hành thật.</> : <><strong>Nguồn Admin Gateway.</strong> Chỉ đọc dữ liệu từ môi trường đang kết nối. Nên sử dụng một tab quản trị.</>}</p></div>
      {children}
      <footer className="admin-footer"><span>AI eGate · Quản trị chỉ đọc</span><span>Không sửa hoặc xóa dữ liệu</span></footer>
      {demo && <details className="admin-demo-controls"><summary>Tùy chọn DEMO</summary><div><label htmlFor="admin-demo-source">Dữ liệu thử</label>
        <select id="admin-demo-source" value={demo.mode} onChange={(event) => demo.onMode(event.target.value as AdminFixtureMode)}><option value="mixed">PASS + FAIL và metrics</option><option value="pass">Chỉ PASS</option><option value="fail">Chỉ FAIL</option><option value="empty">Danh sách trống và metrics rỗng</option><option value="401">401 · Chưa có quyền</option><option value="404">404 · Caddy private</option><option value="422">422 · Input chưa hợp lệ</option><option value="429">429 · Retry-After DEMO 3 giây</option><option value="500">500 · Lỗi hệ thống</option><option value="503">503 · Lỗi nguồn DB</option><option value="network">Lỗi mạng / TLS</option><option value="timeout">Chậm quá 10 giây · DEMO</option></select>
      </div></details>}
    </main>
  </div>;
}

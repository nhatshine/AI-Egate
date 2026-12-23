import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { CircleAlert, RefreshCw } from 'lucide-react';
import AdminLayout from './AdminLayout';
import AdminMetrics from '../pages/admin/Metrics';
import { AdminRefreshController, browserAdminRefreshEnvironment } from './AdminRefreshController';
import type { AdminFixtureMode, AdminFixtureSource } from './contractTypes';
import './admin.css';

const time = (at: number) => new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(new Date(at));
/** Shared dashboard; the entry point selects a source explicitly. */
export default function AdminDashboard({ source, demo }: { source: AdminFixtureSource; demo?: { mode: AdminFixtureMode; onMode: (mode: AdminFixtureMode) => void } }) {
  const controller = useMemo(() => new AdminRefreshController(source, browserAdminRefreshEnvironment), [source]);
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);
  useEffect(() => { controller.start(); return () => controller.stop(); }, [controller]);
  const disabled = state.refreshing || state.automatic !== 'active' || state.issue?.kind === 'rate-limit';
  const status = state.automatic === 'hidden' ? 'Tạm dừng khi tab bị ẩn' : state.automatic === 'stopped' ? 'Tự làm mới đã dừng' : state.refreshing ? (demo ? 'Đang đọc dữ liệu mẫu…' : 'Đang đọc dữ liệu Gateway…') : 'Tự làm mới mỗi 15 giây';
  return <AdminLayout demo={demo}>
    <div className="admin-refresh-toolbar"><div className="admin-refresh-state" role="status" aria-live="polite"><p><span className={`admin-refresh-dot admin-refresh-${state.automatic}`} />{status}</p><small>{state.updatedAt === null ? 'Chưa có lần đọc thành công' : <><span>Đã đọc lúc </span><time dateTime={new Date(state.updatedAt).toISOString()}>{time(state.updatedAt)}</time><span> (+07:00)</span></>}{state.stale && ' · Dữ liệu cũ'}</small></div>
      <button type="button" className="admin-refresh-button" onClick={() => { if (!disabled) controller.refresh(); }} aria-disabled={disabled}><RefreshCw size={17} className={state.refreshing ? 'admin-refresh-spin' : ''} />{state.refreshing ? 'Đang tải…' : 'Tải lại'}</button></div>
    {state.issue && <div className="admin-read-error" role="alert"><CircleAlert size={21} /><div><strong>{state.issue.title}{demo && ' · DEMO'}</strong><p>{state.issue.message}</p>{state.stale && <p>Dữ liệu bên dưới thuộc lần đọc thành công gần nhất, chưa phải dữ liệu mới.</p>}{state.issue.kind === 'rate-limit' && state.nextRefreshAt !== null && <p>Không tải lại trước {time(state.nextRefreshAt)} (+07:00).</p>}</div></div>}
    {state.data ? <AdminMetrics sessions={state.data.rows} metrics={state.data.metrics} live={!demo} /> : !state.issue ? <section className="admin-loading" aria-label="Đang tải dashboard"><p>{state.automatic === 'hidden' ? 'Mở lại tab để đọc dữ liệu.' : (demo ? 'Đang đọc JSON fixtures…' : 'Đang đọc Admin API…')}</p><div aria-hidden="true"><i /><i /><i /></div></section> : null}
  </AdminLayout>;
}

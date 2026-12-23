import { lazy, StrictMode, Suspense } from 'react';
import { createRoot } from 'react-dom/client';
import KioskApplication from './KioskApplication';
import './styles/global.css';

const root = document.getElementById('root');

if (!root) {
  throw new Error('Không tìm thấy phần tử khởi tạo ứng dụng.');
}

// Flag dựa trên Vite command, không bật lại bởi --mode hoặc biến môi trường phía client.
const CameraBenchmark = __KIOSK_DEVELOPMENT__ ? lazy(() => import('./pages/CameraBenchmark')) : null;
const ComponentPreview = __KIOSK_DEVELOPMENT__ ? lazy(() => import('./pages/ComponentPreview')) : null;
const AdminDemo = __KIOSK_DEVELOPMENT__ ? lazy(() => import('./admin/AdminApplication')) : null;

createRoot(root).render(
  <StrictMode>
    <ApplicationEntry />
  </StrictMode>,
);

function ApplicationEntry() {
  if (AdminDemo && (location.pathname === '/admin' || location.pathname.startsWith('/admin/'))) {
    return <Suspense fallback={<p role="status">Đang mở quản trị fixtures DEMO…</p>}><AdminDemo /></Suspense>;
  }
  if (CameraBenchmark && globalThis.location.pathname === '/camera-benchmark') {
    return <Suspense fallback={<p role="status">Đang mở phép đo camera…</p>}><CameraBenchmark /></Suspense>;
  }
  if (ComponentPreview && globalThis.location.pathname === '/ui-preview') {
    return <Suspense fallback={<p role="status">Đang mở bộ giao diện…</p>}><ComponentPreview /></Suspense>;
  }
  return <KioskApplication />;
}

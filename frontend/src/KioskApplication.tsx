import { lazy, Suspense } from 'react';
import { UnavailableVerificationApi } from './api/UnavailableVerificationApi';
import ServiceUnavailablePage from './pages/ServiceUnavailable';
import ProductionApplication from './ProductionApplication';

const DevelopmentApplication = __KIOSK_DEVELOPMENT__ ? lazy(() => import('./mocks/DevelopmentApplication')) : null;
const productionApi = new UnavailableVerificationApi();

/** Production uses the real transport; reserved development routes remain unavailable. */
export default function KioskApplication() {
  if (DevelopmentApplication) return <Suspense fallback={<p role="status">Đang mở môi trường phát triển…</p>}><DevelopmentApplication /></Suspense>;
  if (location.pathname !== '/') return <ServiceUnavailablePage message={productionApi.availability.message} />;
  return <ProductionApplication />;
}

import { useState } from 'react';
import App from './App';
import { BackendVerificationApi } from './api/BackendVerificationApi';
import { BrowserCameraProvider } from './camera/BrowserCameraProvider';

/** Same-origin Caddy HTTPS transport. No environment/URL/storage override, mock or automatic requests. */
export default function ProductionApplication() {
  // The bundle's presentation mode is selected at build time; API responses do not report STUB/REAL.
  const realTest = import.meta.env.MODE === 'real-test';
  const [api] = useState(() => new BackendVerificationApi({ baseUrl: '/api/v1', requestTimeoutMs: 15_000, demo: !realTest }));
  const [camera] = useState(() => new BrowserCameraProvider());
  return <App api={api} cameraProvider={camera} backendTicket production testMode={realTest ? 'real-test' : 'stub'} />;
}

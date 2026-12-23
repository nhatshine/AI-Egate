import { useEffect, useMemo, useState } from 'react';
import AdminDashboard from './AdminDashboard';
import { createAdminFixtureSource } from './fixtureSource';
import type { AdminFixtureMode } from './contractTypes';

/** Development-only fixture entry. */
export default function AdminApplication() {
  const [mode, setMode] = useState<AdminFixtureMode>('mixed');
  const source = useMemo(() => createAdminFixtureSource(mode, 180, 50), [mode]);
  useEffect(() => {
    const dashboard = () => { if (location.pathname !== '/admin' || location.search) history.replaceState(null, '', '/admin'); };
    dashboard(); addEventListener('popstate', dashboard); return () => removeEventListener('popstate', dashboard);
  }, []);
  return <AdminDashboard source={source} demo={{ mode, onMode: setMode }} />;
}

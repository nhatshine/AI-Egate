export type AdminRoute = { page: 'overview' | 'sessions' | 'not-found' } | { page: 'detail'; id: string };
export const isAdminPath = (path: string) => path === '/admin' || path.startsWith('/admin/');
export const sessionHref = (id: string) => `/admin/sessions/${encodeURIComponent(id)}`;
export function parseAdminRoute(path: string): AdminRoute {
  const clean = path.replace(/\/+$/, '');
  if (clean === '/admin') return { page: 'overview' };
  if (clean === '/admin/sessions') return { page: 'sessions' };
  const match = /^\/admin\/sessions\/([^/]+)$/.exec(clean);
  if (match) { try { return { page: 'detail', id: decodeURIComponent(match[1]) }; } catch { /* Malformed URL is a view error, not a verification FAIL. */ } }
  return { page: 'not-found' };
}
import type { AdminFilters } from './types.ts';

export function parseAdminFilters(search: string): AdminFilters {
  const params = new URLSearchParams(search); const outcome = params.get('outcome');
  return { query: params.get('q') ?? '', outcome: outcome && ['PASS', 'FAIL', 'PENDING', 'ERROR'].includes(outcome) ? outcome as AdminFilters['outcome'] : 'ALL', from: params.get('from') ?? '', to: params.get('to') ?? '' };
}
export function readAdminPage(search: string) {
  const page = Number(new URLSearchParams(search).get('page') ?? 1);
  return Number.isFinite(page) && page >= 1 ? Math.floor(page) : 1;
}
export function adminListHref(filters: AdminFilters, page = 1) {
  const params = new URLSearchParams();
  if (filters.query) params.set('q', filters.query);
  if (filters.outcome !== 'ALL') params.set('outcome', filters.outcome);
  if (filters.from) params.set('from', filters.from);
  if (filters.to) params.set('to', filters.to);
  if (Number.isFinite(page) && page > 1) params.set('page', String(Math.floor(page)));
  return `/admin/sessions${params.size ? `?${params}` : ''}`;
}
export const adminDetailHref = (id: string, filters: AdminFilters, page = 1) => sessionHref(id) + adminListHref(filters, page).slice('/admin/sessions'.length);

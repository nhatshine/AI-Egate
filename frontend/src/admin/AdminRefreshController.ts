import { AdminReadError } from './readError.ts';
import type { AdminFixtureSource, AdminReadIssue, AdminSnapshot } from './contractTypes.ts';

export const ADMIN_REFRESH_MS = 15_000;
export interface AdminRefreshEnvironment {
  now(): number;
  hidden(): boolean;
  setTimer(fn: () => void, ms: number): number;
  clearTimer(id: number): void;
  subscribeVisibility(fn: () => void): () => void;
}
export interface AdminRefreshState {
  data: AdminSnapshot | null;
  updatedAt: number | null;
  refreshing: boolean;
  stale: boolean;
  issue: AdminReadIssue | null;
  automatic: 'active' | 'hidden' | 'stopped';
  nextRefreshAt: number | null;
}
/** Owns only read scheduling. No transport, credentials or verification decisions. */
export class AdminRefreshController {
  private state: AdminRefreshState = { data: null, updatedAt: null, refreshing: false, stale: false, issue: null, automatic: 'active', nextRefreshAt: null };
  private listeners = new Set<() => void>();
  private started = false;
  private blocked = false;
  private retryAt = 0;
  private generation = 0;
  private timer: number | null = null;
  private request: AbortController | null = null;
  private unsubscribeVisibility: (() => void) | null = null;
  constructor(private readonly source: AdminFixtureSource, private readonly env: AdminRefreshEnvironment) {}
  getSnapshot = (): AdminRefreshState => this.state;
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  private publish(patch: Partial<AdminRefreshState>) { this.state = { ...this.state, ...patch }; for (const listener of this.listeners) listener(); }
  private clearTimer() { if (this.timer !== null) this.env.clearTimer(this.timer); this.timer = null; }
  private schedule(at: number) {
    this.clearTimer();
    if (!this.started || this.env.hidden() || this.blocked) return;
    this.publish({ nextRefreshAt: at });
    this.timer = this.env.setTimer(() => { this.timer = null; this.refresh(); }, Math.min(2_147_483_647, Math.max(0, at - this.env.now())));
  }
  start() {
    if (this.started) return;
    this.started = true;
    this.unsubscribeVisibility = this.env.subscribeVisibility(this.visibilityChanged);
    this.visibilityChanged();
  }
  stop() {
    this.started = false; this.clearTimer(); this.generation++;
    this.request?.abort(); this.request = null;
    this.unsubscribeVisibility?.(); this.unsubscribeVisibility = null;
    this.publish({ refreshing: false, automatic: 'stopped', nextRefreshAt: null });
  }
  private visibilityChanged = () => {
    if (this.env.hidden()) {
      this.clearTimer(); this.generation++; this.request?.abort(); this.request = null;
      this.publish({ refreshing: false, automatic: 'hidden', nextRefreshAt: null });
    } else {
      this.publish({ automatic: this.blocked ? 'stopped' : 'active' });
      this.refresh();
    }
  };
  refresh = () => {
    if (!this.started || this.env.hidden() || this.blocked || this.request) return;
    if (this.env.now() < this.retryAt) { this.schedule(this.retryAt); return; }
    this.clearTimer();
    const request = new AbortController(); this.request = request; const generation = ++this.generation;
    this.publish({ refreshing: true, issue: null, nextRefreshAt: null });
    void this.source.load(request.signal).then((data) => {
      if (!this.started || generation !== this.generation) return;
      this.request = null; this.retryAt = 0;
      this.publish({ data: { ...data, rows: data.rows.slice(0, 50) }, updatedAt: this.env.now(), refreshing: false, stale: false, issue: null });
      this.schedule(this.env.now() + ADMIN_REFRESH_MS);
    }, (error: unknown) => {
      if (!this.started || generation !== this.generation) return;
      this.request = null;
      const issue: AdminReadIssue = error instanceof AdminReadError ? error.issue : {
        kind: 'service', title: 'Dữ liệu quản trị chưa hợp lệ', message: 'Chưa thể đọc dữ liệu theo contract. Kiểm tra nguồn trước khi thử lại.', canRetry: false, retryAfterSeconds: null,
      };
      this.blocked = !issue.canRetry;
      const delay = Math.max(ADMIN_REFRESH_MS, (issue.retryAfterSeconds ?? 0) * 1000);
      this.retryAt = issue.kind === 'rate-limit' ? this.env.now() + delay : 0;
      this.publish({ issue, refreshing: false, stale: this.state.data !== null, automatic: this.blocked ? 'stopped' : 'active' });
      this.schedule(this.env.now() + delay);
    });
  };
}

export const browserAdminRefreshEnvironment: AdminRefreshEnvironment = {
  now: () => Date.now(), hidden: () => document.hidden,
  setTimer: (fn, ms) => window.setTimeout(fn, ms), clearTimer: (id) => window.clearTimeout(id),
  subscribeVisibility: (fn) => { document.addEventListener('visibilitychange', fn); return () => document.removeEventListener('visibilitychange', fn); },
};

import type { AdminReadIssue } from './contractTypes.ts';

export class AdminReadError extends Error {
  readonly issue: AdminReadIssue;
  constructor(issue: AdminReadIssue) { super(issue.message); this.name = 'AdminReadError'; this.issue = issue; }
}

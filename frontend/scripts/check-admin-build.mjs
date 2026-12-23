import assert from 'node:assert/strict';
import console from 'node:console';
import { readFile, readdir } from 'node:fs/promises';
import { URL } from 'node:url';
const dist = new URL('../dist-admin/', import.meta.url);
const top = (await readdir(dist)).sort();
assert.deepEqual(top, ['assets', 'index.html'], 'Gateway only serves index.html and assets/ for this bundle');
const html = await readFile(new URL('index.html', dist), 'utf8');
const links = [...html.matchAll(/(?:src|href)=["']([^"']+)["']/g)].map((m) => m[1]);
assert.ok(links.some((link) => link.endsWith('.js')));
for (const link of links) {
  assert.match(link, /^\/assets\/[\w.-]+$/, 'Static URL must be allowed by Gateway');
  await readFile(new URL(link.slice(1), dist));
}
const assets = await readdir(new URL('assets/', dist));
assert.ok(assets.every((name) => /\.(?:js|css)$/.test(name)), 'No source maps or unexpected files');
const js = (await Promise.all(assets.filter((name) => name.endsWith('.js')).map((name) => readFile(new URL(`assets/${name}`, dist), 'utf8')))).join('\n');
assert.ok(js.includes('/api/v1/admin/sessions') && js.includes('/api/v1/admin/metrics'));
for (const marker of ['X-Admin-Token', '/api/v1/admin/wipe', 'synthetic-admin-pass-001', 'DEMO-20261125-', 'MockVerificationApi', 'DEMO_PRIVATE_CODE', '/camera-benchmark', '/api/v1/verification']) assert.ok(!js.includes(marker), `Unexpected private/demo runtime: ${marker}`);
assert.ok(!/(?:https?|wss?):\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?=[:/"'\s]|$)/i.test(js));
console.log('PASS Admin artifact: isolated entry, Gateway static allowlist, two read endpoints, no fixture records or token.');

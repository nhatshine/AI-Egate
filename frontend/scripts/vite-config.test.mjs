import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, URL } from 'node:url';
import { resolveConfig } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));

test('development server proxies API requests to the configured Backend', async () => {
  const config = await resolveConfig({ root }, 'serve', 'development', 'development', false);
  assert.ok(config.server.proxy?.['/api']);
});

test('production preview cannot inherit an API proxy from the development server', async () => {
  const config = await resolveConfig({ root }, 'serve', 'production', 'production', true);
  assert.deepEqual(Object.keys(config.preview.proxy ?? {}), []);
});

test('production build does not configure a development API proxy', async () => {
  const config = await resolveConfig({ root }, 'build', 'production', 'production', false);
  assert.deepEqual(Object.keys(config.server.proxy ?? {}), []);
});

test('REAL test display build keeps development routes closed and has no API proxy', async () => {
  const config = await resolveConfig({ root }, 'build', 'real-test', 'real-test', false);
  assert.equal(config.define.__KIOSK_DEVELOPMENT__, 'false');
  assert.deepEqual(Object.keys(config.server.proxy ?? {}), []);
});

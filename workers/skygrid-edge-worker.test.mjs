import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import worker from './skygrid-edge-worker.js';

const origin = 'https://origin.example.org';
const env = { SKYGRID_UPSTREAM: origin };
const request = (path, init) => new Request('https://edge.example.org' + path, init);

test('Wrangler selects the Skygrid entry and checks its target', () => {
  const config = JSON.parse(readFileSync('wrangler.jsonc', 'utf8'));
  assert.equal(config.name, 'skygrid');
  assert.equal(config.main, 'workers/skygrid-edge-worker.js');
  assert.equal(config.build.command, 'node workers/check-target.cjs');
  const check = (vars) => spawnSync(process.execPath, ['workers/check-target.cjs'], { env: vars }).status;
  assert.equal(check({}), 0);
  assert.equal(check({ WORKERS_CI: '1', WRANGLER_CI_OVERRIDE_NAME: 'skygrid' }), 0);
  assert.equal(check({ WORKERS_CI: '1' }), 1);
  assert.equal(check({ WRANGLER_CI_OVERRIDE_NAME: 'mute-thunder-aa20' }), 1);
});

test('no fallback, self-loop or credentials in the upstream URL', async t => {
  const network = t.mock.method(globalThis, 'fetch', async () => new Response('unexpected'));
  for (const upstream of [undefined, 'bad', 'http://origin.example.org', 'https://edge.example.org',
    'https://user:pass@origin.example.org', origin + '/path', origin + '?key=abc']) {
    const response = await worker.fetch(request('/api'), { SKYGRID_UPSTREAM: upstream });
    assert.equal(response.status, 503);
    assert.equal(response.headers.get('cache-control'), 'no-store');
    assert.equal((await response.json()).upstreamConfigured, false);
  }
  assert.equal(network.mock.callCount(), 0);
});

test('health distinguishes configuration from live origin proof', async () => {
  assert.equal((await worker.fetch(request('/health'), {})).status, 503);
  const response = await worker.fetch(request('/health'), env);
  const health = await response.json();
  assert.equal(response.status, 200);
  assert.equal(health.upstreamHealth, 'unverified');
  assert.equal(JSON.stringify(health).includes(origin), false);
  assert.equal((await worker.fetch(request('/', { method: 'OPTIONS' }), {})).status, 204);
});

test('GET keeps the query and retries a transient failure on the configured origin', async t => {
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.equal(url, origin + '/data?a=1');
    assert.equal(init.redirect, 'manual');
    return ++calls === 1 ? new Response(null, { status: 503 }) : new Response('ok');
  });
  const response = await worker.fetch(request('/data?a=1', { headers: { authorization: 'fixture' } }), env);
  assert.equal(calls, 2);
  assert.equal(await response.text(), 'ok');
  assert.equal(response.headers.get('cache-control'), 'private, no-store');
});

test('POST body passes once, including on upstream error', async t => {
  const network = t.mock.method(globalThis, 'fetch', async (_, init) => {
    assert.equal(await new Response(init.body).text(), 'sample');
    return new Response('busy', { status: 503 });
  });
  const response = await worker.fetch(request('/submit', { method: 'POST', body: 'sample' }), env);
  assert.equal(response.status, 503);
  assert.equal(network.mock.callCount(), 1);
  assert.equal(response.headers.get('cache-control'), 'private, no-store');
});

test('a failed write returns a sanitized response without retry', async t => {
  const network = t.mock.method(globalThis, 'fetch', async () => { throw new Error(origin); });
  const response = await worker.fetch(request('/submit', { method: 'POST', body: 'sample' }), env);
  assert.equal(response.status, 502);
  assert.equal(network.mock.callCount(), 1);
  assert.equal((await response.text()).includes(origin), false);
});

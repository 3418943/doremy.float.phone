#!/usr/bin/env node
// Exercise the packaged launcher, not npm run dev. Only a throwaway loopback
// fixture: a healthy anonymous web response must NOT imply working logins.
import assert from 'node:assert/strict';
import {spawn, spawnSync} from 'node:child_process';
import {randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {chmodSync, mkdtempSync, rmSync, symlinkSync, writeFileSync} from 'node:fs';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';

assert.equal(process.argv.length, 3, 'Pass the freshly built release directory.');
const dir = resolve(process.argv[2]);
const node = process.execPath;
const server = join(dir, 'serve.mjs');
const testDir = mkdtempSync(join(tmpdir(), 'float-synthetic-'));
const file = join(testDir, 'fixture.json');
const key = () => 'synthetic_' + randomBytes(24).toString('base64url');
const role = key();
const host = '127.0.0.1';
const env = {NEXT_PUBLIC_SELF_HOSTED_MODE: 'true', HOST: '0.0.0.0', SUPABASE_SERVICE_ROLE_KEY: key()};
const listen = async mock => {
  mock.listen(0, host);
  await once(mock, 'listening');
  return String(mock.address().port);
};
let requests = 0, unexpected = 0;
const db = createServer((req, res) => {
  requests++;
  const url = new URL(req.url, 'http://' + host);
  if (req.method !== 'GET' || url.pathname !== '/rest/v1/app_users'
      || url.searchParams.get('username') !== 'eq.fixture_owner'
      || req.headers.apikey !== role || req.headers.authorization !== 'Bearer ' + role) unexpected++;
  res.writeHead(503, {'Content-Type': 'application/json'}).end('{"message":"fixture backend unavailable"}');
});
const probe = createServer();
let app;
try {
  const backendPort = await listen(db);
  const port = await listen(probe);
  await new Promise(resolve => probe.close(resolve));
  const config = {SUPABASE_URL: 'http://' + host + ':' + backendPort,
    SUPABASE_SERVICE_ROLE_KEY: role, ACCOUNT_GATE_SECRET: key(), SUPABASE_ANON_KEY: key()};
  const write = overrides => writeFileSync(file, JSON.stringify({...config, ...overrides}), {mode: 0o600});
  let rejected = 0;
  function reject(path = file, p = port) {
    const result = spawnSync(node, [server, path, p], {env, timeout: 4000, encoding: 'utf8'});
    assert.equal(result.status, 2);
    assert.equal(result.stdout, '');
    assert.match(result.stderr, /^Float rehearsal rejected:/);
    assert(!result.stderr.includes(role));
    rejected++;
  }
  for (const change of [
    {SUPABASE_URL: 'https://example.invalid'}, {SUPABASE_URL: 'http://' + host + ':' + port},
    {NEXT_PUBLIC_SELF_HOSTED_MODE: 'true'}, {SUPABASE_ANON_KEY: role}, {ACCOUNT_GATE_SECRET: 'not-a-fixture'},
  ]) {
    write(change);
    reject();
  }
  write({});
  reject(file, '80');
  reject(file, '65536');
  const alias = join(testDir, 'link.json');
  symlinkSync(file, alias);
  reject(alias);
  chmodSync(file, 0o644);
  reject();
  chmodSync(file, 0o600);
  app = spawn(node, [server, file, port], {env, stdio: ['ignore', 'pipe', 'ignore']});
  await new Promise((resolve, reject) => {
    let output = '';
    const timer = setTimeout(() => reject(new Error('startup timed out')), 30000);
    const finish = err => { clearTimeout(timer); err ? reject(err) : resolve(); };
    app.once('error', finish);
    app.once('exit', () => finish(new Error('launcher exited')));
    app.stdout.on('data', chunk => {
      output += chunk;
      if (output.includes('[server] prod ready at http://localhost:' + port + '\n')) finish();
    });
  });
  const health = spawnSync(node, [join(dir, 'health.mjs'), port], {env: {}, timeout: 20000, encoding: 'utf8'});
  assert.equal(health.status, 0, 'anonymous probe failed');
  assert.deepEqual(JSON.parse(health.stdout),
    {web: 'up', guestGate: 'closed', database: 'not_checked', login: 'not_checked'});
  assert.equal(requests, 0);
  const response = await fetch('http://' + host + ':' + port + '/api/auth/login', {
    signal: AbortSignal.timeout(10000), redirect: 'error', method: 'POST',
    headers: {'Content-Type': 'application/json', Connection: 'close'},
    body: JSON.stringify({username: 'fixture_owner', password: key()}),
  });
  // This version maps a configured backend error to HTTP 400, not 503.
  assert.equal(response.status, 400);
  assert.equal(response.headers.getSetCookie().length, 0);
  const data = await response.json();
  assert.equal(data.ok, false);
  assert(data.error === 'fixture backend unavailable');
  assert.equal(requests, 1);
  assert.equal(unexpected, 0);
  console.log(JSON.stringify({rejected, loopbackStartup: true, anonymous: 'ok',
    backendOutage: 'login_denied', syntheticLookups: requests}));
} finally {
  if (app?.pid && app.exitCode === null && !app.signalCode) {
    const stopped = once(app, 'exit');
    const force = setTimeout(() => app.kill('SIGKILL'), 4000);
    app.kill('SIGTERM');
    try { await stopped; } finally { clearTimeout(force); }
  }
  for (const mock of [db, probe]) {
    if (mock.listening) {
      mock.close();
      mock.closeAllConnections();
    }
  }
  rmSync(testDir, {recursive: true, force: true});
}

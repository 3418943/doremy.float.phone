#!/usr/bin/env node
// Run from a disposable checkout after the account-mode build. No host, URL,
// credential or .env inputs. Uses Float's production entry point, not a dev server.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createHash, pbkdf2Sync, randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {lstatSync, readFileSync, readdirSync} from 'node:fs';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';

const host = '127.0.0.1';
const random = () => randomBytes(24).toString('base64url');
const sid = 'ai_phone_account_session';
const gate = 'ai_phone_account_gate';
const password = random(), salt = random(), roleKey = random(), anonKey = random(), secret = random();
const user = {id: 'acct_' + random(), username: 'fixture_owner', status: 'active',
  password_hash: 'pbkdf2_sha256$210000$' + salt + '$' +
    pbkdf2Sync(password, salt, 210000, 32, 'sha256').toString('base64url')};
const sessions = new Map();
const passed = [];
let unexpected = 0, lookups = 0, touches = 0, phase = 'arguments';
async function check(name, fn) {
  phase = name;
  const result = await fn();
  passed.push(name);
  return result;
}

// This only serves one synthetic existing user; there is no registration or
// activation-code handler. Unknown operations fail the entire rehearsal.
const db = createServer(async (req, res) => {
  try {
    assert.equal(req.headers.apikey, roleKey);
    assert.equal(req.headers.authorization, 'Bearer ' + roleKey);
    const {pathname, searchParams} = new URL(req.url, 'http://127.0.0.1');
    let input = '';
    for await (const chunk of req) { input += chunk; assert(input.length < 8192); }
    const body = JSON.parse(input || '{}');
    let data = [];
    switch (req.method + ' ' + pathname) {
      case 'GET /rest/v1/app_users':
        assert.equal(searchParams.get('username'), 'eq.' + user.username);
        lookups++;
        data = [user];
        break;
      case 'PATCH /rest/v1/app_users':
        assert.equal(searchParams.get('id'), 'eq.' + user.id);
        assert.deepEqual(Object.keys(body).sort(), ['last_login_at', 'updated_at']);
        touches++;
        break;
      case 'POST /rest/v1/app_sessions':
        assert.equal(body.user_id, user.id);
        assert.match(body.token_hash, /^[0-9a-f]{64}$/);
        assert(Date.parse(body.expires_at) > Date.now());
        sessions.set(body.token_hash, body);
        break;
      case 'POST /rest/v1/rpc/app_get_current_account': {
        const session = sessions.get(body.p_token_hash);
        if (session && Date.parse(session.expires_at) > Date.now()) data = [user];
        break;
      }
      case 'DELETE /rest/v1/app_sessions':
        assert(sessions.delete(searchParams.get('token_hash')?.replace(/^eq\./, '')));
        break;
      default: throw new Error();
    }
    res.writeHead(200, {'Content-Type': 'application/json'}).end(JSON.stringify(data));
  } catch {
    unexpected++;
    res.writeHead(400, {'Content-Type': 'application/json'}).end('{}');
  }
});
async function listen(server) {
  server.listen(0, host);
  await once(server, 'listening');
  return server.address().port;
}
async function freePort() {
  const probe = createServer();
  const port = await listen(probe);
  await new Promise(resolve => probe.close(resolve));
  return port;
}
let app, origin, backend;
async function start(port, configured) {
  const env = {
    NODE_ENV: 'production', NEXT_TELEMETRY_DISABLED: '1',
    NEXT_PUBLIC_SELF_HOSTED_MODE: 'false', PORT: String(port), HOST: host,
    ...(configured ? {SUPABASE_URL: backend, SUPABASE_SERVICE_ROLE_KEY: roleKey,
      SUPABASE_ANON_KEY: anonKey, ACCOUNT_GATE_SECRET: secret} : {}),
  };
  origin = 'http://' + host + ':' + port;
  app = spawn(process.execPath, ['scripts/local-next-server.mjs', '--prod'],
    {env, stdio: ['ignore', 'pipe', 'ignore']});
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error()), 30000);
    let output = '';
    const fail = () => { clearTimeout(timer); reject(new Error()); };
    app.once('error', fail).once('exit', fail);
    app.stdout.on('data', chunk => {
      output = (output + chunk).slice(-4096);
      if (output.includes('[server] prod ready at http://localhost:' + port + '\n')) {
        clearTimeout(timer);
        resolve();
      }
    });
  });
}
async function stop() {
  if (!app?.pid || app.exitCode !== null || app.signalCode) return;
  const stopped = once(app, 'exit');
  const force = setTimeout(() => app.kill('SIGKILL'), 4500);
  app.kill('SIGTERM');
  try { await stopped; } finally { clearTimeout(force); }
}
async function request(path, status, cookie = '', body) {
  assert(app?.pid && app.exitCode === null && !app.signalCode);
  const url = new URL(path, origin);
  assert.equal(url.origin, origin);
  const res = await fetch(url, {
    redirect: 'error', signal: AbortSignal.timeout(15000),
    headers: {cookie, 'Content-Type': 'application/json', connection: 'close'},
    ...(body ? {method: 'POST', body: JSON.stringify(body)} : {}),
  });
  assert.equal(res.status, status);
  const text = await res.text();
  for (const hidden of [roleKey, secret, password, user.password_hash]) assert(!text.includes(hidden));
  if (!path.startsWith('/api/')) return {text, headers: res.headers};
  assert.match(res.headers.get('content-type') || '', /application\/json/i);
  return {data: JSON.parse(text), headers: res.headers};
}
function cookiePair(headers, key, clear = false) {
  const matches = headers.getSetCookie().filter(s => s.startsWith(key + '='));
  assert.equal(matches.length, 1);
  const [pair, ...flags] = matches[0].split(/;\s*/);
  for (const flag of ['httponly', 'secure', 'samesite=lax', 'path=/']) {
    assert(flags.some(s => s.toLowerCase() === flag));
  }
  assert.equal(pair === key + '=', clear);
  assert(flags.some(s => clear ? /^max-age=0$/i.test(s) : /^max-age=[1-9]\d*$/i.test(s)));
  return pair;
}
async function browserRehearsal(port) {
  // Optional Linux test runner, not an application dependency. No existing profile.
  phase = 'browser_setup';
  const {chromium} = createRequire(import.meta.url)('playwright');
  const browser = await chromium.launch({
    executablePath: process.env.FLOAT_TEST_CHROMIUM || '/usr/bin/chromium',
    args: ['--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
  });
  try {
    const context = await browser.newContext({serviceWorkers: 'block', viewport: {width: 390, height: 844}});
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      const allowed = url.origin === origin && (url.pathname === '/' ||
        /^\/api\/auth\/(me|login|logout)$/.test(url.pathname) ||
        /^\/(_next\/static\/|fonts\/|images\/|icon-|manifest\.webmanifest)/.test(url.pathname));
      return allowed ? route.continue() : route.abort();
    });
    await context.routeWebSocket('**/*', socket => socket.close());
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    await check('browser_existing_login', async () => {
      await page.goto(origin, {waitUntil: 'domcontentloaded'});
      await page.locator('input[autocomplete="username"]').fill(user.username);
      await page.locator('input[autocomplete="current-password"]').fill(password);
      assert.equal(await page.locator('input[autocomplete="one-time-code"]').inputValue(), '');
      await page.locator('.account-gate-form button[type="submit"]').click();
      await page.locator('.splash-root').waitFor();
      const cookies = await context.cookies();
      for (const key of [sid, gate]) {
        assert(cookies.some(c => c.name === key && c.httpOnly && c.secure && c.sameSite === 'Lax'));
      }
    });
    await check('browser_restart_reload_same_account', async () => {
      await stop();
      await start(port, true);
      const response = page.waitForResponse(origin + '/api/auth/me');
      await page.reload({waitUntil: 'domcontentloaded'});
      assert.equal((await (await response).json()).account.id, user.id);
      await page.locator('.splash-root').waitFor();
    });
    await check('browser_logout_reload_signed_out', async () => {
      const ok = await page.evaluate(async () => (await fetch('/api/auth/logout', {method: 'POST'})).ok);
      assert(ok);
      await page.reload({waitUntil: 'domcontentloaded'});
      await page.locator('.account-gate-form').waitFor();
      assert.equal(sessions.size, 0);
    });
    console.log('Chromium ' + browser.version() + ' (isolated 390x844 profile, service workers blocked)');
  } finally { await browser.close(); }
}

async function main() {
  await check('isolated_checkout', () => {
    assert(process.argv.length === 2 || (process.argv.length === 3 && process.argv[2] === '--browser'));
    assert(Number(process.versions.node.split('.')[0]) >= 22);
    assert(!readdirSync('.').some(f => f.startsWith('.env') && f !== '.env.example'));
    for (const file of ['scripts', '.next', 'node_modules']) assert(lstatSync(file).isDirectory());
    assert(lstatSync('.next/BUILD_ID').isFile());
    const localServer = 'scripts/local-next-server.mjs';
    assert(lstatSync(localServer).isFile());
    assert.equal(createHash('sha256').update(readFileSync(localServer)).digest('hex'),
      '7f6eec0225fe7915293126a819e81d3468839ecf9ef165699e502ea11da2ea7b');
  });
  const port = await freePort();
  await check('no_backend_returns_503', async () => {
    await start(port, false);
    const me = await request('/api/auth/me', 503);
    assert.equal(me.data.account, null);
    assert.equal(me.data.ok, false);
    await stop();
  });
  await check('production_entrypoint', async () => {
    backend = 'http://' + host + ':' + await listen(db);
    await start(port, true);
  });
  await check('home_and_its_static_assets', async () => {
    const {text, headers} = await request('/', 200);
    assert.match(headers.get('content-type') || '', /text\/html/i);
    assert.match(text, /<title>float<\/title>/i);
    for (const ext of ['js','css']) {
      const asset = [...text.matchAll(/(?:src|href)="(\/_next\/static\/[^"]+)"/g)]
        .map(m => m[1]).find(url => url.split('?')[0].endsWith('.' + ext));
      assert(asset);
      const res = await request(asset, 200);
      assert.match(res.headers.get('content-type') || '', ext === 'js' ? /javascript/i : /text\/css/i);
      assert(res.text.length > 0);
    }
  });
  await check('guest_denied_no_store', async () => {
    assert.equal((await request('/api/auth/me', 200)).data.account, null);
    const denied = await request('/api/online/config', 401);
    assert.equal(denied.data.ok, false);
    assert.match(denied.headers.get('cache-control') || '', /\bno-store\b/i);
    assert.equal(lookups + touches + sessions.size, 0);
  });
  const {session, cookies} = await check('existing_user_no_invite_and_secure_cookies', async () => {
    const login = await request('/api/auth/login', 200, '', {username: user.username, password});
    assert.equal(login.data.account.id, user.id);
    assert.equal(lookups, 1);
    assert.equal(touches, 1);
    assert.equal(sessions.size, 1);
    const session = cookiePair(login.headers, sid);
    assert(sessions.has(createHash('sha256').update(session.slice(sid.length + 1)).digest('hex')));
    return {session, cookies: session + '; ' + cookiePair(login.headers, gate)};
  });
  const verifyConfig = async cookie => {
    const {data} = await request('/api/online/config', 200, cookie);
    assert.deepEqual(data, {ok: true, configured: true, supabaseUrl: backend, anonKey});
  };
  await check('authorised_public_config_only', () => verifyConfig(cookies));
  await check('app_restart_same_session', async () => {
    await stop();
    await start(port, true);
    assert.equal((await request('/api/auth/me', 200, cookies)).data.account.id, user.id);
    await verifyConfig(cookies);
  });
  await check('session_only_refresh_gate', async () => {
    await request('/api/online/config', 401, session);
    const refreshed = await request('/api/auth/me', 200, session);
    assert.equal(refreshed.data.account.id, user.id);
    await verifyConfig(session + '; ' + cookiePair(refreshed.headers, gate));
  });
  await check('logout_invalidates_session', async () => {
    const logout = await request('/api/auth/logout', 200, cookies, {});
    assert.equal(logout.data.ok, true);
    cookiePair(logout.headers, sid, true);
    cookiePair(logout.headers, gate, true);
    assert.equal(sessions.size, 0);
    assert.equal((await request('/api/auth/me', 200, cookies)).data.account, null);
    await request('/api/online/config', 401);
  });
  if (process.argv[2] === '--browser') await browserRehearsal(port);
  await check('no_other_mock_operations', () => assert.equal(unexpected, 0));
}
try {
  await main();
  console.log(JSON.stringify({runtime: process.version, arch: process.arch,
    entry: 'local-next-server --prod', transport: process.argv[2] === '--browser' ? 'HTTP loopback, manual + browser cookies' : 'HTTP loopback, manual cookies',
    database: 'synthetic existing account, in-memory HTTP fixture', passed}, null, 2));
} catch {
  console.error('Float rehearsal failed at ' + phase + '. No response bodies or credentials logged.');
  process.exitCode = 1;
} finally {
  await stop();
  if (db.listening) { db.close(); db.closeAllConnections(); }
}

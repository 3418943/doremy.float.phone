#!/usr/bin/env node
// Real packaged Next.js, local TLS terminator, synthetic account and throwaway
// Chromium trust database. This is deliberately NOT a production proxy.
import assert from 'node:assert/strict';
import {execFileSync, spawn} from 'node:child_process';
import {createHash, pbkdf2Sync, randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {createServer as httpServer, request as httpRequest} from 'node:http';
import {createServer as tlsServer, request as tlsRequest} from 'node:https';
import {createRequire} from 'node:module';
import {isAbsolute, join, resolve} from 'node:path';

const a = 'a.float-rehearsal.test', b = 'b.float-rehearsal.test';
const allowedHosts = new Set([a, b]);
const local = '127.0.0.1';
const sid = 'ai_phone_account_session', gate = 'ai_phone_account_gate';
const random = () => randomBytes(24).toString('base64url');
const secret = () => 'synthetic_' + random();
const hash = value => createHash('sha256').update(value).digest('hex');
const pass = random(), salt = random(), key = secret(), anon = secret(), signing = secret();
const user = {id: 'acct_' + random(), username: 'fixture_owner', display_name: '合成账号', status: 'active',
  password_hash: 'pbkdf2_sha256$210000$' + salt + '$' +
    pbkdf2Sync(pass, salt, 210000, 32, 'sha256').toString('base64url')};
const sessions = new Map(), observations = [], passed = [];
let unexpected = 0, linked = 0, withdrawn = 0, phase = 'inputs';
let privateDir, backend, proxy, app, browser, frontendPort, upstreamPort, ca, stageUrl;

const listen = async server => {
  server.listen(0, local);
  await once(server, 'listening');
  return server.address().port;
};
async function closeServer(server) {
  if (!server?.listening) return;
  await new Promise(resolve => {
    server.close(resolve);
    server.closeAllConnections();
  });
}
async function stopApp() {
  if (!app?.pid || app.exitCode !== null || app.signalCode) return;
  const stopped = once(app, 'exit');
  const force = setTimeout(() => app.kill('SIGKILL'), 4000);
  app.kill('SIGTERM');
  try { await stopped; } finally { clearTimeout(force); }
}
async function step(name, run) {
  phase = name;
  const output = await run();
  passed.push(name);
  return output;
}
function cert(bin, args, env) {
  return execFileSync(bin, args, {cwd: privateDir, env, timeout: 15000, stdio: 'pipe'});
}
function fixture() {
  return httpServer(async (req, res) => {
    try {
      assert(req.headers.apikey === key && req.headers.authorization === 'Bearer ' + key);
      const url = new URL(req.url, 'http://' + local);
      let data = [], input = '';
      for await (const chunk of req) { input += chunk; assert(input.length < 8192); }
      const body = JSON.parse(input || '{}');
      switch (req.method + ' ' + url.pathname) {
        case 'GET /rest/v1/app_users':
          assert(url.searchParams.get('username') === 'eq.' + user.username);
          data = [user];
          break;
        case 'PATCH /rest/v1/app_users':
          assert(url.searchParams.get('id') === 'eq.' + user.id);
          break;
        case 'POST /rest/v1/app_sessions':
          assert(body.user_id === user.id && /^[0-9a-f]{64}$/.test(body.token_hash));
          assert(Date.parse(body.expires_at) > Date.now());
          sessions.set(body.token_hash, body);
          linked++;
          break;
        case 'POST /rest/v1/rpc/app_get_current_account':
          if (sessions.has(body.p_token_hash)) data = [user];
          break;
        case 'DELETE /rest/v1/app_sessions':
          assert(sessions.delete(url.searchParams.get('token_hash')?.replace(/^eq\./, '')));
          withdrawn++;
          break;
        default: throw Error();
      }
      res.writeHead(200, {'content-type': 'application/json'}).end(JSON.stringify(data));
    } catch {
      unexpected++;
      res.writeHead(400, {'content-type': 'application/json'}).end('{}');
    }
  });
}
function stripHopByHop(headers) {
  const result = {...headers};
  const hop = ['connection','keep-alive','proxy-authenticate','proxy-authorization','te',
    'trailer','transfer-encoding','upgrade', ...String(headers.connection || '').split(',').map(s => s.trim().toLowerCase())];
  for (const name of hop) delete result[name];
  return result;
}
const staticPath = path => /^\/_next\/static\//.test(path);
const safePath = path => path === '/' || staticPath(path) || /^(\/api\/auth\/(me|login|logout)|\/api\/online\/config)$/.test(path)
  || /^\/(fonts\/|images\/|icon-|manifest\.webmanifest$)/.test(path);
function terminateTls(req, res) {
  const authority = req.headers.host;
  const hostname = req.socket.servername;
  // Freeze both browser-visible identities to the ephemeral TLS listener.
  if (!allowedHosts.has(hostname) || authority !== hostname + ':' + frontendPort
      || !req.url?.startsWith('/') || req.url.startsWith('//')) {
    res.writeHead(421, {'cache-control': 'private, no-store'}).end();
    return;
  }
  const uri = new URL(req.url, 'https://' + authority);
  if (uri.host !== authority || !safePath(uri.pathname)) {
    res.writeHead(404, {'cache-control': 'private, no-store'}).end();
    return;
  }
  const forward = stripHopByHop(req.headers);
  for (const header of Object.keys(forward))
    if (header === 'forwarded' || header === 'x-real-ip' || header.startsWith('x-forwarded-')) delete forward[header];
  Object.assign(forward, {host: authority, 'x-forwarded-host': authority,
    'x-forwarded-proto': 'https', 'x-forwarded-port': String(frontendPort),
    'x-forwarded-for': req.socket.remoteAddress, connection: 'close'});
  if (!staticPath(uri.pathname)) {
    // Do not pass conditional cache hits on the authenticated/test routes.
    for (const name of ['if-none-match','if-modified-since']) delete forward[name];
  }
  observations.push({hostname, path: uri.pathname, method: req.method, trusted:
    forward.host === authority && forward['x-forwarded-host'] === authority &&
    forward['x-forwarded-proto'] === 'https' && forward['x-forwarded-port'] === String(frontendPort)
    && forward['x-forwarded-for'] === local && !forward.forwarded && !forward['x-real-ip'],
    hasSession: String(forward.cookie || '').split(';').some(x => x.trim().startsWith(sid + '='))});
  const to = httpRequest({hostname: local, port: upstreamPort, method: req.method,
    path: uri.pathname + uri.search, headers: forward, agent: false, timeout: 12000}, upstream => {
    const headers = stripHopByHop(upstream.headers);
    if (!staticPath(uri.pathname) || upstream.headers['set-cookie']) {
      for (const h of ['etag','last-modified','age','cdn-cache-control','netlify-cdn-cache-control','vercel-cdn-cache-control']) delete headers[h];
      headers['cache-control'] = 'private, no-store';
    }
    res.writeHead(upstream.statusCode || 502, headers);
    upstream.pipe(res);
  });
  to.on('timeout', () => to.destroy());
  to.on('error', () => {
    if (!res.headersSent) res.writeHead(502, {'cache-control': 'private, no-store'});
    res.end();
  });
  req.on('aborted', () => to.destroy());
  req.pipe(to);
}
const nodeGet = (hostname, path, trusted = true) => new Promise((resolve, reject) => {
  const req = tlsRequest({hostname: local, servername: hostname, port: frontendPort,
    path, headers: {host: hostname + ':' + frontendPort}, agent: false, rejectUnauthorized: true,
    ...(trusted ? {ca} : {}), timeout: 8000}, res => {
    let text = '';
    res.setEncoding('utf8');
    res.on('data', d => { text += d; if (text.length > 4_000_000) req.destroy(new Error('Output limit')); });
    res.on('end', () => resolve({status: res.statusCode, headers: res.headers, text}));
  });
  req.on('timeout', () => req.destroy(new Error('TLS request timeout')));
  req.on('error', reject);
  req.end();
});
const noStore = value => assert(/(?:^|,\s*)no-store\b/i.test(value || ''), 'cache policy must prohibit storage');
const browserEnv = home => ({HOME: home, XDG_CACHE_HOME: join(home, 'cache'), XDG_CONFIG_HOME: join(home, 'config'),
  XDG_DATA_HOME: join(home, '.local/share'), PATH: '/usr/local/bin:/usr/bin:/bin', LANG: 'C.UTF-8'});
const noNetwork = [
  '--disable-background-networking', '--no-proxy-server', '--disable-extensions',
  '--host-resolver-rules=MAP ' + a + ' 127.0.0.1, MAP ' + b + ' 127.0.0.1, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
];
try {
  assert(process.platform === 'linux' && process.getuid() > 0);
  assert(process.argv.length === 3 && isAbsolute(process.env.FLOAT_TEST_CHROMIUM || ''));
  const release = resolve(process.argv[2]);
  const meta = JSON.parse(readFileSync(join(release, 'float-release.json'), 'utf8'));
  assert(meta.scope === 'isolated-rehearsal' && meta.accountMode === true && meta.node === process.version);
  assert(meta.inputDigest === 'ed0094f07b944c51cc1eaac07b5f86eda973e3bb159912a396d1130586c1e329');
  assert(hash(readFileSync(join(release, 'serve.mjs'))) ===
    '64fa2ae97d063d0264699a9726ce28253ff4a1a939d9686688839088f219659c');
  const {chromium} = createRequire(import.meta.url)('playwright');
  privateDir = mkdtempSync('/tmp/float-https-');
  process.umask(0o077);
  const goodHome = join(privateDir, 'trusted-home'), badHome = join(privateDir, 'empty-home');
  for (const home of [goodHome,badHome]) mkdirSync(home);
  const clean = browserEnv(goodHome);
  await step('one_ephemeral_ca_two_sans', () => {
    cert('openssl', ['req','-new','-x509','-newkey','rsa:2048','-nodes','-days','1',
      '-keyout','ca.key','-out','ca.pem','-subj','/CN=Float rehearsal ephemeral CA',
      '-addext','basicConstraints=critical,CA:TRUE,pathlen:0','-addext','keyUsage=critical,keyCertSign,cRLSign'], clean);
    cert('openssl', ['req','-new','-newkey','rsa:2048','-nodes','-keyout','leaf.key','-out','site.req',
      '-subj','/CN=' + a], clean);
    writeFileSync(join(privateDir, 'site.ext'), 'basicConstraints=critical,CA:FALSE\n'
      + 'keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n'
      + 'subjectAltName=DNS:' + a + ',DNS:' + b + '\n', {mode: 0o600});
    cert('openssl', ['x509','-req','-in','site.req','-CA','ca.pem','-CAkey','ca.key','-CAcreateserial',
      '-days','1','-sha256','-out','site.pem','-extfile','site.ext'], clean);
    ca = readFileSync(join(privateDir,'ca.pem'));
    for (const p of [join(goodHome, '.local/share/pki/nssdb'), join(goodHome, '.pki/nssdb')]) {
      mkdirSync(p, {recursive:true});
      cert('certutil', ['-N','--empty-password','-d','sql:' + p], clean);
      cert('certutil', ['-A','-d','sql:' + p,'-n','Float rehearsal CA','-t','C,,','-i',join(privateDir,'ca.pem')], clean);
    }
  });
  backend = fixture();
  const backendPort = await listen(backend);
  stageUrl = 'http://' + local + ':' + backendPort;
  const config = join(privateDir,'synthetic.json');
  writeFileSync(config, JSON.stringify({SUPABASE_URL: stageUrl, SUPABASE_SERVICE_ROLE_KEY: key,
    SUPABASE_ANON_KEY: anon, ACCOUNT_GATE_SECRET: signing}), {mode: 0o600});
  const portProbe = httpServer();
  upstreamPort = await listen(portProbe);
  await closeServer(portProbe);
  async function start() {
    app = spawn(process.execPath, [join(release,'serve.mjs'), config, String(upstreamPort)],
      {env: {},stdio:['ignore','pipe','ignore']});
    await new Promise((resolve,reject) => {
      let text = '';
      const timer = setTimeout(() => reject(new Error('app start timeout')), 30000);
      const finish = err => { clearTimeout(timer); err ? reject(err) : resolve(); };
      app.on('error', finish);
      app.on('exit', () => finish(new Error('app exit')));
      app.stdout.on('data', chunk => {
        text += chunk;
        if (text.includes('[server] prod ready at http://localhost:' + upstreamPort + '\n')) finish();
      });
    });
  }
  await step('packaged_next_and_proxy_loopback_only', async () => {
    await start();
    proxy = tlsServer({key: readFileSync(join(privateDir,'leaf.key')), cert: readFileSync(join(privateDir,'site.pem')),
      minVersion: 'TLSv1.2', requestTimeout: 15000}, terminateTls);
    frontendPort = await listen(proxy);
    assert(proxy.address().address === local && backend.address().address === local);
  });
  const oa = 'https://' + a + ':' + frontendPort, ob = 'https://' + b + ':' + frontendPort;
  await step('tls_names_verified_untrusted_clients_rejected', async () => {
    for (const host of [a,b]) {
      const r = await nodeGet(host, '/api/auth/me');
      assert(r.status === 200 && JSON.parse(r.text).account === null);
      noStore(r.headers['cache-control']);
    }
    await assert.rejects(nodeGet(a,'/',false), err =>
      ['UNABLE_TO_VERIFY_LEAF_SIGNATURE','UNABLE_TO_GET_ISSUER_CERT_LOCALLY','SELF_SIGNED_CERT_IN_CHAIN'].includes(err.code));
    browser = await chromium.launch({executablePath:process.env.FLOAT_TEST_CHROMIUM, env:browserEnv(badHome),args:noNetwork});
    const untrusted = await browser.newContext({ignoreHTTPSErrors:false,serviceWorkers:'block'});
    const page = await untrusted.newPage();
    await assert.rejects(page.goto(oa,{timeout:10000}), /ERR_CERT_AUTHORITY_INVALID/);
    await browser.close();
    browser = undefined;
  });
  await step('public_static_and_canonical_forwarding', async () => {
    const r = await nodeGet(a, '/');
    assert(r.status === 200 && /<title>float<\/title>/i.test(r.text));
    noStore(r.headers['cache-control']);
    const asset = [...r.text.matchAll(/src="(\/_next\/static\/[^"]+\.js)"/g)][0]?.[1];
    assert(asset);
    const js = await nodeGet(a, asset);
    assert(js.status === 200 && js.text.length > 0);
    assert(/\bimmutable\b/.test(js.headers['cache-control'] || ''));
    assert(observations.length >= 4 && observations.every(observed => observed.trusted));
  });
  browser = await chromium.launch({executablePath:process.env.FLOAT_TEST_CHROMIUM, env:clean,args:noNetwork});
  const context = await browser.newContext({ignoreHTTPSErrors:false,serviceWorkers:'block',viewport:{width:390,height:844}});
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    return [oa,ob].includes(url.origin) && safePath(url.pathname) ? route.continue() : route.abort();
  });
  await context.routeWebSocket('**/*', socket => socket.close());
  const page = await context.newPage(), secondary = await context.newPage();
  page.setDefaultTimeout(15000); secondary.setDefaultTimeout(15000);
  async function authJson(tab,path,method='GET') {
    const r = await tab.evaluate(async ({path,method}) => {
      const response = await fetch(path,{method,credentials:'same-origin'});
      return {status:response.status, cache:response.headers.get('cache-control'), data:await response.json()};
    },{path,method});
    noStore(r.cache);
    assert(!JSON.stringify(r.data).includes(key) && !JSON.stringify(r.data).includes(signing)
      && !JSON.stringify(r.data).includes(pass) && !JSON.stringify(r.data).includes(user.password_hash));
    return r;
  }
  const me = tab => authJson(tab,'/api/auth/me');
  const online = tab => authJson(tab,'/api/online/config');
  await step('browser_https_login_and_secure_host_only_cookies', async () => {
    const nav = await page.goto(oa,{waitUntil:'domcontentloaded'});
    assert(nav.ok() && page.url().startsWith(oa));
    assert((await me(page)).data.account === null);
    await page.locator('input[autocomplete="username"]').fill(user.username);
    await page.locator('input[autocomplete="current-password"]').fill(pass);
    assert((await page.locator('input[autocomplete="one-time-code"]').inputValue()) === '');
    const response = page.waitForResponse(oa + '/api/auth/login');
    await page.locator('.account-gate-form button[type="submit"]').click();
    const login = await response;
    assert(login.status() === 200);
    noStore(await login.headerValue('cache-control'));
    const wires = await login.headerValues('set-cookie');
    assert(wires.length === 2 && wires.every(cookie => !/;\s*domain=/i.test(cookie)));
    const cookies = await context.cookies([oa]);
    for (const name of [sid,gate])
      assert(cookies.some(c => c.name === name && c.domain === a && c.path === '/' && c.httpOnly && c.secure && c.sameSite === 'Lax'));
    const who = await me(page);
    assert(who.status === 200 && who.data.account.id === user.id && sessions.size === 1);
  });
  await step('other_hostname_has_no_session_and_no_cached_data', async () => {
    const nav = await secondary.goto(ob,{waitUntil:'domcontentloaded'});
    assert(nav.ok() && secondary.url().startsWith(ob));
    assert((await context.cookies([ob])).every(c => ![sid,gate].includes(c.name)));
    assert((await me(secondary)).data.account === null);
    const deny = await online(secondary), own = await online(page);
    assert(deny.status === 401 && deny.data.ok === false);
    assert(own.status === 200 && own.data.supabaseUrl === stageUrl && own.data.anonKey === anon);
    assert(observations.some(x => x.hostname === b && x.path === '/api/auth/me')
      && observations.filter(x => x.hostname === b).every(x => !x.hasSession)
      && observations.some(x => x.hostname === a && x.path === '/api/online/config' && x.hasSession));
  });
  await step('restart_logout_and_fresh_anonymous_responses', async () => {
    await stopApp();
    await start();
    assert((await me(page)).data.account.id === user.id);
    const gone = await authJson(page,'/api/auth/logout','POST');
    assert(gone.status === 200 && gone.data.ok === true && sessions.size === 0);
    const before = observations.filter(x => x.hostname === a && x.path === '/api/auth/me').length;
    assert((await me(page)).data.account === null && (await online(page)).status === 401);
    assert(observations.filter(x => x.hostname === a && x.path === '/api/auth/me').length > before);
    assert((await context.cookies([oa])).every(c => ![sid,gate].includes(c.name)));
    assert(observations.every(x => x.trusted) && linked === 1 && withdrawn === 1 && unexpected === 0);
  });
  console.log(JSON.stringify({node:process.version,arch:process.arch,
    chromium:browser.version(), transport:'TLS to two test hostnames; all sockets loopback',
    backend:'synthetic HTTP fixture', passed},null,2));
} catch (error) {
  const line = String(error.stack || '').split('\n').find(v => v.includes('/test-https-proxy.mjs:'));
  console.error('Float HTTPS rehearsal failed phase: ' + phase + (line ? ' (' + line.trim() + ')' : ''));
  process.exitCode = 1;
} finally {
  const stopped = await Promise.allSettled([browser?.close(), closeServer(proxy), stopApp(), closeServer(backend)]);
  if (privateDir) rmSync(privateDir,{recursive:true,force:true});
  if (stopped.some(result => result.status === 'rejected')) {
    console.error('A temporary rehearsal process or listener did not shut down cleanly.');
    process.exitCode = 1;
  }
}

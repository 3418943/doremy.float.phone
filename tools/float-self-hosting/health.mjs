#!/usr/bin/env node
// Anonymous checks only. No database claims: /api/auth/me may not query it.
import assert from 'node:assert/strict';

try {
  const port = process.argv[2];
  assert(process.argv.length === 3 && /^[1-9][0-9]{3,4}$/.test(port) && +port >= 1024 && +port < 65536);
  const get = async (path, status) => {
    const res = await fetch('http://127.0.0.1:' + port + path, {
      signal: AbortSignal.timeout(5000), redirect: 'error', headers: {Connection: 'close'},
    });
    assert.equal(res.status, status);
    return res;
  };
  const html = await get('/', 200);
  assert.match(html.headers.get('content-type') || '', /text\/html/i);
  assert.match(await html.text(), /<title>float<\/title>/i);
  const me = await (await get('/api/auth/me', 200)).json();
  assert(me.ok === true && me.account === null);
  const restricted = await get('/api/online/config', 401);
  assert.match(restricted.headers.get('cache-control') || '', /\bno-store\b/i);
  assert.equal((await restricted.json()).ok, false);
  console.log(JSON.stringify({web: 'up', guestGate: 'closed', database: 'not_checked', login: 'not_checked'}));
} catch {
  console.error('Float web/anonymous gate check failed; no database or login claim.');
  process.exitCode = 1;
}

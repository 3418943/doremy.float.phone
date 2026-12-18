#!/usr/bin/env node
// Synthetic PostgreSQL account rehearsal. Always creates its own cluster;
// no database URL, existing database, data export or password input accepted.
import assert from 'node:assert/strict';
import {execFileSync, spawn, spawnSync} from 'node:child_process';
import {createHash, randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {registerHooks} from 'node:module';
import {createServer} from 'node:net';
import {isAbsolute, join, resolve} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';

const sha256 = value => createHash('sha256').update(value).digest('hex');
const random = () => randomBytes(24).toString('base64url');
const input = (path, allowed) => {
  const value = readFileSync(path, 'utf8');
  assert(allowed.includes(sha256(value)), 'Reviewed input digest mismatch');
  return value;
};
const source = resolve(process.argv[2] || '.');
const schemaRoot = resolve(process.argv[3] || source);
const account = 'docs/account-supabase.sql';
const all = 'docs/supabase-all-in-one.sql';
const basePin = 'd9de7a455b2ce7a35e450f1b4f8e08ca863f9b325b452294ccf15143c86ffcf8';
const fixedPin = '043d4e2493bfe48baa03b07d6c922e8c25343e800b091fff2a3e27dc69c0e792';
const checks = [];
let dir, env, started = false, stopped = true, stage = 'inputs';
const owner = 'float_fixture_owner';
const host = '127.0.0.1';
const portProbe = createServer();
const execute = (bin, args, opts = {}) =>
  execFileSync(join(process.env.PG_BIN, bin), args, {env, cwd: dir, timeout: 35000,
    stdio: ['pipe', 'pipe', 'pipe'], encoding: 'utf8', ...opts}).trim();
const pg = (db, applicationName = 'float-fixture') =>
  [join(process.env.PG_BIN, 'psql'), ['-wqAXt', '-v', 'ON_ERROR_STOP=1', '-d', db],
    {cwd: dir, env: {...env, PGAPPNAME: applicationName}, stdio: ['pipe', 'pipe', 'pipe']}];
const sql = (db, input, options = {}) =>
  execute('psql', [...pg(db)[1], ...(options.single ? ['--single-transaction', '-f', '-'] : [])], {input});
const mark = name => checks.push(name);
const lit = text => "'" + text.replaceAll("'", "''") + "'";
const runCase = (db, statement, error) => {
  const [binary, args, opts] = pg(db);
  const result = spawnSync(binary, args, {...opts, input: 'SET ROLE service_role;\n' + statement,
    timeout: 15000, encoding: 'utf8'});
  if (error) assert(result.status !== 0 && result.stderr?.includes(error), 'Wrong rejection reason');
  else assert(result.status === 0, 'Expected service-role statement to succeed');
  return result.stdout?.trim();
};
async function stopChild(child) {
  if (!child?.pid || child.exitCode !== null || child.signalCode) return;
  const stopped = once(child, 'close');
  child.kill('SIGTERM');
  const force = setTimeout(() => child.kill('SIGKILL'), 3000);
  try { await stopped; } finally { clearTimeout(force); }
}
async function barrier(db, fixtureHash, invite) {
  const lock = spawn(...pg(db, 'float-fixture-coordinator'));
  const clients = [];
  lock.stderr.resume();
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('race barrier deadline')), 10000);
    const done = error => { clearTimeout(timer); error ? reject(error) : resolve(); };
    let seen = '';
    lock.on('error', done);
    lock.on('close', () => done(new Error('race barrier exited')));
    lock.stdout.on('data', data => { seen += data; if (seen.includes('row_locked\n')) done(); });
    lock.stdin.on('error', done);
    lock.stdin.write("BEGIN;\nSELECT code FROM public.activation_codes WHERE code=" + lit(invite)
      + " FOR UPDATE;\n\\echo row_locked\n");
  }).catch(async error => { await stopChild(lock); throw error; });
  try {
    for (let i = 0; i < 8; i++) {
      const child = spawn(...pg(db, 'float-fixture-race-' + i));
      clients.push(child);
      child.stdout.resume();
      child.stderr.resume();
      child.stdin.on('error', () => {});
      const id = 'acct_fixture_concurrent_' + i;
      child.stdin.end("SET ROLE service_role;\nSELECT (public.app_register_account("
        + [id, 'fixture_concurrent_' + i, fixtureHash, '并发合成', invite].map(lit).join(',')
        + ")).id;\n");
    }
    const results = Promise.all(clients.map(child => once(child, 'close')));
    let waiters = 0;
    for (let n = 0; n < 80; n++) {
      waiters = Number(sql(db, "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE "
        + "'float-fixture-race-%' AND wait_event_type='Lock';"));
      if (waiters === clients.length) break;
      await delay(65);
    }
    assert(waiters === clients.length, 'Not all clients queued behind the held row lock');
    lock.stdin.end('COMMIT;\n');
    assert((await results).filter(([status]) => status === 0).length === 1, 'Invitation race failed');
    const count = sql(db, "SELECT used_count || ':' || (SELECT count(*) FROM public.app_users"
      + " WHERE id LIKE 'acct_fixture_concurrent_%') FROM public.activation_codes WHERE code=" + lit(invite) + ";");
    assert(count === '1:1', 'Invitation or account count inconsistent after race');
  } finally {
    await stopChild(lock);
    await Promise.all(clients.map(stopChild));
  }
}

try {
  assert(process.platform === 'linux' && process.getuid() > 0);
  assert(Number(process.versions.node.split('.')[0]) >= 24);
  assert(process.argv.length === 3 || process.argv.length === 4);
  assert(isAbsolute(process.env.PG_BIN || ''));
  if (process.env.PG_SHARE) assert(isAbsolute(process.env.PG_SHARE));
  const ddl = input(join(schemaRoot, account), [basePin, fixedPin]);
  const fixed = sha256(ddl) === fixedPin;
  const sourceDdl = input(join(source, account), [basePin, fixedPin]);
  const oldHasClosedAcl = sha256(sourceDdl) === fixedPin;
  const allInOne = input(join(schemaRoot, all), [
    '92f5025bdf9c3ebad1460c3244ffce29c1eb844658656fa9a00ff8a18b043f4c',
    '94305aa53e23d0134290eaace57912e9e44c4c59c0a30b3811906eb9c189c0a3',
  ]);
  const matching = allInOne.split('-- ==================== ' + account + ' ====================')[1]
    .split('-- ==================== docs/verify-supabase.sql ====================')[0];
  assert(ddl.trim() === matching.trim(), 'Account sections differ');
  const egress = input(join(source, 'docs/supabase-egress-optimization.sql'),
    ['1f15f0eab5a4a1c72f3b9a41f1aa2f1115665ad127e8cb92b29991d3ffddcd25']);
  const currentAccountSql = egress.split('create or replace function public.app_market_list')[0];
  assert(currentAccountSql.includes('grant execute on function public.app_get_current_account'));
  for (const [path, hash] of Object.entries({
    'lib/account-cookie-constants.ts': '714d1c4abadae32cb540986f60de9bb00b476a654eb1c83a29d8a2d80c65cc24',
    'lib/self-hosting.ts': '6279f82dd0d670afc6e52d5e51291152a6b562c9f286d8fc3ed034977a64f9c2',
    'lib/server/account-auth.ts': 'a4688df74cee5513411330a13042706b920b7508c198cf9fc7fc459ab0749c75',
    'lib/server/supabase-rest.ts': '64537253bf9e65b014ec19cbe546b4c96feef59f4603d6d26e3afb2709f2dd2a',
  })) input(join(source, path), [hash]);
  const hooks = registerHooks({resolve(specifier, context, next) {
    return next(context.parentURL?.endsWith('/lib/server/account-auth.ts')
      && ['../account-cookie-constants', '../self-hosting', './supabase-rest'].includes(specifier)
      ? specifier + '.ts' : specifier, context);
  }});
  const auth = await import(pathToFileURL(join(source, 'lib/server/account-auth.ts')).href);
  hooks.deregister();
  mark('source_pins_two_account_paths_and_actual_password_helper');

  stage = 'start_ephemeral_local_pg';
  dir = mkdtempSync('/tmp/float-account-');
  process.umask(0o077);
  portProbe.listen(0, host);
  await once(portProbe, 'listening');
  const port = String(portProbe.address().port);
  await new Promise(resolve => portProbe.close(resolve));
  const secret = random();
  const pf = join(dir, 'init-pass');
  writeFileSync(pf, secret + '\n', {mode: 0o600});
  const pgpass = join(dir, 'pgpass');
  writeFileSync(pgpass, [host, port, '*', owner, secret].join(':') + '\n', {mode: 0o600});
  env = {PATH: '/usr/bin:/bin', HOME: dir, LC_ALL: 'C.UTF-8', TZ: 'UTC',
    PGHOST: host, PGPORT: port, PGUSER: owner, PGPASSFILE: pgpass, PGCONNECT_TIMEOUT: '4'};
  if (process.env.LD_LIBRARY_PATH) env.LD_LIBRARY_PATH = process.env.LD_LIBRARY_PATH;
  execute('initdb', ['-D', join(dir, 'data'), '-U', owner, '--auth-host=scram-sha-256',
    '--auth-local=reject', '--pwfile=' + pf, '--locale=C.UTF-8', '--encoding=UTF8',
    ...(process.env.PG_SHARE ? ['-L', process.env.PG_SHARE] : [])]);
  rmSync(pf);
  started = true;
  stopped = false;
  execute('pg_ctl', ['-D', join(dir, 'data'), '-l', join(dir, 'server.log'), '-wt', '20',
    '-o', '-c listen_addresses=127.0.0.1 -c unix_socket_directories= -c ssl=off -p ' + port, 'start']);
  assert(sql('postgres', "SELECT current_setting('listen_addresses')='127.0.0.1' "
    + "AND inet_server_addr()=inet '127.0.0.1' AND current_user=" + lit(owner) + ";") === 't');
  const pgVersion = sql('postgres', "SELECT current_setting('server_version');");
  mark('temporary_nonroot_scram_loopback_only');

  stage = 'schemas_and_acl_catalog';
  sql('postgres', "CREATE ROLE anon NOLOGIN; CREATE ROLE authenticated NOLOGIN;"
    + "CREATE ROLE acl_probe NOLOGIN; CREATE ROLE service_role NOLOGIN BYPASSRLS;"
    + "CREATE DATABASE fixture_old; CREATE DATABASE fixture_restored; CREATE DATABASE fixture_all;");
  const defaults = 'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO anon,authenticated,service_role;';
  const reg = "'public.app_register_account(text,text,text,text,text)'";
  const access = (db, func) => sql(db,
    "SELECT string_agg(CASE WHEN has_function_privilege(r," + func + ",'EXECUTE') THEN '1' ELSE '0' END,'' ORDER BY i)"
    + " FROM (VALUES (1,'anon'),(2,'authenticated'),(3,'acl_probe'),(4,'service_role')) AS roles(i,r);");
  for (const [db, definition, expectClosed] of [
    ['fixture_old', sourceDdl, oldHasClosedAcl], ['fixture_all', matching, fixed],
  ]) {
    sql(db, 'BEGIN;\n' + defaults + definition + '\nROLLBACK;');
    assert(sql(db, 'SELECT to_regprocedure(' + reg + ') IS NULL;') === 't',
      'DDL unexpectedly escaped its outer transaction');
    sql(db, defaults + definition, {single: true});
    assert(access(db, reg) === (expectClosed ? '0001' : '1111'), 'Unexpected registration role matrix');
    assert(sql(db, "SELECT count(*) FROM pg_class WHERE relrowsecurity AND relname IN "
      + "('app_users','app_sessions','activation_codes');") === '3');
  }
  sql('fixture_old', currentAccountSql, {single: true});
  const current = "'public.app_get_current_account(text,timestamptz,integer)'";
  assert(access('fixture_old', current) === '0001');
  sql('fixture_old', 'GRANT SELECT,INSERT,UPDATE,DELETE ON public.app_users,public.activation_codes,public.app_sessions TO service_role;');
  mark('read_only_role_grants_two_ddl_paths_all_tables_rls');

  stage = 'populate_and_restore_fixture';
  const pwd = random(), ph = auth.hashPassword(pwd), token = auth.hashSessionToken(random());
  const expiredToken = auth.hashSessionToken(random());
  const uid = 'acct_fixture_old';
  const oldInvite = random(), rollbackInvite = random(), raceInvite = random(), expiredInvite = random(), disabledInvite = random();
  const ids = [uid, 'fixture_owner', ph, '原合成旧账号'];
  sql('fixture_old', 'INSERT INTO public.app_users(id,username,password_hash,display_name)'
    + ' VALUES(' + ids.map(lit).join(',') + ');'
    + 'INSERT INTO public.activation_codes(code,max_uses,used_count,last_used_by,expires_at,status) VALUES '
    + '(' + lit(oldInvite) + ',3,1,' + lit(uid) + ",now()+interval '10 days','active'),"
    + '(' + lit(rollbackInvite) + ",1,0,NULL,NULL,'active'),"
    + '(' + lit(raceInvite) + ",1,0,NULL,NULL,'active'),"
    + '(' + lit(expiredInvite) + ",1,0,NULL,now()-interval '1 day','active'),"
    + '(' + lit(disabledInvite) + ",1,0,NULL,NULL,'disabled');"
    + 'INSERT INTO public.app_sessions(token_hash,user_id,expires_at,last_seen_at) VALUES '
    + '(' + [token, uid].map(lit).join(',') + ",now()+interval '15 days',now()-interval '20 minutes'),"
    + '(' + [expiredToken, uid].map(lit).join(',') + ",now()-interval '1 day',now());");
  const allRows = "SELECT jsonb_build_array("
    + "(SELECT jsonb_agg(u ORDER BY u.id) FROM public.app_users u),"
    + "(SELECT jsonb_agg(a ORDER BY a.code) FROM public.activation_codes a),"
    + "(SELECT jsonb_agg(s ORDER BY s.token_hash) FROM public.app_sessions s));";
  const targetDb = 'fixture_restored';
  const backup = join(dir, 'account.dump');
  const oldRows = sql('fixture_old', allRows);
  execute('pg_dump', ['-wFc', '--no-owner', '-f', backup, '-d', 'fixture_old']);
  execute('pg_restore', ['-w', '--single-transaction', '--exit-on-error', '--no-owner', '-d', targetDb, backup]);
  assert(sql(targetDb, allRows) === oldRows, 'Rows changed during dump/restore');
  assert(access(targetDb, reg) === (oldHasClosedAcl ? '0001' : '1111'));
  sql(targetDb, ddl, {single: true});
  sql(targetDb, ddl, {single: true});
  assert(sql(targetDb, allRows) === oldRows, 'Reapplication modified existing rows');
  assert(access(targetDb, reg) === (fixed ? '0001' : '1111') && access(targetDb, current) === '0001');
  const restored = JSON.parse(sql(targetDb, "SET ROLE service_role; SELECT jsonb_build_array(id,password_hash)"
    + " FROM public.app_users WHERE username='fixture_owner';"));
  assert(restored[0] === uid && restored[1] === ph);
  assert(auth.verifyPassword(pwd, restored[1]) && !auth.verifyPassword(random(), restored[1]));
  mark('dump_restore_id_password_invites_sessions_unchanged_and_actual_helper');

  stage = 'authorized_current_session';
  assert(sql(targetDb, 'SET ROLE service_role; SELECT id FROM public.app_get_current_account(' + lit(token) + ');') === uid);
  assert(sql(targetDb, 'SET ROLE service_role; SELECT id FROM public.app_get_current_account(' + lit(expiredToken) + ');') === '');
  mark('authorized_session_rpc_active_and_expired');

  stage = 'authorized_registration_rollbacks';
  const grantReg = (id, name, invite) => 'SELECT (public.app_register_account('
    + [id, name, ph, '合成账号', invite].map(lit).join(',') + ')).id;';
  runCase(targetDb, grantReg('acct_fixture_dup', 'fixture_owner', rollbackInvite), 'username_taken');
  runCase(targetDb, grantReg(uid, 'fixture_different', rollbackInvite), 'app_users_pkey');
  runCase(targetDb, grantReg('acct_fixture_new', 'fixture_new', expiredInvite), 'activation_code_expired');
  runCase(targetDb, grantReg('acct_fixture_new', 'fixture_new', disabledInvite), 'activation_code_disabled');
  assert(sql(targetDb, "SELECT sum(used_count) FROM public.activation_codes WHERE code IN ("
    + [rollbackInvite,expiredInvite,disabledInvite].map(lit).join(',') + ");") === '0');
  assert(runCase(targetDb, grantReg('acct_fixture_new', 'fixture_new', rollbackInvite)) === 'acct_fixture_new');
  assert(sql(targetDb, 'SELECT used_count FROM public.activation_codes WHERE code=' + lit(rollbackInvite) + ';') === '1');
  mark('authorized_duplicate_constraint_expired_disabled_do_not_consume_invite');

  stage = 'authorized_invite_concurrency';
  await barrier(targetDb, ph, raceInvite);
  mark('eight_lock_waiters_one_account_one_invite_use');
  console.log(JSON.stringify({postgres: pgVersion, accountDdl: fixed ? 'acl-hardened-candidate' : 'pr2-original',
    passed: checks, aclBefore: oldHasClosedAcl ? 'closed' : 'open_default',
    aclGate: fixed ? 'pass' : 'blocked', syntheticOnly: true}, null, 2));
  // Baseline is useful evidence, but the permission gate is intentionally red.
  process.exitCode = fixed ? 0 : 3;
} catch {
  console.error('Float PostgreSQL rehearsal refused or failed at: ' + stage);
  process.exitCode = 1;
} finally {
  if (started) {
    try { execute('pg_ctl', ['-D', join(dir, 'data'), '-m', 'immediate', '-wt', '20', 'stop']); stopped = true; }
    catch {
      // A failed start may have left no server in the first place; status 3 means stopped.
      const probe = spawnSync(join(process.env.PG_BIN, 'pg_ctl'), ['-D', join(dir, 'data'), 'status'],
        {cwd: dir, env, timeout: 5000, stdio: 'ignore'});
      stopped = probe.status === 3;
      if (!stopped) {
        console.error('Temporary PostgreSQL shutdown failed; inspect its private cluster: ' + dir);
        process.exitCode = 1;
      }
    }
  }
  if (dir && stopped) rmSync(dir, {recursive: true, force: true});
}

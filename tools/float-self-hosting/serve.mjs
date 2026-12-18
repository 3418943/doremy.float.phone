#!/usr/bin/env node
// Deliberately isolated: no public/personal backend and no external listener.
// FILE is a throwaway synthetic fixture, outside the release directory.
import {createHash} from 'node:crypto';
import {lstatSync, readFileSync, readdirSync, realpathSync} from 'node:fs';
import {dirname, isAbsolute, join, sep} from 'node:path';
import {fileURLToPath} from 'node:url';

const release = dirname(fileURLToPath(import.meta.url));
const requireSafe = flag => { if (!flag) throw Error(); };
try {
  requireSafe(process.platform === 'linux' && process.getuid() !== 0 && process.argv.length === 4);
  process.umask(0o077);
  const [file, port] = process.argv.slice(2);
  requireSafe(/^[1-9][0-9]{3,4}$/.test(port) && +port >= 1024 && +port < 65536);
  requireSafe(isAbsolute(file) && !realpathSync(file).startsWith(release + sep));
  const stat = lstatSync(file);
  requireSafe(stat.isFile() && stat.uid === process.getuid() && !(stat.mode & 0o077) && stat.size < 8192);
  const cfg = JSON.parse(readFileSync(file, 'utf8'));
  requireSafe(cfg && typeof cfg === 'object' && !Array.isArray(cfg));
  const keys = ['ACCOUNT_GATE_SECRET', 'SUPABASE_ANON_KEY', 'SUPABASE_SERVICE_ROLE_KEY'];
  requireSafe(Object.keys(cfg).sort().join() === [...keys, 'SUPABASE_URL'].sort().join());
  requireSafe(keys.every(name => typeof cfg[name] === 'string'
    && /^synthetic_[A-Za-z0-9_-]{32,128}$/.test(cfg[name])));
  requireSafe(new Set(keys.map(name => cfg[name])).size === keys.length);
  const db = new URL(cfg.SUPABASE_URL);
  requireSafe(db.origin === cfg.SUPABASE_URL && db.protocol === 'http:' && db.hostname === '127.0.0.1'
    && +db.port >= 1024 && db.port !== port);
  process.chdir(release);
  const meta = JSON.parse(readFileSync('float-release.json', 'utf8'));
  requireSafe(meta.accountMode === true && meta.scope === 'isolated-rehearsal'
    && meta.arch === process.arch && meta.node === process.version && meta.platform === process.platform
    && meta.buildId === readFileSync('.next/BUILD_ID', 'utf8').trim()
    && !readdirSync('.').some(name => name.startsWith('.env')));
  const entry = join(release, 'scripts/local-next-server.mjs');
  requireSafe(lstatSync(entry).isFile()
    && createHash('sha256').update(readFileSync(entry)).digest('hex') === meta.entryHash);
  process.execve(process.execPath, [process.execPath, entry, '--prod', '--host', '127.0.0.1', '--port', port], {
    NODE_ENV: 'production', NEXT_TELEMETRY_DISABLED: '1',
    HOST: '127.0.0.1', PORT: port, NEXT_PUBLIC_SELF_HOSTED_MODE: 'false', ...cfg,
  });
} catch {
  console.error('Float rehearsal rejected: check release, non-root user, synthetic file and loopback ports.');
  process.exitCode = 2;
}

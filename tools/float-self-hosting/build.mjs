#!/usr/bin/env node
// Run from a reviewed Git checkout with Node 24.24.0. Only tracked app inputs
// from the pinned tree are exported; no worktree .env, local cache or credentials.
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync,
        rmSync, writeFileSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const inputPaths = [
  'LICENSE', 'NOTICE', 'package.json', 'package-lock.json', 'next.config.mjs',
  'next-env.d.ts', 'tsconfig.json', 'postcss.config.mjs', 'middleware.ts',
  'app', 'assets', 'components', 'custom-apps', 'data', 'lib', 'public',
  'scripts', 'styles', 'supabase/functions', 'tools/weixin-local-assistant',
  'docs/personal-push-supabase.sql',
];
const inputDigest = 'eb558dfe85a9ce32fa384dd07129d71a2534b061b40354820e605b04e113dd60';
const hash = value => createHash('sha256').update(value).digest('hex');
const fail = what => { throw new Error(what); };

if (![3, 4].includes(process.argv.length) || !process.argv[2]) fail('Usage: node build.mjs NEW_DIRECTORY [PINNED_NPM_CACHE]');
const cache = process.argv[3] ? resolve(process.argv[3]) : null;
if (process.platform !== 'linux' || !['x64', 'arm64'].includes(process.arch)
    || !process.report.getReport().header.glibcVersionRuntime || process.getuid() === 0)
  fail('Use a non-root Linux glibc x64 or arm64 build worker.');
if (process.version !== 'v24.24.0') fail('Use pinned Node 24.24.0 with npm 11.21.3.');
process.umask(0o077);
const destination = resolve(process.argv[2]);
if (existsSync(destination)) fail('Use a new destination; existing releases are never replaced.');
const scratch = mkdtempSync(join(dirname(destination), '.float-build-'));
const source = join(scratch, 'src');
const output = join(scratch, 'out');
const env = {
  HOME: scratch, PATH: dirname(process.execPath) + ':/usr/local/bin:/usr/bin:/bin',
  LANG: 'C.UTF-8', GIT_CONFIG_NOSYSTEM: '1', NEXT_TELEMETRY_DISABLED: '1',
  NEXT_PUBLIC_SELF_HOSTED_MODE: 'false', NODE_USE_SYSTEM_CA: '1',
};
const run = (bin, args, cwd, extra = {}, log = false) =>
  execFileSync(bin, args, {cwd, env: {...env, ...extra}, stdio: log ? 'inherit' : 'pipe'});
try {
  const revision = run('git', ['rev-parse', '--verify', 'HEAD^{commit}'], process.cwd()).toString().trim();
  const tree = run('git', ['ls-tree', '-rz', revision, '--', ...inputPaths], process.cwd());
  if (hash(tree) !== inputDigest) fail('Unreviewed app inputs or wrong directory; refusing build.');
  if (run('npm', ['--version'], scratch).toString().trim() !== '11.21.3') fail('Unexpected npm version.');
  mkdirSync(source);
  mkdirSync(output);
  const archive = join(scratch, 'app.tar');
  run('git', ['archive', '--format=tar', '--output=' + archive, revision, '--', ...inputPaths], process.cwd());
  run('tar', ['-xf', archive], source);
  const lock = readFileSync(join(source, 'package-lock.json'));
  if (hash(lock) !== 'dc0c5fcddd59a7e60cf9276ada5e4a9b2505180007121d8405101dd7ea1ff1ef')
    fail('Unexpected package-lock.json.');
  for (const [name, pkg] of Object.entries(JSON.parse(lock).packages)) {
    if (!name || (pkg.inBundle === true && !pkg.resolved && !pkg.integrity)) continue;
    if (!pkg.resolved?.startsWith('https://registry.npmjs.org/') || !pkg.integrity?.startsWith('sha512-'))
      fail('Unpinned package source.');
  }
  run('npm', ['ci', '--ignore-scripts', '--no-audit', '--no-fund', '--fetch-retries=1',
    ...(cache ? ['--offline', '--cache', cache] : [])], source, {}, true);
  run('npm', ['run', 'build'], source, {NODE_OPTIONS: '--max-old-space-size=6144'}, true);
  run('npm', ['prune', '--omit=dev', '--offline', '--ignore-scripts', '--no-audit', '--no-fund',
    ...(cache ? ['--cache', cache] : [])], source, {}, true);
  for (const name of ['.next/cache', '.next/trace', '.next/diagnostics', '.next/types'])
    rmSync(join(source, name), {recursive: true, force: true});
  for (const name of ['LICENSE', 'NOTICE', 'package.json', 'next.config.mjs', '.next', 'data', 'public', 'node_modules'])
    renameSync(join(source, name), join(output, name));
  mkdirSync(join(output, 'scripts'));
  renameSync(join(source, 'scripts/local-next-server.mjs'), join(output, 'scripts/local-next-server.mjs'));
  for (const name of ['serve.mjs', 'health.mjs']) copyFileSync(join(here, name), join(output, name));
  const metadata = {
    revision, inputDigest, platform: process.platform, arch: process.arch,
    node: process.version, accountMode: true, scope: 'isolated-rehearsal',
    buildId: readFileSync(join(output, '.next/BUILD_ID'), 'utf8').trim(),
    entryHash: hash(readFileSync(join(output, 'scripts/local-next-server.mjs'))),
  };
  writeFileSync(join(output, 'float-release.json'), JSON.stringify(metadata, null, 2) + '\n');
  if (existsSync(destination)) fail('Destination changed during build.');
  renameSync(output, destination);
  console.log('Float web release assembled (not deployed):', metadata.revision, process.arch);
} finally {
  rmSync(scratch, {recursive: true, force: true});
}

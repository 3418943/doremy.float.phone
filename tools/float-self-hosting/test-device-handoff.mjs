#!/usr/bin/env node
// Offline handoff regression: actual settings save handler + ZIP wrapper + download code.
// Synthetic in-memory bytes and bridge/sharing replies only. Never opens an existing profile.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire, stripTypeScriptTypes} from 'node:module';

const {chromium} = createRequire(import.meta.url)('playwright');
const read = p => readFileSync(new URL('../../' + p, import.meta.url), 'utf8');
const section = (src, from, to) => {
  const i = src.indexOf(from), j = src.indexOf(to, i + from.length);
  assert(i >= 0 && j > i, 'refresh handler fixture against reviewed sources');
  return src.slice(i, j);
};
const client = read('lib/download-utils.ts');
const zip = section(read('lib/data-management/backup.ts'),
  'export async function downloadBackupBlob(', '\n}');
const handler = section(read('components/settings/data-management.tsx'),
  'const savePendingExport = async () => {', '\n  };');
const source = stripTypeScriptTypes(client + '\n' + zip + '\n}\n' + handler +
  '\n  };\nwindow.handleSave = savePendingExport; window.otherDownload = downloadFile;',
  {mode: 'transform'}).replace(/^export /gm, '');
const executablePath = process.env.FLOAT_TEST_CHROMIUM;
assert(executablePath?.startsWith('/'), 'Set FLOAT_TEST_CHROMIUM to a trusted Chromium executable.');
const browser = await chromium.launch({executablePath, args: ['--disable-background-networking']});
const cases = [
  'missing-bridge', 'no-method', 'begin-failed', 'append-failed', 'append-invalid', 'finish-failed',
  'finish-throws', 'legacy-failed', 'legacy-oversize', 'share-cancel', 'share-failed',
  'share-unsupported', 'browser-rejected', 'chunk-ok', 'legacy-ok', 'share-ok', 'browser-ok',
];
try {
  const page = await browser.newPage({serviceWorkers: 'block', acceptDownloads: false});
  const blocked = [], errors = [];
  await page.route('**/*', route => { blocked.push('unexpected request'); return route.abort(); });
  page.on('pageerror', e => errors.push(e.name));
  await page.addScriptTag({content: source});
  for (const mode of cases) {
    const result = await page.evaluate(async mode => {
      const set = (name, value) => Object.defineProperty(navigator, name, {configurable:true, value});
      set('userAgent', mode.startsWith('share-') ? 'iPhone' :
        mode.startsWith('browser-') ? 'Android' : 'Android FloatShell/1.0.29');
      const clicks = [], notices = [], events = [], writes = [];
      let failed = true;
      const blob = new Blob([new Uint8Array(mode === 'legacy-oversize' ? 8388609 :
        mode === 'chunk-ok' ? 2097153 : 7)], {type:'application/zip'});
      const original = {blob, manifest:{createdAt:'2000-01-01T00:00:00Z'}};
      const event = e => events.push(e.detail.kind);
      window.addEventListener('app-global-notice', event);
      Object.assign(window, {pendingExport:original, exportSaving:false, exportProblem:'',
        setPendingExport: p => { window.pendingExport = p; },
        setExportSaving: v => { window.exportSaving = v; },
        setExportProblem: p => { window.exportProblem = p; },
        onNotice: m => notices.push(m),
      });
      HTMLAnchorElement.prototype.click = () => {
        clicks.push('browser');
        if (mode === 'browser-rejected' && failed) throw Error('fixture browser rejection');
      };
      set('canShare', () => mode !== 'share-unsupported' || !failed);
      set('share', async () => {
        if (mode === 'share-cancel' && failed) throw new DOMException('dismissed', 'AbortError');
        if (mode === 'share-failed' && failed) throw Error('fixture share rejection');
      });
      const bridge = {
        saveBase64File: () => { writes.push('whole'); return !failed || mode !== 'legacy-failed'; },
        beginChunkedFile: () => mode === 'begin-failed' && failed ? '' : 'fixture',
        appendChunkedFile: (_, b64) => {
          writes.push(atob(b64).length);
          if (mode === 'append-invalid' && failed) return 'false';
          return !failed || mode !== 'append-failed';
        },
        finishChunkedFile: () => {
          if (mode === 'finish-throws' && failed) throw Error('fixture finish exception');
          return !failed || mode !== 'finish-failed';
        },
        abortChunkedFile: () => writes.push('abort'),
      };
      window.AndroidShell = mode === 'missing-bridge' ? null : mode === 'no-method' ? {} :
        mode.startsWith('legacy-') ? {saveBase64File:bridge.saveBase64File} : bridge;
      await window.handleSave();
      const first = {same:window.pendingExport === original, clear:window.pendingExport === null,
        saving:window.exportSaving, issue:window.exportProblem, notices:[...notices],
        clicks:[...clicks], writes:[...writes], events:[...events]};
      if (window.pendingExport === original) {
        failed = false;
        window.AndroidShell = bridge;
        await window.handleSave();
      }
      window.removeEventListener('app-global-notice', event);
      return {first, retried:window.pendingExport === null && !window.exportSaving &&
        !window.exportProblem && notices.length === 1 && notices[0].includes('核对')};
    }, mode);
    const {first} = result;
    assert(!first.saving, mode);
    if (mode.endsWith('-ok')) {
      assert(first.clear && !first.issue && first.notices.length === 1, mode);
    } else {
      assert(first.same && first.issue && first.notices.length === 0, mode);
      assert(!first.events.includes('success'), mode);
    }
    if (mode === 'share-cancel') assert(first.issue.includes('取消') && !first.events.includes('error'));
    if (mode === 'chunk-ok') assert.deepEqual(first.writes, [2097152, 1]);
    if (mode === 'legacy-ok') assert.deepEqual(first.writes, ['whole']);
    if (mode === 'legacy-oversize') assert.deepEqual(first.writes, []);
    if (/^(append|finish)-/.test(mode)) assert.deepEqual(first.writes, [7, 'abort']);
    if (!mode.startsWith('browser-')) assert.deepEqual(first.clicks, [], mode);
    if (mode === 'browser-ok') assert.deepEqual(first.clicks, ['browser']);
    assert(result.retried, mode + ': successful handoff did not clear the pending state');
    if (mode === 'chunk-ok' || mode === 'legacy-ok') assert(!first.events.includes('success'), mode);
  }
  // Existing callers intentionally keep the old resolve-on-notified-native-error contract.
  await page.evaluate(async () => {
    Object.defineProperty(navigator, 'userAgent', {value:'Android FloatShell/1.0.29'});
    window.AndroidShell = {saveBase64File: () => false};
    await window.otherDownload(new Blob(['fixture']), 'fixture.json');
  });
  assert.deepEqual(blocked, []);
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({chromium:browser.version(), fixture:'synthetic handoffs', cases,
    unrelatedDownload:'unchanged', realWebView:false, durableSaveVerified:false}));
} finally {
  await browser.close();
}

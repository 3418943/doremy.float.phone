#!/usr/bin/env python3
"""Offline Chromium drill; uses synthetic origins, data and profiles only."""
import argparse
import contextlib
import functools
import hashlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from zipfile import ZipFile

SOURCES = {
    "lib/data-management/backup.ts": "d304c0ced5e72ee60a7630e0b5c11ed16c2e5221",
    "lib/data-management/idb.ts": "3a62435291870efc9444fe5e07125e20b68ffec3",
    "lib/data-management/modules.ts": "58de05bd26114b03753213a6281e9e1367a4b6ec",
    "lib/data-management/serializers.ts": "b8e65e8091e5b5a9b181beca995c13a963bfd6c2",
    "lib/download-utils.ts": "f0aa1a32b97ee77eca963cb6f9949a3a23fe658f",
    "lib/idb-open.ts": "5e6c24a14383b981b6b698edf65d0f1611d41a16",
    "lib/kv-db.ts": "6952805fa0a18e587ac075502a1238ff7e4bbc29",
    "lib/memory-storage.ts": "32a9a4fbd3ae24d0c3660e207b7586b355ea31e2",
    "lib/memory-types.ts": "451991c265ac2c619cbe2877501476ef17be8d21",
    "lib/sha256-stream.ts": "fed50d58671a6c3ce86902c8ffa0b74c3ca72b20",
}
VENDOR = {
    "jszip/dist/jszip.min.js": "acc7e41455a80765b5fd9c7ee1b8078a6d160bbbca455aeae854de65c947d59e",
    "dexie/dist/dexie.min.js": "7aaeeaf7b245c6a1d8edb5195548cb1ca4c26b771b26921be42556d2328d851d",
}
TRANSPILE = r'''
const {stripTypeScriptTypes} = require("node:module");
const fs = require("node:fs");
if(process.version!=="v24.24.0") throw Error("Use the pinned 24.24.0 Node runtime");
const files = JSON.parse(fs.readFileSync(0,"utf8"));
const out = {};
for (const [file, source] of Object.entries(files)) {
  out[file] = stripTypeScriptTypes(source,{mode:"transform"})
    .replace(/import\s+(JSZip|Dexie)\s+from\s+["'](?:jszip|dexie)["'];/g,
             (_, global) => "const " + global + " = globalThis." + global + ";")
    .replace(/(\bfrom\s+["'])(\.{1,2}\/[^"']+)(["'])/g,
             (_, prefix, local, suffix) => prefix + local + ".mjs" + suffix);
}
process.stdout.write(JSON.stringify(out));
'''
HTML = """<!doctype html><meta charset=utf-8><title>Float local recovery drill</title>
<script src="/jszip.min.js"></script><script src="/dexie.min.js"></script>
<script type="module" src="/device-recovery-fixture.mjs"></script>
"""
CSP = ("default-src 'none'; script-src 'self'; connect-src 'none'; "
       "worker-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
EMPTY = dict(chat=None, memory=[], memoryIndex=None, cards=None, story=None,
             marker=None, newOnly=None, settings=None, theme=None)


def check(ok, stage):
    if not ok:
        raise RuntimeError(stage)


def build_fixture(app, deps, web):
    sources = {}
    for file, digest in SOURCES.items():
        data = (app / file).read_bytes()
        prefix = f"blob {len(data)}".encode() + b"\0"
        check(hashlib.sha1(prefix + data).hexdigest() == digest, "unexpected app source: " + file)
        sources[file] = data.decode("utf-8")
    result = subprocess.run(["node", "-e", TRANSPILE], input=json.dumps(sources),
                            capture_output=True, text=True, timeout=30, check=True,
                            env={"PATH": os.environ["PATH"]})
    for file, text in json.loads(result.stdout).items():
        dest = (web / file).with_suffix(".mjs")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    for file, digest in VENDOR.items():
        data = (deps / file).read_bytes()
        check(hashlib.sha256(data).hexdigest() == digest, "unexpected dependency: " + file)
        (web / Path(file).name).write_bytes(data)
    fixture = Path(__file__).with_name("device-recovery-fixture.mjs").read_bytes()
    (web / "device-recovery-fixture.mjs").write_bytes(fixture)
    (web / "index.html").write_text(HTML, encoding="utf-8")


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


@contextlib.contextmanager
def serve(web):
    handler = functools.partial(Handler, directory=web)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def chromium_test(args, workspace, web):
    from playwright.sync_api import sync_playwright

    denied = []
    ui_errors = []
    observed = []
    profile = workspace / "synthetic-profile"
    with serve(web) as old, serve(web) as new, sync_playwright() as pw:
        origins = (old, new)

        def guard(route):
            if route.request.method == "GET" and route.request.url.startswith(tuple(o + "/" for o in origins)):
                observed.append(route.request.url.split("/", 3)[2])
                route.continue_()
            else:
                denied.append(True)
                route.abort("blockedbyclient")

        @contextlib.contextmanager
        def launch():
            with pw.chromium.launch_persistent_context(
                str(profile), executable_path=str(args.chromium), headless=True,
                viewport={"width": 390, "height": 844}, service_workers="block",
                env={"PATH": os.environ["PATH"], "HOME": str(workspace), "LANG": "C.UTF-8"},
                args=["--disable-background-networking", "--disable-sync", "--no-first-run",
                      "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                      "--proxy-server=http://127.0.0.1:1"],
            ) as context:
                context.route("**/*", guard)
                yield context

        def visit(context, origin):
            page = context.new_page()
            page.on("pageerror", lambda _: ui_errors.append(True))
            page.goto(origin + "/", wait_until="load")
            page.wait_for_function("Boolean(window.floatDrill)", timeout=12000)
            return page

        report = []
        with launch() as context:
            oldpage = visit(context, old)
            newpage = visit(context, new)
            oldpage.evaluate("floatDrill.seed()")
            source = oldpage.evaluate("floatDrill.inspect()")
            media = bytes(i % 251 for i in range(3072))
            check(source["chat"]["picture"] == {
                "sha256": hashlib.sha256(media).hexdigest(), "size": len(media),
                "type": "image/png"}, "unexpected original bytes")
            check(source["marker"] == "fixture-old-migration" and source["newOnly"] is None
                  and source["memoryIndex"] == "fixture-memory"
                  and source["story"]["assets"] == [True, True]
                  and len(source["memory"]) == 1 and len(source["cards"]) == 1,
                  "source fixtures not installed")
            check(newpage.evaluate("floatDrill.inspect()") == EMPTY, "origins not isolated")
            report.append("two_origins_independent_before_import")
            zipped = oldpage.evaluate("floatDrill.makeZip()")
            check(zipped["warnings"] == 0 and zipped["manifest"]["totalRecords"] == 7
                  and zipped["manifest"]["origin"] == old, "unexpected backup inventory")
            zip_file = workspace / "generated.zip"
            zip_file.write_bytes(bytes(zipped["bytes"]))
            deep = subprocess.run([sys.executable, "-I", "-B", str(args.checker),
                                   "--deep", str(zip_file)], capture_output=True, timeout=30)
            check(deep.returncode == 0, "deep ZIP check rejected the browser-generated archive")
            report.append("real_browser_export_passes_zip_deep_check")
            damaged = workspace / "generated-with-damaged-media.zip"
            mutations = 0
            with ZipFile(zip_file) as original, ZipFile(damaged, "w") as copy:
                for entry in original.infolist():
                    payload = original.read(entry)
                    if entry.filename.startswith("media/") and not entry.is_dir() and payload:
                        payload = bytes([payload[0] ^ 1]) + payload[1:]
                        mutations += 1
                    copy.writestr(entry, payload)
            check(mutations == 1, "unexpected number of deduplicated media objects")
            refused = subprocess.run([sys.executable, "-I", "-B", str(args.checker),
                                      "--deep", str(damaged)], capture_output=True, timeout=30)
            check(refused.returncode == 2 and newpage.evaluate("floatDrill.inspect()") == EMPTY,
                  "damaged archive was not rejected before touching destination")
            report.append("same_length_corrupted_media_rejected_before_import")
            imported = newpage.evaluate("(data) => floatDrill.importZip(data)", zipped["bytes"])
            check(imported == {"result": {"added": 7, "skipped": 0, "overwritten": 0, "errors": []},
                               "recordedSource": old}, "import failed or unexpectedly overwrote")
            check(newpage.evaluate("floatDrill.inspect()") == source, "destination differs after import")
            report.append("seven_records_and_media_restored_to_clean_origin")
            newpage.evaluate("floatDrill.targetOnly()")
            newpage.evaluate("floatDrill.editChat()")
            check(oldpage.evaluate("floatDrill.inspect()") == source, "destination changed old origin")
            report.append("target_only_write_leaves_source_unchanged")

        with launch() as context:
            oldpage = visit(context, old)
            newpage = visit(context, new)
            expected = dict(source, newOnly="new-only",
                            chat=dict(source["chat"], content="updated-by-new-origin"))
            check(newpage.evaluate("floatDrill.inspect()") == expected,
                  "fresh Chromium did not rehydrate target")
            check(oldpage.evaluate("floatDrill.inspect()") == source, "fresh Chromium changed origin")
            report.append("new_chromium_process_rehydrates_target_and_old_independently")
            replay = newpage.evaluate("(data) => floatDrill.importZip(data)", zipped["bytes"])
            check(replay == {"result": {"added": 0, "skipped": 7, "overwritten": 0, "errors": []},
                             "recordedSource": old}, "non-overwriting replay was not a no-op")
            check(newpage.evaluate("floatDrill.inspect()") == expected, "replay changed saved records")
            report.append("non_overwriting_replay_preserves_changed_and_target_only_records")
        check(not denied and not ui_errors and set(observed) == {o.split("//", 1)[1] for o in origins},
              "unexpected browser request or script error")
        report.append("only_two_loopback_origins_no_script_errors")
        return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app", required=True, type=Path, help="reviewed Float source directory")
    p.add_argument("--node-modules", required=True, type=Path, help="locked Float node_modules")
    p.add_argument("--chromium", required=True, type=Path, help="installed Chromium executable")
    p.add_argument("--checker", type=Path, default=Path(__file__).resolve().parents[2] /
                   "docs/float-self-hosting/backup_manifest_check.py")
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="float-recovery-") as folder:
        private = Path(folder)
        web = private / "web"
        web.mkdir()
        build_fixture(args.app, args.node_modules, web)
        passed = chromium_test(args, private, web)
    print(json.dumps({"fixture": "synthetic", "passed": passed}, indent=2))


if __name__ == "__main__":
    main()

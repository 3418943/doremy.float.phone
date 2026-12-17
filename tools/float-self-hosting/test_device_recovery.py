#!/usr/bin/env python3
"""Offline Chromium drill; uses synthetic origins, data and profiles only."""
import argparse
import contextlib
import functools
import hashlib
import http.server
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from zipfile import ZipFile

SOURCES = {
    "lib/chat-db.ts": "a5c292abcbe1a5bada36e375972e0189e584a7c1",
    "lib/data-management/backup.ts": "2c3c19d90ca8ef63fcc170e5dbb4640e3a9a2d81",
    "lib/data-management/idb.ts": "2f614cab1f8ca5d8b45346ac768ab5d6e375b1df",
    "lib/data-management/modules.ts": "58de05bd26114b03753213a6281e9e1367a4b6ec",
    "lib/data-management/serializers.ts": "b8e65e8091e5b5a9b181beca995c13a963bfd6c2",
    "lib/download-utils.ts": "9b590ef0a7d7bcd393d2666b3e837f71824f53a0",
    "lib/idb-open.ts": "5e6c24a14383b981b6b698edf65d0f1611d41a16",
    "lib/kv-db.ts": "75f032fbdcdbd19c0a4b6737d4aed5242001d624",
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


def with_legacy_indexes(data, *, no_rows=False):
    """Use legacy index metadata with all original records, or no DB records."""
    target = BytesIO()
    changed = set()
    with ZipFile(BytesIO(bytes(data))) as source, ZipFile(target, "w") as out:
        for info in source.infolist():
            raw = source.read(info)
            if info.filename.startswith("modules/") and info.filename.endswith(".json"):
                payload = json.loads(raw)
                for db in payload["sources"]:
                    if db.get("dbName") not in ("AiPhoneChatDB", "ai_phone_memory_db_v1"):
                        continue
                    for store in db["stores"]:
                        if no_rows:
                            store["records"] = []
                        if store["name"] not in ("messages", "memories"):
                            continue
                        # Include both valid-but-unrelated and malformed specifications.
                        store["indexes"] = [{"name": "legacy_extra", "keyPath": "id",
                                             "unique": False, "multiEntry": False},
                                            {"name": "legacy_invalid", "keyPath": "a..b"}]
                        changed.add(store["name"])
                raw = json.dumps(payload).encode("utf-8")
            out.writestr(info, raw)
    check(changed == {"messages", "memories"}, "incomplete legacy index fixture")
    return list(target.getvalue())


def storage_schema(page):
    return page.evaluate("""async () => {
      const result = {};
      for (const name of ["AiPhoneChatDB", "ai_phone_memory_db_v1"]) {
        const db = await new Promise((resolve, reject) => {
          const req = indexedDB.open(name);
          req.onsuccess = () => resolve(req.result);
          req.onerror = () => reject(req.error);
          req.onupgradeneeded = () => req.transaction.abort();
        });
        try {
          const stores = {};
          for (const key of db.objectStoreNames) {
            const store = db.transaction(key).objectStore(key);
            const indexes = Array.from(store.indexNames, label => {
              const idx = store.index(label);
              return [idx.name, idx.keyPath, idx.unique, idx.multiEntry];
            });
            stores[key] = [store.keyPath, store.autoIncrement, indexes];
          }
          result[name] = {version: db.version, stores};
        } finally { db.close(); }
      }
      return result;
    }""")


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
            report.append("merge_replay_preserves_changed_chat_and_target_only_records")
            source_zip = oldpage.evaluate("floatDrill.repairSource()")
            with ZipFile(BytesIO(bytes(source_zip))) as archive:
                check("modules/settings/900.json" in archive.namelist(), "missing synthetic cloud fixture")
            newpage.evaluate("floatDrill.repairTarget()")
            before = newpage.evaluate("floatDrill.repairState()")
            check(before["cards"][0]["name"] == "target-edit" and before["cloud"] is None,
                  "unexpected initial repair state")
            refused = newpage.evaluate("""async data => {
              try { await floatDrill.repair(data, {missingOnly:true, overwrite:true}); return false; }
              catch { return true; }
            }""", source_zip)
            check(refused and newpage.evaluate("floatDrill.repairState()") == before,
                  "contradictory options must not write")
            cards = newpage.evaluate('(bytes) => floatDrill.repair(bytes, {missingOnly:true}, ["characters"])',
                                     source_zip)
            card_state = dict(before, cards=before["cards"] + [{"id":"source-new", "name":"source-extra"}])
            check(not cards["errors"] and cards["added"] == 1 and cards["overwritten"] == 0
                  and newpage.evaluate("floatDrill.repairState()") == card_state,
                  "character repair changed another module, existing card or target-only card")
            report.append("repair_scoped_additions_and_contradictory_mode_rejection")
            repaired = newpage.evaluate("(bytes) => floatDrill.repair(bytes)", source_zip)
            full = dict(card_state, newChat=source["chat"]["content"],
                        memories=[["fixture-memory","target-edit"], ["source-memory","source-extra"]])
            check(not repaired["errors"] and repaired["added"] == 2 and repaired["overwritten"] == 0
                  and newpage.evaluate("floatDrill.repairState()") == full,
                  "repair replaced target, imported settings/credentials/jobs, or missed new records")
            report.append("repair_preserves_local_edits_skips_settings_cloud_and_jobs")

        with launch() as context:
            newpage = visit(context, new)
            check(newpage.evaluate("floatDrill.repairState()") == full, "repair lost after restart")
            again = newpage.evaluate("(bytes) => floatDrill.repair(bytes)", source_zip)
            check(not again["errors"] and again["added"] == again["overwritten"] == 0
                  and newpage.evaluate("floatDrill.repairState()") == full, "repair duplicated history")
            report.append("repair_survives_restart_and_replay")
            legacy = with_legacy_indexes(source_zip)
            schema = storage_schema(newpage)
            repaired = newpage.evaluate("(bytes) => floatDrill.repair(bytes)", legacy)
            check(not repaired["errors"] and repaired["added"] == repaired["overwritten"] == 0
                  and storage_schema(newpage) == schema
                  and newpage.evaluate("floatDrill.repairState()") == full,
                  "repair changed existing database version, indexes or records")
            report.append("repair_ignores_legacy_indexes_without_schema_or_data_change")
            # Old merge intentionally prefers same-ID backup card; only the new repair protects it.
            merge = newpage.evaluate('(bytes) => floatDrill.repair(bytes, {overwrite:false}, ["characters"])',
                                     source_zip)
            merged = dict(full, cards=source["cards"] + full["cards"][1:])
            check(merge["overwritten"] == 1 and newpage.evaluate("floatDrill.repairState()") == merged,
                  "legacy merge preference changed")
            overwrite = newpage.evaluate('(bytes) => floatDrill.repair(bytes, {overwrite:true}, ["characters"])',
                                         source_zip)
            check(overwrite["overwritten"] == 1 and newpage.evaluate("floatDrill.repairState()")
                  == dict(full, cards=[merged["cards"][0],merged["cards"][-1]]),
                  "legacy overwrite preference changed")
            report.append("legacy_merge_and_overwrite_remain_explicit")
        # A different profile starts completely empty. Inspect native schema before
        # normal app initializers run (Dexie and memory may then upgrade normally).
        profile = workspace / "cold-repair"
        with launch() as context:
            cold = visit(context, new)
            scoped = '(zip) => floatDrill.repair(zip, {missingOnly:true}, ["chat", "memory"])'
            empty_zip = with_legacy_indexes(source_zip, no_rows=True)
            db_names = 'async () => (await indexedDB.databases()).map(db => db.name).sort()'
            before = cold.evaluate(db_names)
            empty = cold.evaluate(scoped, empty_zip)
            check("AiPhoneChatDB" not in before and "ai_phone_memory_db_v1" not in before
                  and not empty["errors"] and empty["added"] == empty["overwritten"] == 0
                  and cold.evaluate(db_names) == before, "empty repair created a database")
            report.append("empty_repair_does_not_create_absent_databases")
            result = cold.evaluate(scoped, legacy)
            check(not result["errors"] and result["added"] == 4 and result["overwritten"] == 0,
                  "clean repair did not restore both chat and both memory records")
            schema = storage_schema(cold)
            check(schema["AiPhoneChatDB"]["stores"] == {
                "messages": ["id", False, [["createdAt", "createdAt", False, False],
                                           ["sessionId", "sessionId", False, False]]],
                "sessions": ["id", False, [["contactId", "contactId", False, False]]],
                "contacts": ["id", False, [["characterId", "characterId", False, False]]],
            } and schema["ai_phone_memory_db_v1"]["stores"] == {
                "memories": ["id", False, [
                    ["by_character", "characterId", False, False],
                    ["by_character_created", ["characterId", "createdAt"], False, False],
                    ["by_character_type", ["characterId", "type"], False, False],
                ]],
            }, "fresh repair used backup indexes instead of the trusted application schema")
            indexed = cold.evaluate("""async () => {
              const {chatDb} = await import("/lib/chat-db.mjs");
              try {
                return await chatDb.messages.where("sessionId").equals("fixture-session").count();
              } finally { chatDb.close(); }
            }""")
            state = cold.evaluate("floatDrill.inspect()")
            check(indexed == 2 and state["chat"] == source["chat"]
                  and len(state["memory"]) == 2 and state["memoryIndex"] == "fixture-memory",
                  "normal app readers cannot open the freshly restored data")
            report.append("cold_repair_uses_only_trusted_indexes_and_opens_in_app_readers")

            # Existing but incomplete stores must not trigger the old implicit
            # memory index repair or a chat version bump to create a missing store.
            incomplete = visit(context, old)
            incomplete.evaluate("""async () => {
              for (const [name, store] of [["AiPhoneChatDB", "sessions"],
                                           ["ai_phone_memory_db_v1", "memories"]]) {
                await new Promise((resolve, reject) => {
                  const req = indexedDB.open(name, 12);
                  req.onupgradeneeded = () => req.result.createObjectStore(store, {keyPath: "id"});
                  req.onsuccess = () => { req.result.close(); resolve(); };
                  req.onerror = () => reject(req.error);
                });
              }
            }""")
            before = storage_schema(incomplete)
            partial = incomplete.evaluate(scoped, legacy)
            check(len(partial["errors"]) == 1 and "AiPhoneChatDB.messages" in partial["errors"][0]
                  and partial["added"] == 2 and partial["overwritten"] == 0
                  and storage_schema(incomplete) == before,
                  "repair upgraded incomplete schemas or failed to report a skipped store")
            report.append("incomplete_local_schemas_not_upgraded_partial_result_reported")
        # Settings runs export/size checks before repair. On a never-used device
        # those reads can leave uninitialized version-1, zero-store placeholders.
        profile = workspace / "after-export"
        with launch() as context:
            blank = visit(context, new)
            blank.evaluate("floatDrill.makeZip()")
            before = storage_schema(blank)
            check(all(meta == {"version": 1, "stores": {}} for meta in before.values()),
                  "export did not leave the expected uninitialized databases")
            empty = blank.evaluate(scoped, empty_zip)
            check(not empty["errors"] and empty["added"] == empty["overwritten"] == 0
                  and storage_schema(blank) == before, "empty repair upgraded unused databases")
            report.append("empty_repair_does_not_upgrade_placeholders")
            first = blank.evaluate(scoped, legacy)
            seeded = storage_schema(blank)
            check(not first["errors"] and first["added"] == 4
                  and all(seeded[name] == {"version": 2, "stores": schema[name]["stores"]} for name in schema),
                  "pre-repair export prevented recovery of an unused database")
            repeat = blank.evaluate(scoped, legacy)
            check(not repeat["errors"] and repeat["added"] == repeat["overwritten"] == 0
                  and storage_schema(blank) == seeded,
                  "replay after an export changed the initialized schema")
            report.append("repair_after_first_export_initializes_only_empty_placeholders_once")

            held = visit(context, old)
            held.evaluate("floatDrill.makeZip()")
            before = storage_schema(held)
            held.evaluate("""() => new Promise((resolve, reject) => {
              const req = indexedDB.open("AiPhoneChatDB");
              req.onsuccess = () => { window.heldDb = req.result; resolve(); };
              req.onerror = () => reject(req.error);
            })""")
            try:
                blocked = held.evaluate('(zip) => floatDrill.repair(zip, {missingOnly:true}, ["chat"])',
                                        legacy)
            finally:
                held.evaluate("window.heldDb.close()")
            # The new inspection queues behind the abandoned upgrade request,
            # so a late schema mutation after releasing the blocker is observable.
            check(blocked["errors"] and blocked["added"] == 0 and storage_schema(held) == before,
                  "blocked repair mutated an empty database after returning")
            report.append("blocked_placeholder_upgrade_cannot_modify_schema_later")

        # A forward-compatible local KV row can carry metadata indexed by a newer
        # app. Appending a character may replace the value, not the rest of the row.
        profile = workspace / "future-kv"
        with launch() as context:
            future = visit(context, new)
            future.evaluate("""() => new Promise((resolve, reject) => {
              const req = indexedDB.open("AiPhoneKvDB", 12);
              req.onupgradeneeded = () => {
                const store = req.result.createObjectStore("entries", {keyPath: "key"});
                store.createIndex("source", "source");
                store.add({key: "ai_phone_characters_v1", source: "trusted-local", extension: {v: 1},
                           value: JSON.stringify([{id: "fixture-character", name: "local-edit"}])});
              };
              req.onsuccess = () => { req.result.close(); resolve(); };
              req.onerror = () => reject(req.error);
            })""")
            local = [{"id": "fixture-character", "name": "local-edit"}]
            check(future.evaluate("floatDrill.inspect()")["cards"] == local, "KV fixture not hydrated")
            cards = future.evaluate('(zip) => floatDrill.repair(zip, {missingOnly:true}, ["characters"])',
                                    source_zip)
            expected = local + [{"id": "source-new", "name": "source-extra"}]
            check(not cards["errors"] and cards["added"] == 1 and cards["overwritten"] == 0
                  and future.evaluate("floatDrill.inspect()")["cards"] == expected,
                  "future KV character repair failed")
            row = future.evaluate("""async () => {
              const read = req => new Promise((resolve, reject) => {
                req.onsuccess = () => resolve(req.result);
                req.onerror = () => reject(req.error);
              });
              const db = await read(indexedDB.open("AiPhoneKvDB"));
              try {
                const store = db.transaction("entries").objectStore("entries");
                return [db.version, await read(store.index("source").get("trusted-local")) ?? null];
              } finally { db.close(); }
            }""")
            check(row[0] == 12 and row[1] and row[1]["key"] == "ai_phone_characters_v1"
                  and row[1]["source"] == "trusted-local" and row[1]["extension"] == {"v": 1}
                  and json.loads(row[1]["value"]) == expected,
                  "character repair dropped local KV metadata or its index entry")
            report.append("character_append_preserves_local_kv_metadata_and_index_entry")
        # A browser ZIP can contain independent media-cache files. Missing-only
        # must neither install that cache nor claim messages referencing it.
        profile = workspace / "linked-media"
        with launch() as context:
            origin = visit(context, old)
            dest = visit(context, new)
            dest.evaluate("""() => {
              const known = new Set();
              const open = IDBFactory.prototype.open;
              const close = IDBDatabase.prototype.close;
              IDBFactory.prototype.open = function(...args) {
                const req = open.apply(this, args);
                if (args[0] === "AiPhoneMediaCacheDB") req.addEventListener(
                  "success", () => { if (req.result) known.add(req.result); });
                return req;
              };
              IDBDatabase.prototype.close = function(...args) {
                known.delete(this);
                return close.apply(this, args);
              };
              window.fixtureMediaOpenCount = () => known.size;
            }""")
            linked = origin.evaluate("floatDrill.makeLinkedZip()")
            with ZipFile(BytesIO(bytes(linked))) as z:
                check(any(name.startswith("media/") and name.endswith(".bin")
                          for name in z.namelist()), "linked attachment fixture not backed up")
            run_repair = '(zip) => floatDrill.repair(zip, {missingOnly:true}, ["chat"])'
            result = dest.evaluate(run_repair, linked)
            plain = {"rows": [None, None, None, None, "plain-text"], "cacheExists": False}
            check(result["added"] == 2 and result["overwritten"] == 0
                  and sum("本机缺少聊天附件" in e for e in result["errors"]) == 4
                  and dest.evaluate("floatDrill.linkedState()") == plain,
                  "repair wrote a dangling message, lost ordinary text or created the cache")
            report.append("missing_only_does_not_write_dangling_chat_attachments_or_create_media_cache")

            dest.evaluate('floatDrill.setLinkedAttachment("empty")')
            result = dest.evaluate(run_repair, linked)
            check(result["added"] == result["overwritten"] == 0
                  and sum("本机缺少聊天附件" in e for e in result["errors"]) == 4
                  and dest.evaluate("floatDrill.linkedState()") == dict(plain, cacheExists=True)
                  and dest.evaluate("fixtureMediaOpenCount()") == 0,
                  "repair accepted an empty attachment or corrupted an existing record")
            report.append("missing_only_rejects_empty_target_attachment")

            dest.evaluate("floatDrill.setLinkedAttachment()")
            repaired = dest.evaluate(run_repair, linked)
            complete = {"rows": ["linked-direct", "linked-generated", "linked-call",
                                 "linked-multi", "plain-text"], "cacheExists": True}
            check(not repaired["errors"] and repaired["added"] == 4 and repaired["overwritten"] == 0
                  and dest.evaluate("floatDrill.linkedState()") == complete
                  and dest.evaluate("fixtureMediaOpenCount()") == 0,
                  "failed message IDs could not be repaired once the local attachment was restored")
            report.append("same_zip_adds_prior_skips_once_local_attachment_exists")

            dest.evaluate('floatDrill.setLinkedAttachment("delete")')
            replay = dest.evaluate(run_repair, linked)
            check(not replay["errors"] and replay["added"] == replay["overwritten"] == 0
                  and dest.evaluate("floatDrill.linkedState()") == complete
                  and origin.evaluate("floatDrill.linkedState()") == complete,
                  "same IDs unexpectedly revalidated old media or modified records")
            report.append("existing_chat_ids_are_not_revalidated_or_overwritten_by_repair")
            next_version = dest.evaluate("""() => new Promise((resolve, reject) => {
              const req = indexedDB.open("AiPhoneMediaCacheDB", 2);
              req.onblocked = () => reject(Error("media_handle_leaked"));
              req.onsuccess = () => { const version = req.result.version; req.result.close(); resolve(version); };
              req.onerror = () => reject(req.error);
            })""")
            check(next_version == 2 and dest.evaluate("fixtureMediaOpenCount()") == 0,
                  "media handles from repair interfered with normal version upgrade")
            report.append("repair_releases_media_handles_and_permits_later_upgrade")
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

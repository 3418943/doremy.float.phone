import json
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from backup_manifest_check import MODULES, SOURCES


class CheckBackup(unittest.TestCase):
    def run_case(self, *, missing_manifest=False, omit=None, omit_member=None, **fields):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "local.zip"
            ids = sorted(MODULES - {omit})
            with ZipFile(path, "w") as archive:
                for key in ids:
                    if key != omit_member:
                        archive.writestr(f"modules/{key}/000.json", "payload-not-read")
                if not missing_manifest:
                    manifest = {
                        "version": 2, "format": "ai-phone-backup",
                        "origin": "secret-test-origin",
                        "modules": [{"id": key, "records": 3} for key in ids],
                    } | fields
                    archive.writestr("manifest.json", json.dumps(manifest))
            env = os.environ | {"PYTHONIOENCODING": "utf-8"}
            p = subprocess.run([sys.executable, str(Path(__file__).with_name("backup_manifest_check.py")), str(path)], capture_output=True, text=True, check=False, env=env)
            self.assertNotIn("secret-test-origin", p.stdout + p.stderr)
            self.assertNotIn("payload-not-read", p.stdout + p.stderr)
            self.assertNotIn(str(path), p.stdout + p.stderr)
            return p

    def test_full_metadata_only(self):
        p = self.run_case()
        self.assertEqual(p.returncode, 0)
        self.assertIn("仍需", p.stdout)

    def test_all_media_required(self):
        self.assertEqual(self.run_case(mediaExcluded=True).returncode, 1)
        self.assertEqual(self.run_case(dynamicImageDays=7).returncode, 1)
        self.assertEqual(self.run_case(dynamicImageDays=3).returncode, 1)

    def test_missing_module_selection_or_contents(self):
        self.assertEqual(self.run_case(omit="chat").returncode, 1)
        self.assertEqual(self.run_case(omit_member="chat").returncode, 1)

    def test_empty_core_is_manual_blocker_if_expected(self):
        p = self.run_case(modules=[{"id": key, "records": int(key != "chat")} for key in sorted(MODULES)])
        self.assertEqual(p.returncode, 0)
        self.assertIn("chat 为 0 条", p.stdout)

    def test_invalid_or_v1_manifest(self):
        for fields in ({"version": 1}, {"version": True}, {"mediaExcluded": "false"},
                       {"dynamicImageDays": None}, {"modules": [{}]}):
            with self.subTest(fields=fields):
                self.assertEqual(self.run_case(**fields).returncode, 2)
        self.assertEqual(self.run_case(missing_manifest=True).returncode, 2)



class CheckDeep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.files = {}
        self.entries = []
        self.media = b"fixture-media"
        self.ref = hashlib.sha256(self.media).hexdigest()
        self.path = "media/" + self.ref + ".bin"
        self.files[self.path] = self.media
        self.marker = {"__aiPhoneMediaRef": True, "ref": self.ref,
                       "mimeType": "image/png", "encoding": "blob"}
        for module, kinds in SOURCES.items():
            size = 0
            for i, kind in enumerate(kinds):
                if kind in ("kv", "localStorage"):
                    value = json.dumps({"links": [self.marker, self.marker]})
                    source = {"type": kind, "records": [{"key": "key", "value": value}]}
                else:
                    source = {"type": "indexeddb", "dbName": kind, "stores": [
                        {"name": "fixture", "records": [{"key": 1, "value": self.marker}]}]}
                raw = json.dumps({"moduleId": module, "sources": [source]}).encode()
                self.files[f"modules/{module}/{i:03}.json"] = raw
                size += len(raw) + len(self.media)
            self.entries.append({"id": module, "records": len(kinds), "bytes": size, "label": module})
        self.manifest = {
            "version": 2, "format": "ai-phone-backup", "createdAt": "2026-12-17T00:00:00.000Z",
            "origin": "secret-test-origin", "modules": self.entries,
            "totalRecords": sum(m["records"] for m in self.entries),
            "totalBytes": sum(m["bytes"] for m in self.entries),
        }

    def check(self, code=2, deep=True):
        path = Path(self.tmp.name) / "private-test.zip"
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            for name, data in self.files.items():
                archive.writestr(name, data)
            archive.writestr("manifest.json", json.dumps(self.manifest))
        p = subprocess.run([sys.executable, "-I", "-B",
                            str(Path(__file__).with_name("backup_manifest_check.py")),
                            *(["--deep"] if deep else []), str(path)],
                           capture_output=True, text=True, check=False,
                           env=os.environ | {"PYTHONIOENCODING": "utf-8"})
        for needle in (self.ref, "secret-test-origin", str(path), "private-test",
                       "private-value", "fixture-media", "Traceback"):
            self.assertNotIn(needle, p.stdout + p.stderr)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)

    def test_media_deduplicated_in_module_and_across_sources(self):
        self.check(0)

    def test_optional_local_cloud_connection(self):
        raw = json.dumps({"moduleId": "settings", "sources": [{"type": "kv", "records": [
            {"key": "fixture", "value": "private-value"}]}]}).encode()
        self.files["modules/settings/900.json"] = raw
        entry = next(m for m in self.entries if m["id"] == "settings")
        entry["records"] += 1
        entry["bytes"] += len(raw)
        self.manifest["totalRecords"] += 1
        self.manifest["totalBytes"] += len(raw)
        self.check(0)

    def test_missing_one_source_not_whole_module(self):
        del self.files["modules/chat/002.json"]
        self.check(0, deep=False)
        self.check()

    def test_same_size_wrong_media_and_missing_media(self):
        self.files[self.path] = b"x" * len(self.media)
        self.check(0, deep=False)
        self.check()
        del self.files[self.path]
        self.check()

    def test_unknown_file(self):
        self.files["modules/chat/420.json"] = b"private-value"
        self.check()

    def test_failed_database_read_and_broken_source(self):
        path = "modules/chat/000.json"
        obj = json.loads(self.files[path])
        obj["sources"][0]["error"] = "private-value"
        self.files[path] = json.dumps(obj).encode()
        self.check()
        self.files[path] = b"private-value"
        self.check()

    def test_wrong_module_and_db_of_same_length(self):
        path = "modules/chat/000.json"
        self.files[path] = self.files[path].replace(b"AiPhoneChatDB", b"AiPhoneXXXXDB")
        self.check()
        self.files[path] = self.files[path].replace(b"AiPhoneXXXXDB", b"AiPhoneChatDB").replace(b"chat", b"xxxx")
        self.check()

    def test_counts_and_bytes(self):
        for field in ("totalRecords", "totalBytes"):
            self.manifest[field] += 1
            self.check()
            self.manifest[field] -= 1
        self.entries[0]["records"] += 1
        self.manifest["totalRecords"] += 1
        self.check()

    def test_kv_embedded_ref_without_blob(self):
        key = "modules/characters/000.json"
        self.files[key] = self.files[key].replace(self.ref.encode(), b"f" * 64)
        self.check()


if __name__ == "__main__":
    unittest.main()

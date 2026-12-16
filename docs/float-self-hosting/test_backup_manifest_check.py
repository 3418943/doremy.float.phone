import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from backup_manifest_check import MODULES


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


if __name__ == "__main__":
    unittest.main()

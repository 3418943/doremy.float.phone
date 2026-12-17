import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from compare_restore import CORE

FREEZE = "fake-freeze-0001"
OBJECTS = "bucket:synthetic-media"
OWNER = "table:public.app_users"


def data():
    keys = sorted(CORE | {OBJECTS})
    plan = {"format": "float-restore-scope-v1", "freeze": FREEZE, "expected": keys}
    a = {"format": "float-restore-inventory-v1", "freeze": FREEZE, "side": "source", "entries": [
        {"key": k, "count": 1, "fingerprint": hashlib.sha256(k.encode()).hexdigest()}
        for k in keys
    ]}
    b = copy.deepcopy(a)
    b["side"] = "restored"
    return plan, a, b


class Gate(unittest.TestCase):
    def run_gate(self, *args):
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for index, value in enumerate(args):
                p = Path(directory) / f"confidential-{index}.json"
                p.write_text(value if type(value) is str else json.dumps(value), encoding="utf-8")
                paths.append(str(p))
            r = subprocess.run([sys.executable, str(Path(__file__).with_name("compare_restore.py")), *paths],
                               capture_output=True, text=True, timeout=5, check=False)
            for marker in ("confidential", FREEZE, OBJECTS, OWNER, "private-fixture-123"):
                self.assertNotIn(marker, r.stdout + r.stderr)
            return r.returncode, json.loads(r.stdout)

    def test_reordering_does_not_hide_or_create_differences(self):
        plan, a, b = data()
        b["entries"].reverse()
        self.assertEqual(self.run_gate(plan, a, b),
                         (0, {"status": "match", "compared": 4, "count_mismatches": 0,
                              "fingerprint_mismatches": 0}))

    def test_equal_counts_different_rows_or_objects_fail(self):
        plan, a, b = data()
        b["entries"][0]["fingerprint"] = "a" * 64
        rc, outcome = self.run_gate(plan, a, b)
        self.assertEqual((rc, outcome["count_mismatches"], outcome["fingerprint_mismatches"]), (1, 0, 1))

    def test_count_difference_fails(self):
        plan, a, b = data()
        b["entries"][0]["count"] = 2
        rc, outcome = self.run_gate(plan, a, b)
        self.assertEqual((rc, outcome["count_mismatches"]), (1, 1))

    def test_both_missing_the_same_bucket_is_not_a_pass(self):
        plan, a, b = data()
        a["entries"] = [x for x in a["entries"] if x["key"] != OBJECTS]
        b["entries"] = [x for x in b["entries"] if x["key"] != OBJECTS]
        self.assertEqual(self.run_gate(plan, a, b), (1, {"status": "scope-mismatch"}))

    def test_empty_source_accounts_are_not_a_restore_proof(self):
        plan, a, b = data()
        for d in (a, b):
            next(x for x in d["entries"] if x["key"] == OWNER)["count"] = 0
        self.assertEqual(self.run_gate(plan, a, b), (1, {"status": "empty-account-baseline"}))

    def test_wrong_side_wrong_freeze_duplicates_and_type_are_invalid(self):
        for field, value in [("freeze", "old-freeze-0002"), ("side", "source")]:
            plan, a, b = data()
            b[field] = value
            self.assertEqual(self.run_gate(plan, a, b), (2, {"status": "invalid-manifest"}))
        for patch in ("duplicates", "bool", "zero-digest", "private-field"):
            plan, a, b = data()
            if patch == "duplicates":
                b["entries"].append(copy.deepcopy(b["entries"][0]))
            elif patch == "bool":
                b["entries"][0]["count"] = True
            elif patch == "zero-digest":
                b["entries"][0]["fingerprint"] = "0" * 64
            else:
                b["entries"][0]["extra"] = "private-fixture-123"
            self.assertEqual(self.run_gate(plan, a, b), (2, {"status": "invalid-manifest"}))

    def test_malformed_json_and_duplicate_fields_refuse(self):
        plan, a, b = data()
        for body in ("not json", json.dumps(b).replace('"side":', '"side":"junk","side":')):
            self.assertEqual(self.run_gate(plan, a, body), (2, {"status": "invalid-manifest"}))

    def test_scope_cannot_omit_base_accounts_tables(self):
        plan, a, b = data()
        plan["expected"].remove(OWNER)
        self.assertEqual(self.run_gate(plan, a, b), (2, {"status": "invalid-manifest"}))


if __name__ == "__main__":
    unittest.main()

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_compare_restore import FREEZE, OBJECTS, OWNER, data


def snapshots():
    scope, baseline, _ = data()
    old = copy.deepcopy(baseline)
    new = copy.deepcopy(baseline)
    old["side"], new["side"] = "old", "new"
    return scope, baseline, old, new


def edit(s, key=OWNER, *, signature="1", count=None):
    target = next(x for x in s["entries"] if x["key"] == key)
    target["fingerprint"] = signature * 64
    if count is not None:
        target["count"] = count


class Cutback(unittest.TestCase):
    def invoke(self, args):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for index, v in enumerate(args):
                p = Path(folder) / f"hidden-{index}.json"
                p.write_text(json.dumps(v), encoding="utf-8")
                paths.append(str(p))
            before = [Path(p).read_bytes() for p in paths]
            r = subprocess.run([sys.executable, str(Path(__file__).with_name("plan_cutback.py")), *paths],
                               capture_output=True, text=True, timeout=5, check=False)
            self.assertEqual(before, [Path(p).read_bytes() for p in paths])
            for marker in (FREEZE, OBJECTS, OWNER, "hidden-"):
                self.assertNotIn(marker, r.stdout + r.stderr)
            o = json.loads(r.stdout)
            return r.returncode, o

    def test_identical_is_no_evidence_of_drift_not_authorization(self):
        rc, info = self.invoke(snapshots())
        self.assertEqual((rc, info["status"]), (0, "no-manifest-drift"))

    def test_same_count_new_update_and_new_delete_each_block(self):
        for count in (None, 0):
            scope, b, o, n = snapshots()
            edit(n, count=count)
            rc, info = self.invoke((scope, b, o, n))
            self.assertEqual((rc, info["status"], info["new_only"]), (1, "preserve-new-changes", 1))

    def test_conflicting_updates_in_same_group_never_choose_a_winner(self):
        scope, b, o, n = snapshots()
        edit(n, signature="2")
        edit(o, signature="3")
        rc, info = self.invoke((scope, b, o, n))
        self.assertEqual((rc, info["status"], info["diverged"]), (1, "hold-both-sides", 1))

    def test_both_sides_have_different_groups_never_pick_a_whole_side(self):
        scope, b, o, n = snapshots()
        edit(n, OBJECTS, signature="2")
        edit(o, OWNER, signature="3")
        rc, info = self.invoke((scope, b, o, n))
        self.assertEqual((rc, info["status"], info["new_only"], info["old_only"]),
                         (1, "hold-both-sides", 1, 1))

    def test_changes_only_in_old_need_review(self):
        scope, b, o, n = snapshots()
        edit(o)
        rc, info = self.invoke((scope, b, o, n))
        self.assertEqual((rc, info["status"], info["old_only"]), (1, "review-old-changes", 1))

    def test_same_changes_in_both_are_not_no_writes(self):
        scope, b, o, n = snapshots()
        edit(o)
        edit(n)
        rc, info = self.invoke((scope, b, o, n))
        self.assertEqual((rc, info["status"], info["converged"]), (1, "same-now-recheck-changes", 1))

    def test_matching_inventory_holes_block(self):
        scope, b, o, n = snapshots()
        for manifest in (b, o, n):
            manifest["entries"] = [x for x in manifest["entries"] if x["key"] != OBJECTS]
        self.assertEqual(self.invoke((scope, b, o, n)), (1, {"status": "scope-mismatch"}))

    def test_wrong_run_or_side_invalid(self):
        for field, value in (("side", "restored"), ("freeze", "fixture-wrong-stage")):
            scope, b, o, n = snapshots()
            n[field] = value
            self.assertEqual(self.invoke((scope, b, o, n)), (2, {"status": "invalid-manifest"}))


if __name__ == "__main__":
    unittest.main()

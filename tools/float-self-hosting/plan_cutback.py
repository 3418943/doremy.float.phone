#!/usr/bin/env python3
"""Read-only three-way Float cutback gate. Never restores, overwrites, or switches."""
import hmac
import json
import sys

from compare_restore import USER_TABLE, inventory, plan, read_json


def same(a, b):
    return a[0] == b[0] and hmac.compare_digest(a[1], b[1])


def assess(scope, baseline, old_side, new_side):
    freeze, keys = plan(scope)
    enrolled = inventory(baseline, "source", freeze)
    old_now = inventory(old_side, "old", freeze)
    new_now = inventory(new_side, "new", freeze)
    if any(set(manifest) != keys for manifest in (enrolled, old_now, new_now)):
        return {"status": "scope-mismatch"}
    if enrolled[USER_TABLE][0] == 0:
        return {"status": "empty-account-baseline"}
    groups = {"old_only": 0, "new_only": 0, "diverged": 0, "converged": 0}
    for key in keys:
        ref, old, new = enrolled[key], old_now[key], new_now[key]
        moved_old, moved_new = not same(ref, old), not same(ref, new)
        if moved_old and moved_new:
            groups["converged" if same(old, new) else "diverged"] += 1
        elif moved_old:
            groups["old_only"] += 1
        elif moved_new:
            groups["new_only"] += 1
    if groups["diverged"] or (groups["old_only"] and groups["new_only"]):
        status = "hold-both-sides"
    elif groups["new_only"]:
        status = "preserve-new-changes"
    elif groups["old_only"]:
        status = "review-old-changes"
    elif groups["converged"]:
        status = "same-now-recheck-changes"
    else:
        status = "no-manifest-drift"
    return {"status": status, "checked": len(keys), **groups}


def main():
    if len(sys.argv) != 5:
        print("用法：python3 plan_cutback.py SCOPE.json BASELINE.json OLD.json NEW.json", file=sys.stderr)
        return 2
    try:
        result = assess(*(read_json(arg) for arg in sys.argv[1:]))
    except (OSError, ValueError, UnicodeError, RecursionError):
        print('{"status":"invalid-manifest"}')
        return 2
    print(json.dumps(result, separators=(",", ":")))
    # Even status 0 conveys no approval or proof of stop-writes.
    return int(result["status"] != "no-manifest-drift")


if __name__ == "__main__":
    sys.exit(main())

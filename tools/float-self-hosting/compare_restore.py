#!/usr/bin/env python3
"""Compare independently obtained Float migration inventories. No DB connection."""
import hmac
import json
import re
import sys
from pathlib import Path

LIMIT = 1024 * 1024
ENTRIES_LIMIT = 2048
MAX_COUNT = 2**63 - 1
KEY = re.compile(r"(?:table|bucket):[a-z0-9_.-]{1,96}")
RUN = re.compile(r"[a-z0-9_-]{12,64}")
TAG = re.compile(r"[a-f0-9]{64}")
CORE = {"table:public.app_users", "table:public.app_sessions", "table:public.activation_codes"}
USER_TABLE = "table:public.app_users"
EMPTY_TAG = "0" * 64


def require(condition):
    if not condition:
        raise ValueError


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def object_with(value, keys):
    require(type(value) is dict and set(value) == set(keys))


def read_json(arg):
    with Path(arg).open("rb") as source:
        raw = source.read(LIMIT + 1)
    require(len(raw) <= LIMIT)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def plan(data):
    object_with(data, ("format", "freeze", "expected"))
    require(data["format"] == "float-restore-scope-v1")
    freeze, expected = data["freeze"], data["expected"]
    require(type(freeze) is str and RUN.fullmatch(freeze))
    require(type(expected) is list and 1 <= len(expected) <= ENTRIES_LIMIT)
    require(all(type(x) is str and KEY.fullmatch(x) for x in expected))
    keys = set(expected)
    require(len(keys) == len(expected) and CORE <= keys)
    return freeze, keys


def inventory(data, side, freeze):
    object_with(data, ("format", "side", "freeze", "entries"))
    require(data["format"] == "float-restore-inventory-v1"
            and data["side"] == side and data["freeze"] == freeze)
    entries = data["entries"]
    require(type(entries) is list and 1 <= len(entries) <= ENTRIES_LIMIT)
    result = {}
    for item in entries:
        object_with(item, ("key", "count", "fingerprint"))
        key, count, stamp = item["key"], item["count"], item["fingerprint"]
        require(type(key) is str and KEY.fullmatch(key) and key not in result)
        require(type(count) is int and 0 <= count <= MAX_COUNT)
        require(type(stamp) is str and TAG.fullmatch(stamp) and stamp != EMPTY_TAG)
        result[key] = (count, stamp)
    return result


def compare(scope, source, target):
    freeze, keys = plan(scope)
    left = inventory(source, "source", freeze)
    right = inventory(target, "restored", freeze)
    if set(left) != keys or set(right) != keys:
        return {"status": "scope-mismatch"}
    if left[USER_TABLE][0] == 0:
        return {"status": "empty-account-baseline"}
    counts = sum(left[key][0] != right[key][0] for key in keys)
    tags = sum(not hmac.compare_digest(left[key][1], right[key][1]) for key in keys)
    return {"status": "match" if not (counts or tags) else "mismatch",
            "compared": len(keys), "count_mismatches": counts, "fingerprint_mismatches": tags}


def main():
    if len(sys.argv) != 4:
        print("用法：python3 compare_restore.py SCOPE.json SOURCE.json RESTORED.json", file=sys.stderr)
        return 2
    try:
        summary = compare(*(read_json(arg) for arg in sys.argv[1:]))
    except (OSError, ValueError, UnicodeError, RecursionError):
        # Unknown input might include real identities and keys. Never echo it.
        print('{"status":"invalid-manifest"}')
        return 2
    print(json.dumps(summary, separators=(",", ":")))
    return 0 if summary["status"] == "match" else 1


if __name__ == "__main__":
    sys.exit(main())

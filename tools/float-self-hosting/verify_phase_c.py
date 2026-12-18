#!/usr/bin/env python3
"""Read-only Float reconciliation. No connection, restore or approval code."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

import compare_restore as gate


TABLE = re.compile(r"(?:public\.[a-z_][a-z0-9_]{0,62}|storage\.(?:buckets|objects))")
BUCKET = re.compile(r"[a-z0-9][a-z0-9_.-]{0,95}")
MAX_ROWS = 250_000
MAX_LINE = 16 * 1024 * 1024
MAX_STREAM = 256 * 1024 * 1024
MAX_MEDIA = 4 * 1024**3
EXTRAS = {
    "public.app_users": "r.id::text, r.status::text",
    "storage.buckets": "r.id::text, NULL::text",
    "storage.objects": "r.bucket_id::text, r.name::text",
}


def resources(scope):
    freeze, expected = gate.plan(scope)
    tables = sorted(k[6:] for k in expected if k.startswith("table:"))
    buckets = {k[7:] for k in expected if k.startswith("bucket:")}
    gate.require({"storage.buckets", "storage.objects"} <= set(tables))
    gate.require(all(TABLE.fullmatch(t) for t in tables))
    gate.require(buckets and all(BUCKET.fullmatch(b) for b in buckets))
    return freeze, tables, buckets


def sql(scope, side):
    """Generate psql -X -w -qAt input; no URLs, credentials or user SQL."""
    freeze, tables, _ = resources(scope)
    gate.require(side in ("source", "restored"))
    yield r"""\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL search_path = pg_catalog;
SET LOCAL row_security = off;
SET LOCAL client_encoding = 'UTF8';
SET LOCAL timezone = 'UTC';
SET LOCAL datestyle = 'ISO, YMD';
SET LOCAL intervalstyle = 'iso_8601';
SET LOCAL bytea_output = 'hex';
SET LOCAL extra_float_digits = 3;"""
    yield f"SELECT json_build_array('start','{side}','{freeze}');"
    # A pair of correct labels can still point at the same running database.
    # Use pg_control_system only when already allowed. Otherwise detect reuse
    # in the same postmaster lifetime, not across restarts. Neither proves origin.
    yield r"""SELECT has_function_privilege('pg_catalog.pg_control_system()', 'EXECUTE') AS can_read_cluster
\gset
\if :can_read_cluster
SELECT (pg_control_system()).system_identifier AS float_cluster
\gset
\else
\set float_cluster NULL
\endif
SELECT json_build_array('origin',
    (extract(epoch FROM pg_postmaster_start_time()) * 1000000)::bigint, oid::bigint,
    :float_cluster::bigint)
FROM pg_database WHERE datname=current_database();"""
    # Inventory every public relation of these kinds, not just the expected list.
    # Unsupported table kinds, partitions, inherited tables and missing tables stop comparison.
    yield """SELECT json_build_array('catalog', json_agg(
    json_build_array(n.nspname || '.' || c.relname, c.relkind,
      c.relispartition OR EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhrelid=c.oid
                                   OR i.inhparent=c.oid))
    ORDER BY n.nspname COLLATE "C", c.relname COLLATE "C"))
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE (n.nspname='public' AND c.relkind IN ('r','p','f','m'))
   OR (n.nspname='storage' AND c.relname IN ('buckets','objects'));"""
    # Do not issue row reads against a substituted view/foreign table; a rejected
    # stream deliberately has no trailer. Inputs must be trusted, frozen copies.
    names = ",".join("'" + t + "'" for t in tables)
    yield rf"""SELECT count(*)={len(tables)} AND bool_and(c.relkind='r') AS ordinary
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname || '.' || c.relname IN ({names})
  AND n.nspname IN ('public','storage')
\gset
\if :ordinary
\else
ROLLBACK;
\quit
\endif"""
    for table in tables:
        schema, name = table.split(".")
        ref = f'"{schema}"."{name}"'
        fields = EXTRAS.get(table, "NULL::text, NULL::text")
        yield f"""SELECT json_build_array('table','{table}',(SELECT count(*) FROM ONLY {ref}),
    json_agg(json_build_array(attname,format_type(atttypid,atttypmod),attnotnull) ORDER BY attnum))
FROM pg_attribute WHERE attrelid='{ref}'::regclass AND attnum>0 AND NOT attisdropped;
SELECT json_build_array('row','{table}',r::text,{fields}) FROM ONLY {ref} AS r;"""
    yield f"COMMIT;\nSELECT json_build_array('end','{side}','{freeze}');"


def stream_rows(stream):
    total = 0
    while raw := stream.readline(MAX_LINE + 1):
        total += len(raw)
        gate.require(total <= MAX_STREAM and len(raw) <= MAX_LINE and raw.endswith(b"\n"))
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=gate.unique)
        gate.require(type(record) is list)
        yield record


def entry(secret, freeze, key, descriptor, parts):
    # Sort fixed-size, private per-row digests, not the plaintext. Preserve multiplicity.
    def mac(data):
        return hmac.digest(secret, data, "sha256")

    header = json.dumps(["float-pg-inventory-v1", freeze, key, descriptor, len(parts)],
                        separators=(",", ":"), allow_nan=False).encode()
    stamp = mac(b"set\0" + mac(header) + b"".join(sorted(parts)))
    return {"key": key, "count": len(parts), "fingerprint": stamp.hex()}


def storage_witness(scope, observation):
    """Check a separate offline object inventory, including every empty bucket."""
    freeze, _, buckets = resources(scope)
    gate.object_with(observation, ("format", "freeze", "buckets"))
    values = observation["buckets"]
    gate.require(observation["format"] == "float-storage-observation-v1"
                 and observation["freeze"] == freeze and type(values) is dict
                 and set(values) == buckets)
    expected = {}
    for bucket, files in values.items():
        gate.require(type(files) is list)
        for obj in files:
            gate.object_with(obj, ("path_sha256", "size", "sha256"))
            for name in ("path_sha256", "sha256"):
                gate.require(type(obj[name]) is str and gate.TAG.fullmatch(obj[name])
                             and obj[name] != gate.EMPTY_TAG)
            k = bucket, obj["path_sha256"]
            gate.require(k not in expected and type(obj["size"]) is int
                         and 0 <= obj["size"] <= MAX_MEDIA)
            expected[k] = obj["size"], obj["sha256"]
    return expected


def media(root, buckets, listed, secret, seen, expected, check_source):
    """Require complete frozen trees, including empty buckets. Never follow links."""
    gate.require(not root.is_symlink() and root.is_dir())
    children = list(root.iterdir())
    gate.require({p.name for p in children} == buckets)
    total = 0
    found = set()
    gate.require(len(listed) == len(expected))
    for bucket in sorted(buckets):
        start = root / bucket
        stack, parts = [start], []
        while stack:
            path = stack.pop()
            info = path.lstat()
            identity = info.st_dev, info.st_ino
            gate.require(identity not in seen)
            seen.add(identity)
            gate.require(len(seen) <= MAX_ROWS * 4)
            if stat.S_ISDIR(info.st_mode):
                stack.extend(path.iterdir())
                continue
            gate.require(stat.S_ISREG(info.st_mode) and path != start and info.st_nlink == 1)
            name = path.relative_to(start).as_posix()
            gate.require((bucket, name) in listed)
            found.add((bucket, name))
            total += info.st_size
            gate.require(total <= MAX_MEDIA)
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
                opened = os.fstat(handle.fileno())
                gate.require(os.path.samestat(info, opened))
                tag = hashlib.file_digest(handle, "sha256").digest()
                after = os.fstat(handle.fileno())
                gate.require(info.st_size == after.st_size and info.st_mtime_ns == after.st_mtime_ns
                             and info.st_ctime_ns == after.st_ctime_ns)
            k = bucket, hashlib.sha256(name.encode("utf-8")).hexdigest()
            gate.require(k in expected)
            # The independent byte baseline anchors the source; the existing
            # comparer remains responsible for content changes at the destination.
            if check_source:
                gate.require(expected[k] == (info.st_size, tag.hex()))
            material = info.st_size.to_bytes(8, "big") + tag + name.encode("utf-8")
            parts.append(hmac.digest(secret, b"object\0" + material, "sha256"))
        yield bucket, parts
    gate.require(found == listed)


def collect(scope, side, rows, root, secret, seen, expected):
    freeze, tables, buckets = resources(scope)
    gate.require(next(rows) == ["start", side, freeze])
    origin, boot_us, db_oid, cluster = next(rows)
    gate.require(origin == "origin" and type(boot_us) is int and 0 < boot_us < 2**63
                 and type(db_oid) is int and 0 < db_oid < 2**32
                 and (cluster is None or (type(cluster) is int and 0 < cluster < 2**63)))
    catalog = next(rows)
    gate.require(catalog == ["catalog", [[t, "r", False] for t in tables]]
                 and all(record[2] is False for record in catalog[1]))
    listed, observed, entries = set(), set(), []
    has_account, total = False, 0
    for table in tables:
        kind, name, count, columns = next(rows)
        gate.require(kind == "table" and table == name and type(count) is int and count >= 0)
        total += count
        gate.require(total <= MAX_ROWS and type(columns) is list and columns)
        for column in columns:
            gate.require(type(column) is list and len(column) == 3
                         and type(column[0]) is str and type(column[1]) is str
                         and type(column[2]) is bool)
        parts = []
        for _ in range(count):
            kind, name, text, first, second = next(rows)
            gate.require(kind == "row" and name == table and type(text) is str)
            parts.append(hmac.digest(secret, b"row\0" + text.encode("utf-8"), "sha256"))
            if table == "public.app_users":
                gate.require(type(first) is str and first and type(second) is str)
                has_account |= first != "local_user" and second == "active"
            elif table == "storage.buckets":
                gate.require(first in buckets and first not in observed and second is None)
                observed.add(first)
            elif table == "storage.objects":
                gate.require(first in buckets and type(second) is str and second)
                gate.require((first, second) not in listed)
                listed.add((first, second))
            else:
                gate.require(first is None and second is None)
        entries.append(entry(secret, freeze, "table:" + table, columns, parts))
    gate.require(next(rows) == ["end", side, freeze] and has_account and observed == buckets)
    for bucket, parts in media(root, buckets, listed, secret, seen, expected, side == "source"):
        entries.append(entry(secret, freeze, "bucket:" + bucket, [], parts))
    return (boot_us, db_oid, cluster), {
        "format": "float-restore-inventory-v1", "side": side, "freeze": freeze,
        "entries": entries,
    }


def verify(scope, observation, stream, source_tree, restored_tree):
    expected = storage_witness(scope, observation)
    secret, seen = secrets.token_bytes(32), set()
    rows = stream_rows(stream)
    source_origin, left = collect(scope, "source", rows, source_tree, secret, seen, expected)
    restored_origin, right = collect(scope, "restored", rows, restored_tree, secret, seen, expected)
    gate.require(next(rows, None) is None)
    left_boot, left_oid, left_cluster = source_origin
    right_boot, right_oid, right_cluster = restored_origin
    if left_oid == right_oid:
        if left_cluster is not None and right_cluster is not None:
            gate.require(left_cluster != right_cluster)
        else:
            gate.require(left_boot != right_boot)
    result = gate.compare(scope, left, right)
    # Keep the logging surface fixed even if the shared comparer evolves.
    gate.require(result["status"] in ("match", "mismatch"))
    summary = {"status": result["status"]}
    for key in ("compared", "count_mismatches", "fingerprint_mismatches"):
        gate.require(type(result[key]) is int)
        summary[key] = result[key]
    return summary


def main(args):
    try:
        if len(args) == 3 and args[0] == "--sql":
            print("\n".join(sql(gate.read_json(args[1]), args[2])))
            return 0
        gate.require(len(args) == 5 and args[0] == "--compare" and hasattr(os, "O_NOFOLLOW"))
        result = verify(gate.read_json(args[1]), gate.read_json(args[2]),
                        sys.stdin.buffer, Path(args[3]), Path(args[4]))
    except (OSError, ValueError, TypeError, KeyError, StopIteration, RecursionError, OverflowError):
        # Never include table names, rows, filenames, identities or fingerprints.
        print('{"status":"incomplete-evidence"}')
        return 2
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["status"] == "match" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

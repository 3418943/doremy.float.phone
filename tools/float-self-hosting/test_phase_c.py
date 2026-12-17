#!/usr/bin/env python3
"""Synthetic-only PG and object byte tests for verify_phase_c.py."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from test_restore_materialized import (LocalCluster, PIN, SCHEMA, SOURCE, TARGET, TABLE_KEYS,
                                       require, seed)


def main():
    require(len(sys.argv) == 2 and sys.platform == "linux" and os.getuid() > 0)
    root = Path(sys.argv[1]).resolve()
    for name, digest in PIN.items():
        require(hashlib.sha256((root / name).read_bytes()).hexdigest() == digest)
    tool = root / "tools/float-self-hosting/verify_phase_c.py"
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="float-pg-gate-", dir="/tmp") as temp:
        run = Path(temp)
        pg = LocalCluster(run)
        try:
            pg.start()
            version = pg.sql("postgres", "SHOW server_version;")
            for role in ("anon", "authenticated", "service_role"):
                pg.sql("postgres", f"CREATE ROLE {role} NOLOGIN;")
            for db in (SOURCE, TARGET):
                pg.sql("postgres", f"CREATE DATABASE {db};")
            pg.sql(SOURCE, (root / SCHEMA).read_bytes())
            owner, token = seed(pg)
            extra = ["public.note_wall_boards"] + [f"public.demo_{i}" for i in range(18)]
            buckets = ["test-" + c for c in "abcd"]
            pg.sql(SOURCE, "CREATE SCHEMA storage;"
                   "CREATE TABLE storage.buckets(id text PRIMARY KEY, public bool NOT NULL);"
                   "CREATE TABLE storage.objects(bucket_id text, name text, metadata jsonb);"
                   + "".join(f"INSERT INTO storage.buckets VALUES ('{b}',false);" for b in buckets)
                   + "".join(f"CREATE TABLE {t}(n numeric,s text,j jsonb);" for t in extra)
                   + r"""INSERT INTO public.note_wall_boards VALUES
                       (12345678901234567890.00001,E'第一条\n留言 🐋',null),
                       (5,'','null'),(5,'','null');""")
            scope = {"format": "float-restore-scope-v1", "freeze": "fixture-20261217",
                     "expected": ["table:" + t for t in
                                  [*TABLE_KEYS, *extra, "storage.buckets", "storage.objects"]]
                                  + ["bucket:" + b for b in buckets]}
            source, target = run / "source", run / "restored"
            for b in buckets:
                (source / b).mkdir(parents=True)
            dump = run / "synthetic.dump"
            pg.run("pg_dump", "-wFc", "--no-owner", "-f", dump, "-d", SOURCE)
            pg.run("pg_restore", "-w", "--single-transaction", "--exit-on-error", "--no-owner",
                   "-d", TARGET, dump)
            shutil.copytree(source, target)
            scope_path = run / "scope.json"
            scope_path.write_text(json.dumps(scope), encoding="ascii")

            observer = run / "objects.json"
            observation = {"format": "float-storage-observation-v1", "freeze": scope["freeze"],
                           "buckets": {b: [] for b in buckets}}
            witness = {"path_sha256": hashlib.sha256("图/鲸🐋".encode()).hexdigest(), "size": 2,
                       "sha256": hashlib.sha256(b"\x00\xff").hexdigest()}

            def invoke(*args, data=b""):
                p = subprocess.run([sys.executable, "-B", "-W", "error", str(tool), args[0],
                                    str(scope_path), *map(str, args[1:])], input=data,
                                   cwd=run, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                                   capture_output=True, timeout=10, check=False)
                require(not p.stderr)
                return p

            def read(db):
                q = invoke("--sql", "source" if db == SOURCE else "restored")
                require(q.returncode == 0 and b"READ ONLY;" in q.stdout)
                return pg.sql(db, q.stdout).encode("utf-8") + b"\n"

            passed = []
            left, right = read(SOURCE), read(TARGET)

            def check(label, code, target_bytes=None, source_bytes=None, tree=target):
                observer.write_text(json.dumps(observation), encoding="ascii")
                p = invoke("--compare", observer, source, tree,
                           data=(left if source_bytes is None else source_bytes)
                           + (right if target_bytes is None else target_bytes))
                result = json.loads(p.stdout)
                require(p.returncode == code and result["status"] ==
                        {0: "match", 1: "mismatch", 2: "incomplete-evidence"}[code])
                if code == 0:
                    require(result["compared"] == 28)
                for private in (owner, token, str(run), scope["freeze"], "图", "test-a",
                                "app_users", "留言", "12345678901234567890"):
                    require(private.encode() not in p.stdout)
                for private_id in json.loads(left.splitlines()[1])[1:]:
                    require(str(private_id).encode() not in p.stdout)
                passed.append(label)

            check("22_public_2_storage_4_buckets_no_objects", 0)
            wrong_db = pg.sql(SOURCE, invoke("--sql", "restored").stdout).encode("utf-8") + b"\n"
            check("same_database_queried_with_both_labels", 2, wrong_db)
            start, origin, remainder = right.split(b"\n", 2)
            _, boot, oid, cluster = json.loads(origin)
            _, first_boot, first_oid, first_cluster = json.loads(left.splitlines()[1])
            require(type(cluster) is int and cluster == first_cluster and boot == first_boot
                    and oid != first_oid)
            check("missing_database_marker", 2, start + b"\n" + remainder)
            # Simulate restarts, coincident OIDs and roles without control access.
            cases = [
                ("bad_boot", True, oid, cluster, 2),
                ("bad_oid", boot, 2**32, cluster, 2),
                ("bad_cluster", boot, oid, False, 2),
                ("same_db_after_restart", boot + 1, first_oid, cluster, 2),
                ("different_cluster_same_boot_and_oid", boot, first_oid, cluster ^ 1, 0),
                ("same_running_db_without_control", boot, first_oid, None, 2),
                ("different_db_without_control", boot, oid, None, 0),
            ]
            for label, when, identity, system, code in cases:
                marker = json.dumps(["origin", when, identity, system]).encode("ascii")
                check(label, code, b"\n".join((start, marker, remainder)))
            observation["buckets"].pop("test-b")
            check("no_independent_empty_bucket_evidence", 2)
            observation["buckets"]["test-b"] = []
            observation["buckets"]["test-a"] = [witness]
            check("both_catalogs_and_trees_omit_independently_observed_file", 2)
            observation["buckets"]["test-a"] = []
            check("copied_source_instead_of_restored", 2, left)
            check("different_snapshot_label", 2, right.replace(b"fixture-20261217", b"fixture-20261218"))
            check("truncated_psql_stream", 2, right.rsplit(b"\n", 2)[0] + b"\n")
            check("same_media_root", 2, tree=source)
            # The restricted role only exists in this disposable test database.
            # RLS must stop the read rather than silently return zero rows.
            pg.sql(TARGET, "REVOKE EXECUTE ON FUNCTION pg_catalog.pg_control_system() FROM PUBLIC;"
                   "GRANT SELECT ON public.activation_codes TO anon;")
            restricted = pg.run("psql", "-wqAXt", "-v", "ON_ERROR_STOP=1", "-d", TARGET,
                                content=b"SET ROLE anon;\n" + invoke("--sql", "restored").stdout,
                                check=False)
            require(restricted.returncode != 0 and b"row-level security" in restricted.stderr)
            require(json.loads(restricted.stdout.splitlines()[1]) == ["origin", boot, oid, None])
            check("restricted_reader_is_not_an_empty_table", 2, restricted.stdout)
            pg.sql(TARGET, "REVOKE SELECT ON public.activation_codes FROM anon;")
            (target / buckets[-1]).rmdir()
            check("one_missing_empty_bucket", 2)
            (target / buckets[-1]).mkdir()
            (target / buckets[0] / "unlisted").write_bytes(b"")
            check("unlisted_byte_file_even_if_catalog_empty", 2)
            (target / buckets[0] / "unlisted").unlink()

            pg.sql(TARGET, "CREATE TABLE public.extra(x int);")
            check("unscoped_public_table", 2, read(TARGET))
            pg.sql(TARGET, "DROP TABLE public.extra; ALTER TABLE public.demo_4 RENAME TO other;"
                           "CREATE VIEW public.demo_4 AS SELECT * FROM public.other;")
            no_rows = read(TARGET)
            require(b'["row",' not in no_rows)
            check("unexpected_view_stops_before_row_reads", 2, no_rows)
            pg.sql(TARGET, "DROP VIEW public.demo_4; ALTER TABLE public.other RENAME TO demo_4;"
                           "ALTER TABLE public.demo_4 ADD COLUMN k int;")
            check("empty_table_shape_change", 1, read(TARGET))
            pg.sql(TARGET, "ALTER TABLE public.demo_4 DROP COLUMN k;"
                           "UPDATE public.note_wall_boards SET n=n+0.00001 WHERE n>10;")
            check("sub_float_precision_numeric_change", 1, read(TARGET))
            pg.sql(TARGET, "UPDATE public.note_wall_boards SET n=n-0.00001 WHERE n>10;"
                           "UPDATE public.note_wall_boards SET j=NULL WHERE n=5;")
            check("sql_null_not_json_null", 1, read(TARGET))
            pg.sql(TARGET, "UPDATE public.note_wall_boards SET j='null' WHERE n=5;"
                           "UPDATE public.app_users SET status='disabled' WHERE id<>'local_user';")
            check("placeholder_only_active", 2, read(TARGET))
            pg.sql(TARGET, "UPDATE public.app_users SET status='active' WHERE username='fixture_owner';")
            check("rows_with_duplicates_survive_reordering", 0, read(TARGET))

            for db, base in ((SOURCE, source), (TARGET, target)):
                pg.sql(db, "INSERT INTO storage.objects VALUES('test-a','图/鲸🐋','{}');")
                (base / "test-a" / "图").mkdir()
            left, right = read(SOURCE), read(TARGET)
            observation["buckets"]["test-a"] = [witness]
            check("both_sides_missing_same_file", 2)
            path = Path("test-a/图/鲸🐋")
            (source / path).write_bytes(b"\x00\xff")
            (target / path).write_bytes(b"\x00\xff")
            check("independently_materialized_bytes", 0)
            observation["buckets"]["test-a"] = [witness, witness]
            check("duplicate_witness", 2)
            observation["buckets"]["test-a"] = [dict(witness, sha256="a" * 64)]
            check("same_files_disagree_with_independent_reference", 2)
            observation["buckets"]["test-a"] = [witness]
            (target / path).write_bytes(b"\x00\xfe")
            check("same_size_different_bytes", 1)
            (target / path).unlink()
            (target / path).symlink_to(source / path)
            check("linked_media", 2)
            (target / path).unlink()
            (target / path).write_bytes(b"\x00\xff")
            pg.sql(TARGET, "UPDATE storage.buckets SET public=true WHERE id='test-b';")
            check("bucket_visibility_change", 1, read(TARGET))
            pg.sql(TARGET, "UPDATE storage.buckets SET public=false;"
                           "UPDATE storage.objects SET metadata='{\"size\":2}';")
            check("object_metadata_change", 1, read(TARGET))
            pg.sql(TARGET, "UPDATE storage.objects SET metadata='{}';")
            check("final_match", 0, read(TARGET), read(SOURCE))
        finally:
            pg.stop()
    print(json.dumps({"postgres": version, "synthetic_only": True, "checks": len(passed),
                      "passed": passed}))


if __name__ == "__main__":
    main()

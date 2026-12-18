#!/usr/bin/env python3
"""Test compare_restore on real synthetic PostgreSQL rows and object bytes.

Always creates and stops a fresh local cluster. Inputs are pinned source code,
not a DB, dump, bucket path, inventory, fingerprint key or connection string.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile


HOST = "127.0.0.1"
OWNER = "float_compare_owner"
SOURCE = "float_synthetic_source"
TARGET = "float_synthetic_restored"
BASE = "tools/float-self-hosting/compare_restore.py"
SCHEMA = "docs/account-supabase.sql"
TABLE_KEYS = {
    "public.app_users": "id",
    "public.app_sessions": "token_hash",
    "public.activation_codes": "code",
}
BUCKET = "synthetic-media"
PIN = {
    BASE: "1ab657011d4bc4ae1987b692d9fd94afd072065fd37e40ee4b8dee6fa7b19aff",
    SCHEMA: "043d4e2493bfe48baa03b07d6c922e8c25343e800b091fff2a3e27dc69c0e792",
}
MATERIAL_LIMIT = 1 << 20


def require(ok):
    if not ok:
        raise ValueError("unexpected rehearsal condition")


def json_bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def frame(writer, value):
    writer.update(len(value).to_bytes(8, "big"))
    writer.update(value)


def fingerprint(stamp_key, freeze, resource_key, materialized):
    records = sorted(materialized)
    require(len(records) == len({identity for identity, _ in records}))
    sample = hmac.new(stamp_key, digestmod=hashlib.sha256)
    for field in (b"float-restore-fixture-v1", freeze.encode("ascii"),
                  resource_key.encode("ascii"), len(records).to_bytes(8, "big")):
        frame(sample, field)
    for identity, content in records:
        frame(sample, identity)
        frame(sample, content)
    return {"key": resource_key, "count": len(records), "fingerprint": sample.hexdigest()}


class LocalCluster:
    def __init__(self, directory):
        self.directory = directory
        self.data = directory / "pgdata"
        pg_bin = os.environ.get("PG_BIN", "")
        pg_share = os.environ.get("PG_SHARE", "")
        require(Path(pg_bin).is_absolute() and (not pg_share or Path(pg_share).is_absolute()))
        self.bin = Path(pg_bin)
        self.share = pg_share
        self.start_attempted = False
        self.env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                    "HOME": str(directory), "TZ": "UTC", "PGHOST": HOST, "PGUSER": OWNER,
                    "PGCONNECT_TIMEOUT": "5", "PGOPTIONS": "-c timezone=UTC -c datestyle=ISO,YMD"}
        if "LD_LIBRARY_PATH" in os.environ:
            self.env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]

    def run(self, name, *args, content=None, check=True):
        result = subprocess.run([str(self.bin / name), *map(str, args)],
                                input=content or b"", capture_output=True, check=False,
                                cwd=self.directory, env=self.env, timeout=35)
        if check:
            require(result.returncode == 0)
        return result

    def start(self):
        with socket.socket() as probe:
            probe.bind((HOST, 0))
            port = probe.getsockname()[1]
        password = secrets.token_urlsafe(32)
        initpass, pgpass = self.directory / "initpass", self.directory / "pgpass"
        initpass.write_text(password + "\n", encoding="ascii")
        pgpass.write_text(f"{HOST}:{port}:*:{OWNER}:{password}\n", encoding="ascii")
        self.env.update(PGPORT=str(port), PGPASSFILE=str(pgpass))
        self.run("initdb", "-D", self.data, "-U", OWNER, "--auth-host=scram-sha-256",
                 "--auth-local=reject", "--pwfile=" + str(initpass), "--locale=C.UTF-8",
                 "--encoding=UTF8", *(["-L", self.share] if self.share else []))
        initpass.unlink()
        self.start_attempted = True
        self.run("pg_ctl", "-D", self.data, "-l", self.directory / "server.log", "-w", "-t", 20,
                 "-o", f"-c listen_addresses={HOST} -c unix_socket_directories= -p {port}", "start")
        require(self.sql("postgres", "select current_setting('listen_addresses')='127.0.0.1'"
                         " and inet_server_addr()=inet '127.0.0.1';") == "t")

    def sql(self, db, sql):
        require(db in (SOURCE, TARGET, "postgres"))
        raw = sql.encode("utf-8") if isinstance(sql, str) else sql
        return self.run("psql", "-wqAXt", "-v", "ON_ERROR_STOP=1", "-d", db,
                        content=raw).stdout.decode("utf-8").strip("\n")

    def stop(self):
        if not self.start_attempted:
            return
        self.run("pg_ctl", "-D", self.data, "-w", "-t", 20, "-m", "immediate", "stop", check=False)
        require(self.run("pg_ctl", "-D", self.data, "status", check=False).returncode == 3)


def rows(cluster, db, table, pk, backwards):
    # Fixed identifiers from TABLE_KEYS only, no user SQL or database destination.
    direction = "DESC" if backwards else "ASC"
    lines = cluster.sql(db, f'SELECT to_jsonb(r)::text FROM {table} r '
                        f'ORDER BY r.{pk} COLLATE "C" {direction};')
    require(len(lines.encode("utf-8")) < MATERIAL_LIMIT)
    for line in lines.split("\n") if lines else ():
        row = json.loads(line)
        require(type(row) is dict and type(row[pk]) is str)
        yield row[pk].encode("utf-8"), json_bytes(row)


def objects(tree):
    require(not tree.is_symlink())
    size = 0
    for obj in tree.rglob("*"):
        require(not obj.is_symlink())
        if obj.is_dir():
            continue
        require(obj.is_file())
        size += obj.stat().st_size
        require(size < MATERIAL_LIMIT)
        yield obj.relative_to(tree).as_posix().encode("utf-8"), obj.read_bytes()


def quote(value):
    return "'" + value.replace("'", "''") + "'"


def seed(cluster):
    user = "acct_restore_fixture_owner"
    other = "acct_restore_fixture_disabled"
    hashes = [secrets.token_hex(32) for _ in range(7)]
    cluster.sql(SOURCE,
                "INSERT INTO public.app_users (id,username,password_hash,display_name,status) VALUES "
                + "(" + ",".join(map(quote, (user, "fixture_owner", hashes[0], "旧 账号\n鲸🐋", "active"))) + "),"
                + "(" + ",".join(map(quote, (other, "fixture_disabled", hashes[1], "停用合成账号", "disabled"))) + ");"
                + "INSERT INTO public.activation_codes (code,label,max_uses,used_count,last_used_by,expires_at) VALUES("
                + ",".join((quote(hashes[2]), "'合成'", "4", "2", quote(user), "'2032-02-29T23:59:59.123456Z'")) + "),"
                + "(" + ",".join((quote(hashes[3]), "NULL", "1", "0", "NULL", "NULL")) + ");"
                + "INSERT INTO public.app_sessions (token_hash,user_id,user_agent,expires_at) VALUES("
                + ",".join((quote(hashes[4]), quote(user), "'fixture'", "'2032-02-29T23:59:59.123456Z'")) + "),"
                + "(" + ",".join((quote(hashes[5]), quote(other), "NULL", "'2024-01-01T00:00:00.000001Z'")) + ");")
    return user, hashes[4]


def main():
    phase = "inputs"
    cluster = None
    directory = None
    try:
        require(len(sys.argv) == 2 and sys.platform == "linux" and os.getuid() > 0)
        root = Path(sys.argv[1]).resolve()
        for path, pin in PIN.items():
            require(hashlib.sha256((root / path).read_bytes()).hexdigest() == pin)

        phase = "bootstrap"
        os.umask(0o077)
        directory = Path(tempfile.mkdtemp(prefix="float-inventory-pg-", dir="/tmp"))
        cluster = LocalCluster(directory)
        cluster.start()
        version = cluster.sql("postgres", "SELECT current_setting('server_version');")
        for role in ("anon", "authenticated", "service_role"):
            cluster.sql("postgres", f"CREATE ROLE {role} NOLOGIN;")
        for db in (SOURCE, TARGET):
            cluster.sql("postgres", f"CREATE DATABASE {db};")
        cluster.sql(SOURCE, (root / SCHEMA).read_bytes())
        owner, current_token = seed(cluster)
        bucket_s, bucket_t = (directory / "source" / BUCKET), (directory / "restored" / BUCKET)
        bucket_s.mkdir(parents=True)
        (bucket_s / "图 雨").mkdir()
        (bucket_s / "图 雨" / "鲸🐋.bin").write_bytes(b"\0\r\n" + secrets.token_bytes(48))
        (bucket_s / "zero.txt").write_bytes(b"")
        (bucket_s / "user-card.bin").write_bytes(secrets.token_bytes(24))

        freeze = "fixture-" + secrets.token_hex(12)
        proof_key = secrets.token_bytes(32)
        scope = {"format": "float-restore-scope-v1", "freeze": freeze,
                 "expected": ["table:" + key for key in sorted(TABLE_KEYS)] + ["bucket:" + BUCKET]}
        scope_path, source_path, target_path = [
            directory / name for name in ("scope.json", "source-inventory.json", "restored-inventory.json")]
        scope_path.write_bytes(json_bytes(scope))

        def collect(db, tree):
            backwards = db == TARGET
            entries = [fingerprint(proof_key, freeze, "table:" + name, rows(cluster, db, name, pk, backwards))
                       for name, pk in TABLE_KEYS.items()]
            if tree.is_dir():
                entries.append(fingerprint(proof_key, freeze, "bucket:" + BUCKET, objects(tree)))
            return {"format": "float-restore-inventory-v1", "freeze": freeze,
                    "side": "restored" if backwards else "source",
                    "entries": entries[::-1] if backwards else entries}

        frozen_source = collect(SOURCE, bucket_s)

        phase = "materialized_restore"
        dump = directory / "fixture.dump"
        cluster.run("pg_dump", "-wFc", "--no-owner", "-f", dump, "-d", SOURCE)
        cluster.run("pg_restore", "-w", "--single-transaction", "--exit-on-error", "--no-owner",
                    "-d", TARGET, dump)
        shutil.copytree(bucket_s, bucket_t)
        original_file, target_file = bucket_s / "user-card.bin", bucket_t / "user-card.bin"
        require(not original_file.samefile(target_file))
        # The nonempty source guard alone is not evidence of a real old account;
        # the schema includes an unusable local_user placeholder.
        for db in (SOURCE,TARGET):
            require(cluster.sql(db, "SELECT count(*) FROM public.app_users WHERE id=" + quote(owner)
                                + " AND id<>'local_user';") == "1")

        passed = []
        def compare(label, expected, source=frozen_source):
            nonlocal phase
            phase = label
            source_path.write_bytes(json_bytes(source))
            target_path.write_bytes(json_bytes(collect(TARGET, bucket_t)))
            result = subprocess.run([sys.executable, "-B", str(root / BASE),
                                     str(scope_path), str(source_path), str(target_path)],
                                    capture_output=True, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                                    cwd=directory, timeout=7, check=False)
            require(result.returncode == expected[0] and not result.stderr)
            require(json.loads(result.stdout) == expected[1])
            for hidden in (owner.encode(), current_token.encode(), freeze.encode(),
                           str(directory).encode(), BUCKET.encode(), proof_key.hex().encode()):
                require(hidden not in result.stdout)
            passed.append(label)

        def outcome(status, counts, stamps):
            return (0 if status == "match" else 1,
                    {"status": status, "compared": 4, "count_mismatches": counts,
                     "fingerprint_mismatches": stamps})

        match = outcome("match", 0, 0)
        same_count_diff = outcome("mismatch", 0, 1)
        compare("real_pg_dump_restore_and_separately_materialized_objects", match)
        cluster.sql(TARGET, "UPDATE public.app_users SET display_name='另一个显示名' WHERE id=" + quote(owner) + ";")
        compare("same_account_row_count_changed_data_fails", same_count_diff)
        cluster.sql(TARGET, "UPDATE public.app_users SET display_name=" + quote("旧 账号\n鲸🐋")
                    + " WHERE id=" + quote(owner) + ";")
        cluster.sql(TARGET, "UPDATE public.app_sessions SET expires_at=expires_at+interval '1 microsecond'"
                    " WHERE token_hash=" + quote(current_token) + ";")
        compare("same_session_count_changed_microsecond_fails", same_count_diff)
        cluster.sql(TARGET, "UPDATE public.app_sessions SET expires_at=expires_at-interval '1 microsecond'"
                    " WHERE token_hash=" + quote(current_token) + ";")
        original = target_file.read_bytes()
        target_file.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        compare("same_object_name_size_count_changed_bytes_fail", same_count_diff)
        target_file.write_bytes(original)
        renamed = target_file.with_name("renamed-card.bin")
        target_file.rename(renamed)
        compare("same_object_bytes_size_count_changed_name_fails", same_count_diff)
        renamed.rename(target_file)
        target_file.unlink()
        compare("missing_object_fails_count_and_fingerprint", outcome("mismatch", 1, 1))
        target_file.write_bytes(original)
        relocated = bucket_t.with_name("bucket-outside-inventory")
        bucket_t.rename(relocated)
        compare("missing_target_bucket_fails_scope", (1, {"status": "scope-mismatch"}))
        emptied_scoped_source = bucket_s.with_name("source-bucket-outside-inventory")
        bucket_s.rename(emptied_scoped_source)
        compare("same_bucket_missing_from_both_sides_fails_scope",
                (1, {"status": "scope-mismatch"}), source=collect(SOURCE, bucket_s))
        emptied_scoped_source.rename(bucket_s)
        relocated.rename(bucket_t)
        compare("reinstated_materialized_rows_and_objects_match", match)
        require(collect(SOURCE, bucket_s) == frozen_source)
        phase = "cleanup"
        cluster.stop()
        cluster = None
        shutil.rmtree(directory)
        directory = None
        print(json.dumps({"postgres": version, "synthetic_only": True, "passed": passed},
                         indent=2, ensure_ascii=False))
        return 0
    except Exception:
        print("Float synthetic restore inventory failed: " + phase, file=sys.stderr)
        return 1
    finally:
        try:
            if cluster:
                cluster.stop()
            if directory:
                shutil.rmtree(directory)
        except Exception:
            print("Temporary rehearsal shutdown or cleanup failed; check local fixture.", file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(main())

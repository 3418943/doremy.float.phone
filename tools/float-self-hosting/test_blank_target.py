#!/usr/bin/env python3
"""Real PG17 catalog, synthetic rows only; standalone process, no network or psql."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile

TOOL = Path(__file__).resolve().with_name("check_blank_target.py")
SAMPLE = "float_rehearsal_0123456789ab"
OWNER = "float_compare_owner"
SECOND = 1_000_000
CASES = (
    ("leftover_table", "CREATE TABLE leftover(id int)", "DROP TABLE leftover"),
    ("marker_already_exists", "CREATE TABLE _float_restore_marker(id int)",
     "DROP TABLE _float_restore_marker"),
    ("stray_view", "CREATE VIEW leftover AS SELECT 1 AS n", "DROP VIEW leftover"),
    ("sequence_only", "CREATE SEQUENCE leftover", "DROP SEQUENCE leftover"),
    ("old_schema", "CREATE SCHEMA leftover", "DROP SCHEMA leftover"),
    ("large_object", "SELECT lo_create(123456)", "SELECT lo_unlink(123456)"),
    ("stray_role", "CREATE ROLE scratch_leftover NOLOGIN", "DROP ROLE scratch_leftover"),
    ("other_database", "CREATE DATABASE leftover", "DROP DATABASE leftover"),
    ("publication", "CREATE PUBLICATION scratch_pub", "DROP PUBLICATION scratch_pub"),
    ("function", "CREATE FUNCTION audit_t() RETURNS int LANGUAGE sql AS 'SELECT 1'",
     "DROP FUNCTION audit_t()"),
    ("enum", "CREATE TYPE leftover AS ENUM ('data')", "DROP TYPE leftover"),
)


def require(ok):
    if not ok:
        raise ValueError("synthetic preflight failed")


def tool(flag, data=b""):
    return subprocess.run([sys.executable, "-I", "-B", "-S", "-W", "error", str(TOOL), flag],
                          input=data, capture_output=True, check=False, timeout=5,
                          env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})


def offline(work, query):
    # Only freshly initialized data, no socket or postmaster. Each command ends
    # with semicolon + blank line under the single-user backend's -j mode.
    pg = Path(os.environ["PG_BIN"])
    share = os.environ.get("PG_SHARE")
    require(pg.is_absolute() and (not share or Path(share).is_absolute()))
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "TZ": "UTC", "HOME": str(work)}
    if "LD_LIBRARY_PATH" in os.environ:
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
    data = work / "data"

    def run(binary, *args, stdin=""):
        proc = subprocess.run([pg / binary, *args], input=stdin.encode("ascii"),
                              capture_output=True, env=env, timeout=40, cwd=work)
        require(proc.returncode == 0 and not re.search(rb"(ERROR|FATAL|PANIC):", proc.stderr))
        return proc.stdout.decode("ascii")

    require(run("postgres", "--version").startswith("postgres (PostgreSQL) 17."))
    path = work / "initpass"
    path.write_text(secrets.token_urlsafe(32) + "\n", encoding="ascii")
    run("initdb", "-D", data, "-U", OWNER, "--auth-host=reject", "--auth-local=scram-sha-256",
        "--pwfile=" + str(path), "--locale=C.UTF-8", "--encoding=UTF8", *(["-L", share] if share else []))
    path.unlink()
    args = ("--single", "-D", data, "-c", "listen_addresses=", "-c",
            "unix_socket_directories=" + str(work), "-c", "unix_socket_permissions=0700", "-j")
    run("postgres", *args, "template1", stdin=f"ALTER DATABASE postgres RENAME TO {SAMPLE};\n\n")
    # Fixture-only anchor; for real operation an independently pinned origin is required.
    anchor = """SELECT json_build_object(
        'cluster',(pg_control_system()).system_identifier::text,
        'version',current_setting('server_version_num')::int,
        'oid',(SELECT oid::bigint FROM pg_database WHERE datname=current_database()),
        'boot_us',(extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint,
        'issued_us',(extract(epoch FROM clock_timestamp())*1000000)::bigint);"""
    commands = [anchor, query]
    for _, create, undo in CASES:
        commands.extend((create + ";", query, undo + ";"))
    commands.append(query)
    output = run("postgres", *args, SAMPLE, stdin="\n\n".join(commands) + "\n\n")
    rows = [json.loads(s) for s in re.findall(r'json_build_object = "(\{.*?\})"\t', output)]
    require(len(rows) == len(CASES)+3)
    return rows


def run():
    names = []
    proc = tool("--sql")
    require(proc.returncode == 0 and not proc.stderr)
    header, query = proc.stdout.decode("ascii").split("\n", 1)
    require(header == r"\set ON_ERROR_STOP on")
    with tempfile.TemporaryDirectory(prefix="float-blank-", dir="/tmp") as folder:
        anchor, sample, *examples, ending = offline(Path(folder), query.strip())
    issued = anchor["issued_us"]
    pin = dict(anchor, database=SAMPLE, role=OWNER, expires_us=issued + 250 * SECOND)

    def validate(name, expected=False, target=pin, observed=sample, raw=None):
        if raw is None:
            raw = json.dumps(target).encode() + b"\n" + json.dumps(observed).encode() + b"\n"
        proc = tool("--check", raw)
        require(proc.returncode == (0 if expected else 2) and not proc.stderr)
        require(json.loads(proc.stdout) == {
            "status": "blank-catalog-only" if expected else "stop", "restore_authorized": False})
        names.append(name)

    validate("new_single_user_catalog", True)
    for (name, _, _), record in zip(CASES, examples, strict=True):
        require(any(record[k] is False for k in
                    ("standalone", "quiet", "bootstrap_only", "empty")))
        validate(name, observed=record)
    validate("end_clean_catalog", True, observed=ending)
    for k, value in {"version": anchor["version"]+1, "oid": anchor["oid"]+1, "cluster": "1",
                     "database": "float_rehearsal_different123", "role": "other",
                     "boot_us": anchor["boot_us"]-1, "expires_us": issued,
                     "issued_us": issued + 90*SECOND}.items():
        validate("wrong_pin_" + k, target=dict(pin, **{k: value}))
    stale = issued - 65*SECOND
    validate("old_observation", target=dict(pin, issued_us=stale, boot_us=stale,
                                           expires_us=stale + 250*SECOND),
             observed=dict(sample, observed_us=stale, boot_us=stale))
    old = issued - 1000*SECOND
    validate("reused_boot", target=dict(pin, boot_us=old), observed=dict(sample, boot_us=old))
    validate("not_local_socket", observed=dict(sample, socket_only=False))
    validate("unexpected_field", observed=dict(sample, token="not-a-token"))
    duplicate = b'{"version":' + str(pin["version"]).encode() + b',' + json.dumps(pin).encode()[1:]
    validate("duplicate_key", raw=duplicate + b"\n" + json.dumps(sample).encode() + b"\n")
    validate("truncated", raw=b"{}\n{}")
    validate("large_or_extra", raw=b"*"*9000)
    validate("non_boolean", observed=dict(sample, quiet=1))
    validate("other_session", observed=dict(sample, quiet=False))
    validate("wide_pin", target=dict(pin, expires_us=issued + 301*SECOND))
    validate("future_observation", observed=dict(sample, observed_us=issued + 90*SECOND))
    return names


if __name__ == "__main__":
    require(len(sys.argv) == 1 and sys.platform == "linux" and os.getuid() > 0)
    os.umask(0o077)
    checks = run()
    print(json.dumps({"synthetic_only": True, "checks": len(checks), "passed": checks}))

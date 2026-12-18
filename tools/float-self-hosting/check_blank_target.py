#!/usr/bin/env python3
"""Check a *blank* PostgreSQL 17 scratch target, before provisioning any marker.

No connections, dump reader, SQL from inputs, write operation or approval token.
The caller owns isolation and must pin the dedicated cluster out of band.
"""
import json
import re
import sys
import time

LIMIT = 4096
SECOND = 1_000_000
CHECKS = {"socket_only", "standalone", "quiet", "bootstrap_only", "empty"}
PINS = {"version", "cluster", "database", "oid", "role", "boot_us"}
SQL = r"""\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL search_path = pg_catalog;
SET LOCAL statement_timeout = '10s';
SELECT json_build_object(
    'version',current_setting('server_version_num')::int,
    'cluster',(pg_control_system()).system_identifier::text,
    'database',current_database(),
    'oid',(SELECT oid::bigint FROM pg_database WHERE datname=current_database()),
    'role',current_user,
    'boot_us',(extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint,
    'observed_us',(extract(epoch FROM statement_timestamp())*1000000)::bigint,
    'socket_only',inet_server_addr() IS NULL AND inet_client_addr() IS NULL
         AND current_setting('listen_addresses')=''
         AND current_setting('unix_socket_directories') LIKE '/%'
         AND strpos(current_setting('unix_socket_directories'),',')=0
         AND current_setting('unix_socket_permissions') IN ('0700','700'),
    'standalone',NOT pg_is_in_recovery() AND current_setting('archive_mode')='off'
         AND current_setting('primary_conninfo')=''
         AND current_setting('shared_preload_libraries')=''
         AND NOT EXISTS (SELECT FROM pg_foreign_server)
         AND NOT EXISTS (SELECT FROM pg_subscription)
         AND NOT EXISTS (SELECT FROM pg_publication)
         AND NOT EXISTS (SELECT FROM pg_replication_slots)
         AND NOT EXISTS (SELECT FROM pg_event_trigger),
    'quiet',current_setting('track_activities')='on'
         AND NOT EXISTS (SELECT FROM pg_stat_activity WHERE pid <> pg_backend_pid()
                        AND (datid IS NOT NULL OR backend_type IS NULL OR backend_type='walsender'))
         AND NOT EXISTS (SELECT FROM pg_prepared_xacts),
    'bootstrap_only',current_user=session_user
         AND (SELECT oid=10 FROM pg_roles WHERE rolname=current_user)
         AND NOT EXISTS (SELECT FROM pg_roles WHERE oid >= 16384 OR
                         (oid <> 10 AND rolname NOT LIKE 'pg\_%'))
         AND (SELECT count(*)=2 FROM pg_database WHERE datistemplate
              AND datname IN ('template0','template1'))
         AND (SELECT NOT datistemplate AND datallowconn FROM pg_database
              WHERE datname=current_database())
         AND NOT EXISTS (SELECT FROM pg_database WHERE datname <> current_database()
                         AND NOT (datistemplate AND datname IN ('template0','template1')))
         AND NOT EXISTS (SELECT FROM pg_tablespace WHERE spcname NOT IN ('pg_default','pg_global'))
         AND NOT EXISTS (SELECT FROM pg_db_role_setting)
         AND NOT EXISTS (SELECT FROM pg_extension WHERE extname <> 'plpgsql'),
    'empty',NOT EXISTS (SELECT FROM pg_namespace WHERE nspname NOT IN
                        ('pg_catalog','pg_toast','information_schema','public'))
         AND NOT EXISTS (SELECT FROM pg_class WHERE oid >= 16384
                         OR relnamespace='public'::regnamespace)
         AND NOT EXISTS (SELECT FROM pg_proc WHERE oid >= 16384
                         OR pronamespace='public'::regnamespace)
         AND NOT EXISTS (SELECT FROM pg_type WHERE oid >= 16384
                         OR typnamespace='public'::regnamespace)
         AND NOT EXISTS (SELECT FROM pg_largeobject_metadata)
);
COMMIT;"""


def require(ok):
    if not ok:
        raise ValueError("check failed")


def unique(pairs):
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def decode(data):
    require(len(data) <= LIMIT)
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    require(type(obj) is dict)
    return obj


def check(pin, observation, now):
    require(pin.keys() == PINS | {"issued_us", "expires_us"})
    require(observation.keys() == PINS | CHECKS | {"observed_us"})
    require(all(observation[k] is True for k in CHECKS))
    require(all(type(observation[k]) is type(pin[k]) and observation[k] == pin[k] for k in PINS))
    require(type(pin["version"]) is int and 170000 <= pin["version"] < 180000)
    require(type(pin["oid"]) is int and 0 < pin["oid"] < 2**32)
    require(re.fullmatch(r"[1-9][0-9]{0,18}", pin["cluster"]) and int(pin["cluster"]) < 2**63)
    require(re.fullmatch(r"float_rehearsal_[a-z0-9]{12,32}", pin["database"]))
    require(re.fullmatch(r"[a-z][a-z0-9_]{0,62}", pin["role"]))
    boot, issued, expiry = (pin[k] for k in ("boot_us", "issued_us", "expires_us"))
    sampled = observation["observed_us"]
    require(all(type(ts) is int for ts in (boot, issued, expiry, sampled)))
    require(0 < boot <= issued <= sampled <= now < expiry <= issued + 300 * SECOND)
    require(now - boot <= 900 * SECOND and now - sampled <= 30 * SECOND)


def main(args):
    if args == ["--sql"]:
        print(SQL)
        return 0
    try:
        require(args == ["--check"])
        # Two private lines from trusted orchestration. Never echo metadata.
        lines = sys.stdin.buffer.read(2 * LIMIT + 3).split(b"\n")
        require(len(lines) == 3 and lines[2] == b"")
        check(decode(lines[0]), decode(lines[1]), time.time_ns() // 1000)
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError):
        print('{"status":"stop","restore_authorized":false}')
        return 2
    print('{"status":"blank-catalog-only","restore_authorized":false}')
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

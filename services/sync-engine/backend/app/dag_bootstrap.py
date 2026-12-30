"""Provision only a missing Gewu DAG package, then run the stock sync consumer."""
import base64
import json
import os
from pathlib import Path
import sys
import time

from app.execution_plugin_package import MANIFEST, PACKAGE_ID, build_package, package_row, validate_package
from app.persistence.runtime import postgres_db_conn
from app.script_runtime import capabilities


def provision(conn):
    # Same transaction lock and payload as the stock package upload/disable routes.
    conn.execute("select pg_advisory_xact_lock(73129410)")
    current = package_row(conn, lock=True)
    if current is not None:
        # An explicit uninstall is a tombstone. Never silently reinstall or replace.
        return current["status"]
    if conn.execute("select id from execution_tasks where status in ('queued','running') limit 1").fetchone():
        raise RuntimeError("Finish or cancel active DAG tasks before installing the package")
    archive = build_package()
    manifest = validate_package(archive)
    payload = {"manifest": manifest, "archive": base64.b64encode(archive).decode("ascii")}
    conn.execute("""insert into execution_assets(project_id,id,kind,name,status,payload)
        values (0,?,'plugin',?,'enabled',?::jsonb) on conflict(project_id,id) do nothing""",
        (PACKAGE_ID, manifest["display_name"], json.dumps(payload)))
    return package_row(conn)["status"]


def check_runtime():
    available = capabilities()
    for lang in MANIFEST["languages"]:
        if not available.get(lang, {}).get("available") or (lang == "java" and not available[lang].get("compiler")):
            raise RuntimeError(f"DAG runtime missing: {lang}")


def main():
    marker = Path(os.environ["EXECUTOR_LOOP_HEARTBEAT"])
    if sys.argv[1:] == ["--health"]:
        return 0 if marker.is_file() and 0 <= time.time() - float(marker.read_text()) < 40 else 1
    marker.unlink(missing_ok=True)
    check_runtime()
    with postgres_db_conn() as conn:
        status = provision(conn)
    print(f"{PACKAGE_ID}: {status}", flush=True)
    os.execv(sys.executable, [sys.executable, "-m", "app.dag_worker"])


if __name__ == "__main__":
    sys.exit(main())

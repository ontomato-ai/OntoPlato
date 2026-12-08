"""The physical write scope of a frozen target. Never include credentials in a receipt."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from contextlib import closing
from urllib.parse import urlsplit

from .plugins.dm.driver import connect_dm, dm_connection_params
from .plugins.mysql.driver import connect_mysql, mysql_connection_params
from .plugins.postgresql.driver import connect_postgresql, postgresql_connection_params


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()


def physical_location(target, namespace=None):
    config = target.get("config") or {}
    kind = target.get("target_type")
    if kind == "postgresql":
        params = postgresql_connection_params(target)
        return (kind, params["host"], params["port"], params["dbname"] or params["user"],
                config.get("schema") or "public")
    if kind == "mysql":
        params = mysql_connection_params(target)
        return (kind, params.get("unix_socket") or params.get("host"), params.get("port"),
                params.get("database"))
    if kind in {"dameng", "dm"}:
        from .plugins.dm.sink import normalize_dm_table_prefix
        params = dm_connection_params(target)
        return ("dm", params["host"], params["port"], params["schema"] or params["user"].upper(),
                normalize_dm_table_prefix(config.get("table_prefix")))
    if kind in {"m3", "onn"}:
        raw = str(target.get("endpoint") or "").strip().rstrip("/")
        url = urlsplit(raw if "://" in raw else "//" + raw)
        auth = {**config, **(target.get("auth_config") or {})}
        tenant = auth.get("company") or auth.get("tenant_id")
        explicit = str(auth.get("authorization") or auth.get("auth_header") or "").strip()
        if explicit:
            try:
                principal = base64.b64decode(explicit.split()[-1], validate=True).decode().split(":", 1)[0]
                tenant = principal.split(".", 1)[0] if "." in principal else digest(principal)
            except (ValueError, UnicodeError):
                tenant = digest(explicit)
        return ("m3", url.scheme, url.hostname, url.port, url.path.rstrip("/"),
                tenant, namespace)
    return None


def projected_names(target, plan):
    if target.get("target_type") in {"m3", "onn"}:
        from .m3.mql import M3MQLContract
        return set(M3MQLContract(plan).classes)
    from .sql.model import compile_sql_target_model, relation_query_view_name
    model = compile_sql_target_model(plan, target_type=target["target_type"])
    names = set(model.tables) | set(model.metadata_tables) | {"_datagov_tombstones"}
    names.update(relation_query_view_name(key) for key in model.relations)
    if target.get("target_type") in {"dameng", "dm"}:
        from .plugins.dm.sink import DMSink
        sink = DMSink(target)
        return {sink._physical_table_name(name) for name in names}
    return names


def frozen_location_matches(snapshots, target, namespace):
    from .secrets import runtime_release_target_snapshot
    if isinstance(snapshots, str):
        try:
            snapshots = json.loads(snapshots)
        except ValueError:
            return False
    actual = physical_location(target, namespace)
    if not actual or not isinstance(snapshots, list):
        return False
    return any(isinstance(item, dict) and item.get("id") == target.get("id")
               and (item.get("endpoint") or item.get("config"))
               and physical_location(runtime_release_target_snapshot(item), namespace) == actual
               for item in snapshots)


def _relation_columns(cursor, catalog, owner_filter, owner_args, members, marker):
    tables = sorted({member.split(".", 1)[0] for member in members})
    result = set()
    for start in range(0, len(tables), 500):
        group = tables[start:start + 500]
        slots = ",".join([marker] * len(group))
        cursor.execute(f"select table_name, column_name from {catalog} where {owner_filter}table_name in ({slots})",
                       (*owner_args, *group))
        result.update(f"{table}.{column}" for table, column in cursor.fetchall())
    return result


def inspect_sql_tables(target, plan, relation_members, require_complete_visibility=True):
    """Read catalogs once before adoption. Never run target DDL during preflight."""
    planned = projected_names(target, plan)
    location = physical_location(target)
    kind = location[0]
    if kind == "postgresql":
        schema = location[-1]
        with closing(connect_postgresql(target)) as connection, connection.cursor() as cursor:
            cursor.execute("select c.relname,c.relkind from pg_class c join pg_namespace n on n.oid=c.relnamespace "
                           "where n.nspname=%s and c.relkind in ('r','p','v','m','f','S')", (schema,))
            rows = cursor.fetchall()
            present = {name for name, _ in rows}
            writable = {name for name, kind in rows if kind in {"r", "p", "f"}}
            columns = _relation_columns(cursor, "information_schema.columns", "table_schema=%s and ",
                                        (schema,), relation_members, "%s")

    elif kind == "mysql":
        with closing(connect_mysql(target)) as connection, connection.cursor() as cursor:
            if require_complete_visibility:
                _require_mysql_catalog_visibility(cursor, location[-1])
            cursor.execute("select table_name, table_type from information_schema.tables where table_schema=%s",
                           (location[-1],))
            rows = cursor.fetchall()
            present = {name for name, _ in rows}
            writable = {name for name, kind in rows if kind == "BASE TABLE"}
            columns = _relation_columns(cursor, "information_schema.columns", "table_schema=%s and ",
                                        (location[-1],), relation_members, "%s")
            cursor.execute("select @@lower_case_table_names")
            if cursor.fetchone()[0]:
                planned = {name.casefold() for name in planned}
                present = {name.casefold() for name in present}
                writable = {name.casefold() for name in writable}
                columns = {name.casefold() for name in columns}
    else:
        with closing(connect_dm(target, switch_schema=False)) as connection, closing(connection.cursor()) as cursor:
            owner = location[-2]
            # ALL_OBJECTS can hide tables owned by another user. DBA_OBJECTS must
            # succeed for that case or the caller cannot certify an empty scope.
            owner_catalog = "dba" if require_complete_visibility else "all"
            catalog = "user_objects" if owner == dm_connection_params(target)["user"] else owner_catalog + "_objects"
            where = "" if catalog == "user_objects" else " and owner=?"
            cursor.execute("select object_name, object_type from " + catalog +
                           " where object_type in ('TABLE','VIEW','SYNONYM')" + where,
                           (owner,) if where else ())
            rows = cursor.fetchall()
            present = {name for name, _ in rows}
            writable = {name for name, kind in rows if kind == "TABLE"}
            col_catalog = "user_tab_columns" if not where else owner_catalog + "_tab_columns"
            columns = _relation_columns(cursor, col_catalog, "owner=? and " if where else "",
                                        (owner,) if where else (), relation_members, "?")
    return planned, present, writable, columns


def _require_mysql_catalog_visibility(cursor, database):
    # Table-level privileges can make a populated database appear empty to INFORMATION_SCHEMA.
    cursor.execute("SHOW GRANTS")
    grants = [row[0] for row in cursor.fetchall()]
    if any(re.match(r"GRANT .+ TO .+", grant, re.I) and " ON " not in grant.upper() for grant in grants):
        cursor.execute("SELECT ROLE_NAME, ROLE_HOST FROM information_schema.ENABLED_ROLES")
        roles = cursor.fetchall()
        if roles:
            quoted = lambda name: "`" + name.replace("`", "``") + "`"
            cursor.execute("SHOW GRANTS FOR CURRENT_USER USING " + ", ".join(
                quoted(name) + "@" + quoted(host) for name, host in roles))
            grants = [row[0] for row in cursor.fetchall()]
    global_access = False
    for grant in grants:
        match = re.match(r"GRANT (.+?) ON (.+?) TO ", grant, re.I)
        if not match:
            continue
        privileges, scope = match.groups()
        if not {"SELECT", "ALL PRIVILEGES"}.intersection(privileges.upper().split(", ")):
            continue
        if scope == "*.*":
            global_access = True
        elif scope == "`" + database.replace("`", "``") + "`.*" or scope == database + ".*":
            return
    if not global_access or any(grant.upper().startswith("REVOKE ") for grant in grants):
        raise PermissionError("无法确认此账号对目标库所有表的可见性，请使用具有库级 SELECT 权限的同步账号。")

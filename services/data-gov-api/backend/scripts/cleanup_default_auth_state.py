"""Clean dev auth data back to the built-in default users/RBAC state.

Default behavior is dry-run. Pass --apply to execute.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.database import _DEFAULT_PERMISSIONS  # noqa: E402


DEFAULT_USERS = ("admin", "expert", "modeler")
DEFAULT_ROLES = (
    "system_admin",
    "system_viewer",
    "project_admin",
    "project_member",
    "project_viewer",
    "domain_admin",
    "domain_viewer",
)
DEFAULT_DEPARTMENTS = ("root",)
DEFAULT_PERMISSION_CODES = tuple(permission["code"] for permission in _DEFAULT_PERMISSIONS)
DEFAULT_USER_PROFILES = {
    "admin": {
        "email": "admin@example.com",
        "full_name": "系统管理员",
        "is_superuser": True,
        "role_code": "system_admin",
    },
    "expert": {
        "email": "expert@example.com",
        "full_name": "实施专家",
        "is_superuser": False,
        "role_code": "system_admin",
    },
    "modeler": {
        "email": "modeler@example.com",
        "full_name": "领域建模师",
        "is_superuser": False,
        "role_code": "system_viewer",
    },
}


def _dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://", 1)


def _q(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


async def _fetch_fk_refs(conn: asyncpg.Connection, referenced_table: str) -> list[asyncpg.Record]:
    return await conn.fetch(
        """
        SELECT
          tc.table_name,
          kcu.column_name,
          c.is_nullable,
          rc.delete_rule
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.constraint_schema = kcu.constraint_schema
        JOIN information_schema.referential_constraints rc
          ON tc.constraint_name = rc.constraint_name
         AND tc.constraint_schema = rc.constraint_schema
        JOIN information_schema.constraint_column_usage ccu
          ON rc.unique_constraint_name = ccu.constraint_name
         AND rc.unique_constraint_schema = ccu.constraint_schema
        JOIN information_schema.columns c
          ON c.table_schema = kcu.table_schema
         AND c.table_name = kcu.table_name
         AND c.column_name = kcu.column_name
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_schema = 'public'
          AND ccu.table_schema = 'public'
          AND ccu.table_name = $1
          AND ccu.column_name = 'id'
        ORDER BY tc.table_name, kcu.column_name
        """,
        referenced_table,
    )


async def _count_refs(
    conn: asyncpg.Connection,
    refs: list[asyncpg.Record],
    ids: list[int],
) -> list[tuple[asyncpg.Record, int]]:
    result: list[tuple[asyncpg.Record, int]] = []
    for ref in refs:
        table = _q(ref["table_name"])
        column = _q(ref["column_name"])
        count = await conn.fetchval(f"SELECT count(*) FROM {table} WHERE {column} = ANY($1::int[])", ids)
        result.append((ref, int(count or 0)))
    return result


async def _repoint_or_null_user_refs(
    conn: asyncpg.Connection,
    refs: list[asyncpg.Record],
    extra_user_ids: list[int],
    admin_id: int,
) -> None:
    for ref in refs:
        table_name = ref["table_name"]
        column_name = ref["column_name"]
        table = _q(table_name)
        column = _q(column_name)
        if table_name == "users":
            continue
        if table_name in {"user_roles", "user_group_members", "project_members"} and column_name == "user_id":
            await conn.execute(f"DELETE FROM {table} WHERE {column} = ANY($1::int[])", extra_user_ids)
            continue
        if ref["is_nullable"] == "YES":
            await conn.execute(f"UPDATE {table} SET {column} = NULL WHERE {column} = ANY($1::int[])", extra_user_ids)
        else:
            await conn.execute(f"UPDATE {table} SET {column} = $1 WHERE {column} = ANY($2::int[])", admin_id, extra_user_ids)


async def _cleanup(apply: bool) -> None:
    conn = await asyncpg.connect(_dsn())
    try:
        default_users = await conn.fetch(
            "SELECT id, username FROM users WHERE username = ANY($1::text[]) ORDER BY id",
            list(DEFAULT_USERS),
        )
        default_user_map = {row["username"]: row["id"] for row in default_users}
        missing_users = [u for u in DEFAULT_USERS if u not in default_user_map]
        if missing_users:
            raise RuntimeError(f"缺少默认用户，先启动后端 seed 默认用户: {missing_users}")
        admin_id = int(default_user_map["admin"])
        root_department_id = await conn.fetchval("SELECT id FROM departments WHERE code = 'root'")

        extra_users = await conn.fetch(
            "SELECT id, username, email, full_name FROM users WHERE username <> ALL($1::text[]) ORDER BY id",
            list(DEFAULT_USERS),
        )
        extra_roles = await conn.fetch(
            "SELECT id, code, name FROM roles WHERE code <> ALL($1::text[]) ORDER BY id",
            list(DEFAULT_ROLES),
        )
        extra_departments = await conn.fetch(
            "SELECT id, code, name FROM departments WHERE code <> ALL($1::text[]) ORDER BY id",
            list(DEFAULT_DEPARTMENTS),
        )
        extra_permissions = await conn.fetch(
            "SELECT id, code, name FROM permissions WHERE code <> ALL($1::text[]) ORDER BY id",
            list(DEFAULT_PERMISSION_CODES),
        )
        user_groups = await conn.fetch("SELECT id, code, name FROM user_groups ORDER BY id")

        print(f"Database: {settings.DATABASE_URL}")
        print(f"Default users kept: {', '.join(DEFAULT_USERS)}")
        print(f"Extra users: {len(extra_users)}")
        for row in extra_users:
            print(f"  - user#{row['id']} {row['username']} {row['email'] or ''} {row['full_name'] or ''}")
        print(f"Extra roles: {len(extra_roles)}")
        for row in extra_roles:
            print(f"  - role#{row['id']} {row['code']} {row['name']}")
        print(f"Extra departments: {len(extra_departments)}")
        for row in extra_departments:
            print(f"  - department#{row['id']} {row['code']} {row['name']}")
        print(f"Extra permissions: {len(extra_permissions)}")
        for row in extra_permissions:
            print(f"  - permission#{row['id']} {row['code']} {row['name']}")
        print(f"User groups to remove: {len(user_groups)}")
        for row in user_groups:
            print(f"  - group#{row['id']} {row['code']} {row['name']}")

        extra_user_ids = [int(row["id"]) for row in extra_users]
        if extra_user_ids:
            refs = await _fetch_fk_refs(conn, "users")
            ref_counts = await _count_refs(conn, refs, extra_user_ids)
            print("Foreign-key references for extra users:")
            for ref, count in ref_counts:
                if count:
                    action = "DELETE rows" if ref["table_name"] in {"user_roles", "user_group_members", "project_members"} and ref["column_name"] == "user_id" else (
                        "SET NULL" if ref["is_nullable"] == "YES" else f"REPOINT to admin#{admin_id}"
                    )
                    print(f"  - {ref['table_name']}.{ref['column_name']}: {count} -> {action}")

        if not apply:
            print("Dry-run only. Re-run with --apply to execute cleanup.")
            return

        async with conn.transaction():
            if root_department_id is not None:
                for username, profile in DEFAULT_USER_PROFILES.items():
                    await conn.execute(
                        """
                        UPDATE users
                           SET email = $1,
                               full_name = $2,
                               department_id = $3,
                               status = 'active',
                               is_active = TRUE,
                               is_superuser = $4,
                               must_change_password = FALSE
                         WHERE username = $5
                        """,
                        profile["email"],
                        profile["full_name"],
                        int(root_department_id),
                        bool(profile["is_superuser"]),
                        username,
                    )

            if extra_user_ids:
                refs = await _fetch_fk_refs(conn, "users")
                await _repoint_or_null_user_refs(conn, refs, extra_user_ids, admin_id)

            await conn.execute("DELETE FROM user_group_members")
            await conn.execute("DELETE FROM user_groups")

            if extra_roles:
                role_ids = [int(row["id"]) for row in extra_roles]
                await conn.execute("DELETE FROM role_permissions WHERE role_id = ANY($1::int[])", role_ids)
                await conn.execute("DELETE FROM user_roles WHERE role_id = ANY($1::int[])", role_ids)
                await conn.execute("DELETE FROM roles WHERE id = ANY($1::int[])", role_ids)

            if extra_permissions:
                permission_ids = [int(row["id"]) for row in extra_permissions]
                await conn.execute("DELETE FROM role_permissions WHERE permission_id = ANY($1::int[])", permission_ids)
                await conn.execute("DELETE FROM permissions WHERE id = ANY($1::int[])", permission_ids)

            if extra_departments:
                department_ids = [int(row["id"]) for row in extra_departments]
                await conn.execute("UPDATE users SET department_id = NULL WHERE department_id = ANY($1::int[])", department_ids)
                await conn.execute("UPDATE departments SET parent_id = NULL WHERE parent_id = ANY($1::int[])", department_ids)
                await conn.execute("UPDATE departments SET leader_user_id = NULL WHERE leader_user_id = ANY($1::int[])", extra_user_ids or [-1])
                await conn.execute("DELETE FROM departments WHERE id = ANY($1::int[])", department_ids)

            if extra_user_ids:
                await conn.execute("DELETE FROM users WHERE id = ANY($1::int[])", extra_user_ids)

            role_ids_by_code = {
                row["code"]: int(row["id"])
                for row in await conn.fetch("SELECT id, code FROM roles WHERE code = ANY($1::text[])", list(DEFAULT_ROLES))
            }
            default_user_role_pairs: list[tuple[int, int]] = []
            for username, profile in DEFAULT_USER_PROFILES.items():
                role_id = role_ids_by_code.get(profile["role_code"])
                user_id = default_user_map.get(username)
                if role_id is None or user_id is None:
                    continue
                default_user_role_pairs.append((int(user_id), int(role_id)))
                await conn.execute(
                    """
                    INSERT INTO user_roles (user_id, role_id, scope_type, scope_id)
                    SELECT $1, $2, 'system', NULL
                    WHERE NOT EXISTS (
                        SELECT 1
                          FROM user_roles
                         WHERE user_id = $1
                           AND role_id = $2
                           AND scope_type = 'system'
                           AND scope_id IS NULL
                    )
                    """,
                    int(user_id),
                    int(role_id),
                )
            if default_user_role_pairs:
                keep_pairs = [
                    {"user_id": user_id, "role_id": role_id}
                    for user_id, role_id in default_user_role_pairs
                ]
                await conn.execute(
                    """
                    DELETE FROM user_roles ur
                    WHERE NOT (
                        ur.scope_type = 'system'
                        AND ur.scope_id IS NULL
                        AND EXISTS (
                            SELECT 1
                            FROM jsonb_to_recordset($1::jsonb) AS keep(user_id int, role_id int)
                            WHERE keep.user_id = ur.user_id
                              AND keep.role_id = ur.role_id
                        )
                    )
                    """,
                    __import__("json").dumps(keep_pairs),
                )

        users_after = await conn.fetchval("SELECT count(*) FROM users")
        roles_after = await conn.fetchval("SELECT count(*) FROM roles")
        departments_after = await conn.fetchval("SELECT count(*) FROM departments")
        groups_after = await conn.fetchval("SELECT count(*) FROM user_groups")
        permissions_after = await conn.fetchval("SELECT count(*) FROM permissions")
        print("Cleanup complete.")
        print(
            "Remaining "
            f"users={users_after}, roles={roles_after}, departments={departments_after}, "
            f"permissions={permissions_after}, user_groups={groups_after}"
        )
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="execute cleanup")
    args = parser.parse_args()
    asyncio.run(_cleanup(apply=args.apply))


if __name__ == "__main__":
    main()

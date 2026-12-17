"""达梦（DM8）目标插件：连接、驱动与连接测试。

真机实测结论（`dm8-verify:5236`，DM Database Server 64 V8，dmPython 2.5.38，2026-09-25）：
- `dmPython.paramstyle == "qmark"`：占位符是 `?`，传 `%s` 直接语法错；
- 驱动不接 `dbname`，落点由 **schema** 决定：连接后 `ALTER SESSION SET CURRENT_SCHEMA = "X"`；
- 标识符不加引号会被折叠成**大写**，因此 sink 里所有物理名一律双引号锁定（`DMSink._q`）；
- `dmPython` 是 manylinux wheel（自带 `dmpython.libs`/`dmssl`），容器里不需要装 DM 客户端。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse
import re

DEFAULT_PORT = 5236


def dm_connection_params(target: dict[str, Any]) -> dict[str, Any]:
    """把目标行翻译成 dmPython 连接参数 + 会话 schema。"""

    endpoint = str(target.get("endpoint") or "")
    parsed = urlparse(endpoint if "://" in endpoint else f"dm://{endpoint}")
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    auth = target.get("auth_config") if isinstance(target.get("auth_config"), dict) else {}
    merged = {**config, **auth}
    schema = str(merged.get("schema") or "").strip()
    return {
        "host": parsed.hostname or merged.get("host") or "127.0.0.1",
        "port": int(parsed.port or merged.get("port") or DEFAULT_PORT),
        "user": merged.get("username") or merged.get("user") or parsed.username or "",
        "password": merged.get("password") or merged.get("pwd") or parsed.password or "",
        "schema": schema,
    }


def _dm_error_code(error: BaseException) -> int | None:
    # dmPython 2.5.38 exposes a DmError object in args; its stable rendered
    # CODE is locale-independent (unlike English/Chinese message matching).
    matched = re.search(r"\[CODE:\s*(-?\d+)\]", str(error))
    return int(matched[1]) if matched else None


def _quoted_identifier(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def ensure_dm_schema(connection: Any, schema: str, user: str) -> None:
    """Select the requested schema; create it only on DM's missing-schema code.

    Switching an existing schema needs no SYSOBJECTS SELECT privilege. Access,
    connection and syntax errors must not be treated as an absent schema. A
    successful create is followed by the same explicit switch, never fallback.
    """

    if not schema:
        return
    cursor = connection.cursor()
    try:
        select_schema = f"alter session set current_schema = {_quoted_identifier(schema)}"
        try:
            cursor.execute(select_schema)
            return
        except Exception as exc:
            if _dm_error_code(exc) != -2103:
                raise RuntimeError(f"达梦模式 {schema} 切换失败，禁止回退到其他模式：{str(exc)[:200]}") from exc
        try:
            cursor.execute(f"create schema {_quoted_identifier(schema)} authorization {_quoted_identifier(user)}")
        except Exception as exc:
            raise RuntimeError(
                f"达梦模式 {schema} 不存在且创建失败（请确认账号 {user} 有建模式权限）：{str(exc)[:200]}"
            ) from exc
        try:
            cursor.execute(select_schema)
        except Exception as exc:
            raise RuntimeError(f"达梦模式 {schema} 创建后切换失败，禁止回退到其他模式：{str(exc)[:200]}") from exc
    finally:
        close = getattr(cursor, "close", None)
        if callable(close):
            close()


def connect_dm(target: dict[str, Any], *, auto_commit: bool = False, switch_schema: bool = True):
    """建立达梦连接。

    先以 autoCommit 建连并完成「建模式 + 切会话 schema」（DDL 不该挂在业务事务里），
    再按调用方要求切到最终 autoCommit 模式：sink 用 False（一批一提交），连接测试用 True。
    """

    import dmPython  # type: ignore

    params = dm_connection_params(target)
    if not params["user"]:
        raise RuntimeError("达梦目标缺少用户名")
    connect_kwargs = {
        "user": params["user"],
        "password": params["password"],
        "server": params["host"],
        "port": params["port"],
        "autoCommit": True,
    }
    # 2026-10-19：与主后端 DM 连接器同口径，显式固定客户端编码为 UTF-8，
    # 不依赖运行环境 locale（data-sync 容器/客户宿主机的 LANG 可能是 GBK/C）。
    # 写入中文数据时若 local_code 与库字符集不匹配，目标端会出现乱码或 `?`。
    local_code = getattr(dmPython, "PG_UTF8", None)
    if local_code is not None:
        connect_kwargs["local_code"] = int(local_code)
    connection = dmPython.connect(**connect_kwargs)
    try:
        if switch_schema and params["schema"]:
            ensure_dm_schema(connection, params["schema"], params["user"])
        if not auto_commit:
            connection.autoCommit = False
        return connection
    except Exception:
        try:
            connection.close()
        except Exception:  # noqa: BLE001
            pass
        raise


def test_dm_connection(target: dict[str, Any]) -> dict[str, Any]:
    """连接测试：连上、切到目标 schema、执行一次只读查询。"""

    params = dm_connection_params(target)
    connection = connect_dm(target, auto_commit=True)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("select 1 from dual")
            cursor.fetchall()
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()
        return {
            "status": "success",
            "target_type": "dm",
            "schema": params["schema"],
            "host": params["host"],
            "port": params["port"],
        }
    finally:
        connection.close()


__all__ = ["DEFAULT_PORT", "connect_dm", "dm_connection_params", "ensure_dm_schema", "test_dm_connection"]

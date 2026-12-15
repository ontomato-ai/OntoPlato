"""Small, explicit M3 HTTP transport used by target sinks."""

from __future__ import annotations

import base64
import asyncio
from typing import Any

import httpx

from ..http import http_endpoint_candidates
from .normalization import extract_namespace_name


class M3TransportError(RuntimeError):
    pass


def is_m3_already_exists_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(
        token in message
        for token in (
            "already exist",
            "already exists",
            "duplicate",
            "已存在",
            "已经存在",
        )
    )


def is_m3_drop_refused_error(exc: Exception) -> bool:
    """M3 拒绝执行删除语句（目标侧状态约束，非平台错误）。

    实测三种文案：``Class Has Data or Version Data, Can't Drop``（类有数据）、
    ``Has been refer by <class>, can't drop``（类仍被引用登记指向）、
    ``... can't drop``（其他删除拒绝）。这类拒绝属于**目标侧既有状态**，
    一个类/边删不掉不应让整跑失败，调用方应降级为结构跳过并解释原因。
    """
    message = str(exc).lower()
    return (
        "can't drop" in message
        or "cannot drop" in message
        or "has been refer" in message
        or "has data or version data" in message
    )


def is_m3_relation_not_exists_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return (
        ("relation" in message and ("not exist" in message or "does not exist" in message))
        or "关系不存在" in message
        or "关系类型不存在" in message
    )


def is_m3_nickname_not_exists_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return (
        ("nickname" in message and ("not exist" in message or "does not exist" in message))
        or "昵称不存在" in message
    )


def is_m3_relation_write_retryable_error(exc: Exception) -> bool:
    return is_m3_relation_not_exists_error(exc) or is_m3_nickname_not_exists_error(exc)


def _auth_header(target: dict[str, Any]) -> str:
    auth_config = target.get("auth_config") if isinstance(target.get("auth_config"), dict) else {}
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    merged = {**config, **auth_config}
    explicit = str(merged.get("authorization") or merged.get("auth_header") or "").strip()
    if explicit:
        return explicit if explicit.lower().startswith("basic ") else f"Basic {explicit}"
    company = str(merged.get("company") or "").strip()
    username = str(merged.get("username") or merged.get("user") or "").strip()
    password = str(merged.get("password") or merged.get("pwd") or "")
    if not company or not username:
        raise M3TransportError("M3 目标缺少 company 或 username")
    token = base64.b64encode(f"{company}.{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def schema_rows(payload, *, empty_children=False):
    for key in ("message", "data"):
        rows = payload.get(key)
        if isinstance(rows, list):
            return rows
    if empty_children and "message" in payload and payload["message"] is None and payload.get("data") is None:
        return []
    raise M3TransportError("M3 结构清单格式异常，无法确认目标已有结构。")


class M3Transport:
    def __init__(
        self,
        *,
        endpoint: str,
        auth_header: str,
        client: httpx.AsyncClient,
    ) -> None:
        value = str(endpoint or "").strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise M3TransportError("M3 endpoint 必须明确使用 http:// 或 https://")
        self.endpoint = value
        self.auth_header = auth_header
        self.client = client
        self.before_retry = None

    @classmethod
    async def connect(
        cls,
        target: dict[str, Any],
        *,
        timeout: float = 300.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> "M3Transport":
        endpoint_candidates = http_endpoint_candidates(str(target.get("endpoint") or ""))
        if not endpoint_candidates:
            raise M3TransportError(
                "M3 endpoint 格式不正确，请填写 http(s)://host:port 或 host:port"
            )
        auth_header = _auth_header(target)
        last_error: BaseException | None = None
        for endpoint in endpoint_candidates:
            client = httpx.AsyncClient(
                timeout=max(1.0, float(timeout)),
                verify=False,
                transport=transport,
            )
            instance = cls(endpoint=endpoint, auth_header=auth_header, client=client)
            try:
                response = await client.get(
                    f"{instance.endpoint}/mxobject/schema/class/list",
                    params={"id": "/"},
                    headers={"Authorization": auth_header},
                )
                payload = instance._decode(response, operation="连接检查")
                if payload.get("status") != "ok":
                    raise M3TransportError(f"M3 连接检查失败：{payload}")
                return instance
            except asyncio.CancelledError:
                await client.aclose()
                raise
            except Exception as exc:
                last_error = exc
                await client.aclose()
        if last_error is not None:
            raise last_error
        raise M3TransportError("M3 连接检查失败")

    async def fetch_class_fields(self, namespace: str) -> dict[str, set[str]]:
        fields, _ = await self.fetch_schema(namespace)
        return fields

    async def fetch_schema(self, namespace: str) -> tuple[dict[str, set[str]], set[str]]:
        """读取某个命名空间下各类已存在的字段名集合（用于结构漂移补列）。

        与结构预览的字段对比共用同一 ``/mxobject/schema/class/list`` 数据源，
        但只返回「类名 -> 已存在字段名」的最小事实，避免把预览/迁移逻辑耦合进
        数据写入路径。

        **读取失败必须上抛（2026-10-09）**：此前是 ``except Exception: return {}``，于是
        "读不到"被当成"目标端没有字段"，写入路径据此跳过补列，最后由 M3 以 ``field not exist``
        拒绝写入——**症状在写入、病因在读取**，2026-09-02 那次事故为此多耗了一轮排查。
        **只有根清单确认该命名空间确实不存在**（本次新建）时才返回空映射。

        另注：该 endpoint 在 ``connect()`` 里就是必需的连接检查，所以"某些 M3 部署不支持
        这个查询"这个旧理由在事实上不成立——不支持的话 transport 根本建不起来。
        """
        try:
            response = await self.client.get(
                f"{self.endpoint}/mxobject/schema/class/list",
                params={"id": f"/{namespace}"},
                headers={"Authorization": self.auth_header},
            )
            payload = self._decode(response, operation="读取类字段")
        except Exception as exc:
            if not await self._namespace_is_absent(namespace, cause=exc):
                raise
            # 命名空间还没在目标端创建：没有类，也就没有字段要补，如实返回空。
            return {}, set()
        rows = schema_rows(payload, empty_children=True)
        result: dict[str, set[str]] = {}
        for row in rows:
            if not isinstance(row, dict):
                raise M3TransportError("M3 类清单含无效记录。")
            class_path = str(row.get("name") or "").strip()
            class_name = class_path.rsplit("/", 1)[-1] if "/" in class_path else class_path
            if not class_name:
                raise M3TransportError("M3 类清单缺少类名。")
            fields = row.get("fieldsObj") or row.get("fields") or []
            if not isinstance(fields, list):
                raise M3TransportError(f"M3 类 {class_name} 的字段清单格式异常。")
            result[class_name] = {
                str(field.get("name") or "").strip()
                for field in fields
                if isinstance(field, dict) and str(field.get("name") or "").strip()
            }
        from .schema import extract_remote_m3_relation_names
        return result, extract_remote_m3_relation_names(rows)

    async def _namespace_is_absent(self, namespace: str, *, cause: BaseException) -> bool:
        """读取失败时，用根命名空间清单判定"确实不存在"还是"读取失败"。

        与结构路径（``app.main.fetch_remote_schema``）同口径：只有根清单**能证明**该
        命名空间不存在时才按空处理；根清单也读不到、或返回格式异常，就如实上抛，
        绝不把"读不到"降级成"没有"。
        """
        try:
            response = await self.client.get(
                f"{self.endpoint}/mxobject/schema/class/list",
                params={"id": "/"},
                headers={"Authorization": self.auth_header},
            )
            payload = self._decode(response, operation="读取命名空间清单")
            message = schema_rows(payload)
        except Exception as root_exc:
            raise M3TransportError(
                f"读取 M3 命名空间 {namespace} 的类字段失败，且无法通过根清单确认"
                f"该命名空间是否存在（原错误：{cause}；根清单错误：{root_exc}）"
            ) from root_exc
        names = {extract_namespace_name(item).lower() for item in message}
        names.discard("")
        return namespace.strip("/").lower() not in names

    async def execute(self, statement: str) -> dict[str, Any]:
        # M3 偶发连接重置（2026-10-22 真机：部分同步第一次报 Server disconnected，
        # 立即重试即成功）。对象/关系写入按身份幂等，重放已成功语句会返回 already exists；
        # 这里只对传输层错误做有限重试，业务错误不重试。
        attempts = 3
        response: httpx.Response | None = None
        for attempt in range(1, attempts + 1):
            if attempt > 1 and self.before_retry is not None:
                self.before_retry()
            try:
                response = await self.client.post(
                    f"{self.endpoint}/mxobject/mql",
                    headers={"Authorization": self.auth_header},
                    data={"mql": str(statement), "meta": "true"},
                )
                break
            except httpx.HTTPError as exc:
                if attempt >= attempts:
                    raise M3TransportError(
                        f"M3 请求失败（{type(exc).__name__}: {str(exc) or '无错误详情'}）"
                    ) from exc
                await asyncio.sleep(min(0.5 * (2 ** (attempt - 1)), 3.0))
        assert response is not None
        try:
            payload = self._decode(response, operation="执行 MQL")
        except M3TransportError as exc:
            # Replaying a successful checkpoint may encounter an existing
            # object or edge. Treat that response as an idempotent success,
            # including when M3 reports it with a non-200 HTTP status.
            if is_m3_already_exists_error(exc):
                return {
                    "status": "ok",
                    "idempotent": True,
                    "message": str(exc),
                }
            if response.status_code in {408, 429} or response.status_code >= 500 or response.is_success:
                exc.retryable = True
            raise
        if payload.get("status") != "ok":
            detail = str(payload.get("message") or payload.get("error") or payload)[:500]
            if not any(
                token in detail.lower()
                for token in ("already exist", "duplicate", "已存在", "已经存在")
            ):
                raise M3TransportError(f"M3 MQL 执行失败：{detail}")
            return {**payload, "idempotent": True}
        return payload

    async def close(self) -> None:
        await self.client.aclose()

    @staticmethod
    def _decode(response: httpx.Response, *, operation: str) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise M3TransportError(
                f"M3 {operation}返回非 JSON：HTTP {response.status_code}"
            ) from exc
        if not isinstance(payload, dict):
            raise M3TransportError(f"M3 {operation}返回格式错误")
        if response.status_code != 200:
            detail = str(payload.get("message") or payload.get("error") or payload)[:500]
            raise M3TransportError(f"M3 {operation}失败：HTTP {response.status_code} {detail}")
        return payload


__all__ = [
    "M3Transport",
    "M3TransportError",
    "is_m3_already_exists_error",
    "is_m3_drop_refused_error",
    "is_m3_nickname_not_exists_error",
    "is_m3_relation_not_exists_error",
    "is_m3_relation_write_retryable_error",
]

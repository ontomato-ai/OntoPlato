"""Control-plane client for operations owned by the data-sync plugin."""
from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


class DataSyncPluginError(RuntimeError):
    """Structured failure from the data-sync control plane."""

    def __init__(self, message: str, *, status_code: int | None, code: str | None, retryable: bool, detail: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.retryable = bool(retryable)
        self.detail = detail or {}


def _release_error(response: httpx.Response, body: Any) -> DataSyncPluginError:
    detail = body.get("detail") if isinstance(body, dict) else None
    message = body.get("message") if isinstance(body, dict) else None
    error = detail if isinstance(detail, dict) else {}
    text = (
        (detail if isinstance(detail, str) else None)
        or error.get("message")
        or message
        or str(body)
    )
    code = error.get("code") or (body.get("code") if isinstance(body, dict) else None)
    status = int(response.status_code)
    return DataSyncPluginError(
        str(text),
        status_code=status,
        code=str(code) if code is not None else None,
        retryable=status >= 500 or status in {408, 425, 429},
        detail={k: error[k] for k in ("required_action", "target_id", "release_candidate_id", "current_space", "schema", "target_type") if k in error},
    )


def _release_transport_error(exc: Exception) -> DataSyncPluginError:
    retryable = isinstance(exc, (httpx.TimeoutException, httpx.TransportError))
    return DataSyncPluginError(
        str(exc) or type(exc).__name__,
        status_code=None,
        code="transport_error",
        retryable=retryable,
    )


class DataSyncPluginClient:
    async def execution_package_request(self, method: str = 'GET', *, enabled=None, content=None, filename='script-dag.zip') -> dict:
        """同步扩展包仍由同步服务保存；主服务只代理管理员操作和内部凭据。"""
        kwargs = {}
        path = '/application/execution/package'
        if content is not None:
            path += '/upload'
            kwargs['files'] = {'file': (filename, content, 'application/zip')}
        if enabled is not None:
            kwargs['json'] = {'enabled': enabled}
        async with httpx.AsyncClient(timeout=30, transport=self.transport) as client:
            response = await client.request(method, self.base_url + path,
                headers={'X-Data-Sync-Token': self.service_token}, **kwargs)
        body = response.json()
        if response.status_code >= 400:
            raise ValueError(str(body.get('detail') or body.get('message') or '同步扩展插件操作失败'))
        return body.get('data') or {}

    def __init__(
        self,
        *,
        base_url: str | None = None,
        service_token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        configured = base_url or settings.DATA_SYNC_SERVICE_PUBLIC_BASE_URL
        self.base_url = f"{configured.rstrip('/')}/api/v1" if not configured.rstrip("/").endswith("/api/v1") else configured.rstrip("/")
        self.service_token = str(
            settings.DATA_SYNC_INTERNAL_TOKEN
            if service_token is None
            else service_token
        )
        self.transport = transport

    async def semantic_operation(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/analytics-semantics/{operation.strip('/')}"
        async with httpx.AsyncClient(timeout=120.0, transport=self.transport) as client:
            response = await client.post(url, json=payload, headers={"X-Data-Sync-Token": self.service_token})
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) and "data" in body else body
        return data if isinstance(data, dict) else {"result": data}

    async def execution_request(
        self,
        method: str,
        path: str,
        *,
        project_id: int | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Call data-sync execution control-plane APIs with internal auth.

        The browser never receives the internal token; AI tools go through this
        client and the data-sync service still enforces project scope.
        """

        query = dict(params or {})
        if project_id is not None:
            query["project_id"] = int(project_id)
        suffix = path if str(path).startswith("/") else f"/{path}"
        url = f"{self.base_url}/application/execution{suffix}"
        async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as client:
            response = await client.request(
                method,
                url,
                params=query,
                json=json_body,
                headers={"X-Data-Sync-Token": self.service_token},
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(
                f"数据同步执行服务返回非 JSON 响应: HTTP {response.status_code}"
            ) from exc
        if response.status_code >= 400 or body.get("success") is False:
            detail = body.get("detail") if isinstance(body, dict) else None
            message = body.get("message") if isinstance(body, dict) else None
            raise ValueError(str(message or detail or body))
        data = body.get("data") if isinstance(body, dict) and "data" in body else body
        return data if isinstance(data, dict) else {"result": data}

    async def plugin_context(self, project_id: int) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            response = await client.get(
                f"{self.base_url}/plugin/context/{int(project_id)}",
                headers={"X-Data-Sync-Token": self.service_token},
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(
                f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}"
            ) from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) and "data" in body else body
        return data if isinstance(data, dict) else {}

    async def lineage_snapshot(self, project_id: int, checksum: str) -> dict[str, Any]:
        """Read the immutable facts identified by the execution overview."""
        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            response = await client.get(
                f"{self.base_url}/application/lineage/snapshots/{checksum}",
                params={"project_id": project_id},
                headers={"X-Data-Sync-Token": self.service_token},
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise ValueError("数据同步血缘快照返回非 JSON 响应") from exc
        if not isinstance(body, dict):
            raise ValueError("数据同步血缘快照响应格式无效")
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data")
        if not isinstance(data, dict):
            raise ValueError("数据同步血缘快照缺少有效内容")
        return data

    async def validate_llm_structuring_samples(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/internal/llm-structuring/sample-validation"
        async with httpx.AsyncClient(timeout=300.0, transport=self.transport) as client:
            response = await client.post(
                url,
                json=payload,
                headers={"X-Data-Sync-Token": self.service_token},
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) and "data" in body else body
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ValueError("数据同步插件缺少 LLM 结构化样本结果")
        return data

    async def list_targets(self, *, project_id: int, include_namespace: bool = False,
                           namespace_id: int | None = None) -> dict[str, Any]:
        """Read public publication-target metadata for freshness checks."""

        async with httpx.AsyncClient(timeout=8.0, transport=self.transport) as client:
            response = await client.get(
                f"{self.base_url}/application/targets",
                headers={"X-Data-Sync-Token": self.service_token} if self.service_token else {},
                params={"project_id": int(project_id), **({"include_namespace": "true"} if include_namespace else {}),
                        **({"namespace_id": namespace_id} if namespace_id is not None else {})},
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) and "data" in body else body
        return data if isinstance(data, dict) else {"items": data if isinstance(data, list) else []}

    async def list_target_plugins(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=8.0, transport=self.transport) as client:
            response = await client.get(f"{self.base_url}/application/target-plugins")
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) and "data" in body else body
        return data if isinstance(data, dict) else {"items": data if isinstance(data, list) else []}

    async def upload_target_plugin(
        self,
        *,
        filename: str,
        content: bytes,
        expected_target_type: str | None = None,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=120.0, transport=self.transport) as client:
            response = await client.post(
                f"{self.base_url}/application/target-plugins/upload",
                files={"file": (filename, content, "application/zip")},
                data={"target_type": expected_target_type} if expected_target_type else None,
                headers={"X-Data-Sync-Token": self.service_token},
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    async def download_target_plugin_template(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            response = await client.get(
                f"{self.base_url}/application/target-plugins/template",
                headers={"X-Data-Sync-Token": self.service_token},
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    async def target_plugin_package_action(
        self,
        method: str,
        path: str,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=120.0, transport=self.transport) as client:
            response = await client.request(
                method,
                f"{self.base_url}{path}",
                headers={"X-Data-Sync-Token": self.service_token},
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    async def create_release_batch(
        self,
        *,
        project_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return await self._release_request(
            "POST",
            "/application/releases",
            project_id=project_id,
            payload=payload,
        )

    async def get_rebuild_target_scope(self, *, project_id: int, target_id: int, candidate_id: int,
                                       namespace_id: int | None = None, resolve_initialized: bool = False) -> dict[str, Any]:
        return await self._release_request(
            'GET', f'/application/targets/{int(target_id)}/rebuild-scope',
            project_id=project_id, payload={}, query={'release_candidate_id': int(candidate_id),
                **({'namespace_id': namespace_id} if namespace_id is not None else {}),
                **({'resolve_initialized': 'true'} if resolve_initialized else {})}, id_field='target_id',
        )

    async def start_target_initialization(self, *, project_id: int, source_target_id: int, candidate_id: int,
                                          namespace_id: int | None = None, resume_stopped: bool = False):
        import hashlib
        import json

        target_id = source_target_id
        try:
            destination = await self.get_rebuild_target_scope(project_id=project_id, target_id=target_id,
                                                             candidate_id=candidate_id, namespace_id=namespace_id,
                                                             resolve_initialized=True)
            target_id, namespace_id = destination["target_id"], destination.get("namespace_id") or namespace_id
        except DataSyncPluginError as exc:
            if exc.detail.get("required_action") != "prepare_rebuild_target":
                raise
            prepared = await self.prepare_rebuild_target(project_id=project_id, source_target_id=source_target_id,
                                                        candidate_id=candidate_id, namespace_id=namespace_id)
            target_id, namespace_id = int(prepared["target_id"]), prepared.get("namespace_id") or namespace_id
            destination = await self.get_rebuild_target_scope(project_id=project_id, target_id=target_id,
                candidate_id=candidate_id, namespace_id=namespace_id)
        fingerprint = destination["destination_fingerprint"]
        generation = destination["identity_generation"]
        key = hashlib.sha256(json.dumps([project_id, generation, fingerprint]).encode()).hexdigest()
        scope = {"release_candidate_id": candidate_id, "user_selected_release_candidate": True,
                 "identity_rebuild_request_key": key, "identity_rebuild_destination_fingerprint": fingerprint,
                 "identity_initialization_generation": generation}
        scope["namespace"] = destination["publish_namespace"]
        batch = await self.create_release_batch(project_id=project_id, payload={
            "name": f"目标初始化 · {target_id}", "source_type": "data_sync", "scope_type": "full",
            "scope_config": scope, "target_ids": [target_id], "namespace_id": namespace_id})
        batch_id = int(batch["id"])
        if batch.get("status") in {"draft", "queued", "pending"}:
            await self.run_release_batch(project_id=project_id, batch_id=batch_id)
        elif resume_stopped and batch.get("status") in {"failed", "cancelled", "paused"}:
            await self._release_request("POST", f"/application/releases/{batch_id}/resume",
                                        project_id=project_id, payload={})
        return {"batch_id": batch_id, "source_target_id": source_target_id, "target_id": target_id,
                "namespace_id": namespace_id, "namespace": destination["namespace"],
                "publish_namespace": destination["publish_namespace"], "generation": generation, "fingerprint": fingerprint}

    async def preflight_data_work(self, *, project_id: int, target_id: int, sync_mode: str, selected_classes: list[str]) -> dict[str, Any]:
        """Ask the same selected-target preflight as the data sync wizard for a fresh published plan."""
        return await self._release_request("POST", "/application/onn-sync-runs/preflight", project_id=project_id,
            query={"read_only_estimate": "true"},
            payload={"steps": ["data"], "run_mode": "selected", "sync_mode": sync_mode, "target_id": target_id,
                     "selected_classes": selected_classes, "include_related_classes": False,
                     "class_row_limits": {}, "issue_handling": {}}, id_field="target_id")

    async def prepare_rebuild_target(self, *, project_id: int, source_target_id: int, candidate_id: int,
                                     namespace_id: int | None = None) -> dict[str, Any]:
        return await self._release_request(
            'POST', f'/application/targets/{int(source_target_id)}/prepare-rebuild',
            project_id=project_id, payload={}, query={'release_candidate_id': int(candidate_id),
                **({'namespace_id': namespace_id} if namespace_id is not None else {})}, id_field='target_id',
        )

    async def run_release_batch(self, *, project_id: int, batch_id: int) -> dict[str, Any]:
        return await self._release_request(
            "POST",
            f"/application/releases/{int(batch_id)}/run",
            project_id=project_id,
            payload={},
        )

    async def read_identity_conflicts(self, *, project_id: int, batch_id: int | None, limit: int, offset: int) -> dict[str, Any]:
        path = (f"/application/releases/{int(batch_id)}/identity-conflicts" if batch_id is not None
                else "/application/identity-conflicts/latest")
        return await self._release_request("GET", path, project_id=project_id, payload={},
                                           query={"limit": limit, "offset": offset, "include_field_counts": True}, id_field="total")

    async def get_release_batch(self, *, project_id: int, batch_id: int) -> dict[str, Any]:
        """回读发布批次（派发器用它判断 ack 丢失后批次是否已到终态，避免无限重试）。"""

        return await self._release_request(
            "GET",
            f"/application/releases/{int(batch_id)}",
            project_id=project_id,
            payload={},
        )

    async def ensure_smartqa_domain(
        self,
        *,
        endpoint: str,
        auth_config: dict[str, Any],
        domain_name: str,
        admin_login_code: str,
        domain_desc: str = "",
    ) -> dict[str, Any]:
        """确保问数业务域存在（协议归数据同步插件；平台只决定「给谁建、叫什么」）。"""

        payload = {
            "endpoint": str(endpoint or "").strip(),
            "auth_config": dict(auth_config or {}),
            "domain_name": str(domain_name or "").strip(),
            "admin_login_code": str(admin_login_code or "").strip(),
            "domain_desc": str(domain_desc or "").strip(),
        }
        async with httpx.AsyncClient(timeout=60.0, transport=self.transport) as client:
            response = await client.post(
                f"{self.base_url}/application/smartqa/domains/ensure",
                json=payload,
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(
                f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}"
            ) from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ValueError("数据同步插件未返回业务域结果")
        return data

    async def create_target(
        self,
        *,
        project_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """在数据同步控制面创建发布目标（当前只用于「默认目标系统」补齐问数目标）。"""

        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            response = await client.post(
                f"{self.base_url}/application/targets",
                params={"project_id": int(project_id)},
                json=dict(payload or {}),
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(
                f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}"
            ) from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ValueError("数据同步插件未返回发布目标")
        return data

    async def list_active_release_batches(
        self,
        *,
        project_id: int,
        limit: int = 6,
        include_source_tables: bool = True,
    ) -> dict[str, Any]:
        """数据同步任务轻量摘要（状态计数 + 最近若干批次）。

        供主系统左栏「数据同步」行右侧的「同步任务」胶囊轮询（15s 一次）：
        同步列表按需读取当前阶段和计数，省略冻结计划里的来源表清单。
        """

        runtime_base = str(getattr(settings, "PLUGIN_RUNTIME_CONTEXT_BASE_URL", "") or "").rstrip("/")
        headers = {"X-Data-Sync-Token": self.service_token}
        if runtime_base:
            headers["x-plugin-runtime-context-url"] = (
                f"{runtime_base}/api/v1/plugins/runtime-context/"
                f"remote.data_sync_service/projects/{int(project_id)}"
            )
        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            response = await client.get(
                f"{self.base_url}/application/releases/active-summary",
                params={"project_id": int(project_id), "limit": max(int(limit), 1),
                        "include_source_tables": include_source_tables},
                headers=headers,
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ValueError(f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    async def _release_request(
        self,
        method: str,
        path: str,
        *,
        project_id: int,
        payload: dict[str, Any],
        query: dict[str, Any] | None = None,
        id_field: str = 'id',
    ) -> dict[str, Any]:
        runtime_base = str(getattr(settings, "PLUGIN_RUNTIME_CONTEXT_BASE_URL", "") or "").rstrip("/")
        headers = {"X-Data-Sync-Token": self.service_token}
        if runtime_base:
            headers["x-plugin-runtime-context-url"] = (
                f"{runtime_base}/api/v1/plugins/runtime-context/"
                f"remote.data_sync_service/projects/{int(project_id)}"
            )
        try:
            async with httpx.AsyncClient(timeout=120.0, transport=self.transport) as client:
                response = await client.request(
                    method,
                    f"{self.base_url}{path}",
                    params={**(query or {}), "project_id": int(project_id)},
                    json=payload,
                    headers=headers,
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise _release_transport_error(exc) from exc
        try:
            body = response.json()
        except Exception as exc:
            raise DataSyncPluginError(
                f"数据同步插件返回非 JSON 响应: HTTP {response.status_code}",
                status_code=response.status_code,
                code="invalid_response",
                retryable=response.status_code >= 500,
            ) from exc
        if response.status_code >= 400 or (isinstance(body, dict) and body.get("success") is False):
            raise _release_error(response, body)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict) or data.get(id_field) is None:
            raise ValueError(f"数据同步插件响应缺少 {id_field}")
        return data


data_sync_plugin_client = DataSyncPluginClient()

"""Unit tests for domain-scoped platform model runtime in fusion mode."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services import platform_model_runtime as pmr


class _FakeResponse:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body
        self.content = b"{}"
        self.text = str(body)

    def json(self):
        return self._body


class PlatformModelRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._env_backup = {
            key: os.environ.get(key)
            for key in (
                "AUTHORIZATION_PROVIDER",
                "PLATFORM_MODEL_RUNTIME_URL",
                "PLATFORM_MODEL_RUNTIME_TOKEN",
            )
        }
        os.environ["AUTHORIZATION_PROVIDER"] = "platform"
        os.environ["PLATFORM_MODEL_RUNTIME_URL"] = "http://agent-runtime:3001"
        os.environ["PLATFORM_MODEL_RUNTIME_TOKEN"] = "test-inference-token"

    def tearDown(self) -> None:
        for key, value in self._env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        pmr.set_current_platform_domain_id(None)

    async def test_mode_toggle_preserves_standalone_default(self) -> None:
        self.assertTrue(pmr.is_platform_model_mode())
        os.environ.pop("AUTHORIZATION_PROVIDER", None)
        self.assertFalse(pmr.is_platform_model_mode())

    async def test_status_distinguishes_runtime_unconfigured_configured_and_missing(self) -> None:
        os.environ.pop("PLATFORM_MODEL_RUNTIME_TOKEN", None)
        unconfigured = await pmr.fetch_domain_model_status("dom-1")
        self.assertEqual(unconfigured["status_reason"], "runtime_unconfigured")

        os.environ["PLATFORM_MODEL_RUNTIME_TOKEN"] = "test-inference-token"
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.get.side_effect = [
            _FakeResponse(
                200,
                {
                    "chat": {
                        "configured": True,
                        "model": "deepseek-flash",
                        "contextWindow": 128000,
                        "maxOutputTokens": 8192,
                    },
                    "embedding": {
                        "configured": True,
                        "model": "text-embedding-v4",
                        "dimensions": 1024,
                    },
                },
            ),
            _FakeResponse(
                200,
                {
                    "chat": {"configured": False},
                    "embedding": {"configured": False},
                },
            ),
        ]
        with patch.object(pmr.httpx, "AsyncClient", return_value=mock_client):
            configured = await pmr.fetch_domain_model_status("dom-1")
            missing = await pmr.fetch_domain_model_status("dom-2")

        self.assertEqual(configured["status_reason"], "configured")
        self.assertEqual(configured["chat"]["model"], "deepseek-flash")
        self.assertEqual(missing["status_reason"], "not_configured")

    async def test_build_domain_chat_config_points_to_verified_domain_endpoint(self) -> None:
        with patch.object(
            pmr,
            "fetch_domain_model_status",
            new=AsyncMock(
                return_value={
                    "status_reason": "configured",
                    "chat": {
                        "configured": True,
                        "model": "deepseek-v4",
                        "contextWindow": 64000,
                        "maxOutputTokens": 4096,
                    },
                    "embedding": {"configured": False},
                }
            ),
        ):
            cfg = await pmr.build_domain_chat_config("dom-a", scene="default")

        self.assertEqual(
            cfg["base_url"],
            "http://agent-runtime:3001/v1/model-inference/domains/dom-a/v1",
        )
        self.assertEqual(cfg["api_key"], "test-inference-token")
        self.assertEqual(cfg["model_name"], "deepseek-v4")
        self.assertEqual(cfg["provider"], "openai_compat")
        self.assertEqual(cfg["config"]["compatibility_profile"], "openai_compat")
        self.assertEqual(cfg["config"]["context_window_k"], 64)
        self.assertEqual(cfg["config"]["max_tokens"], 4096)

    async def test_build_domain_chat_config_fails_closed_when_unconfigured(self) -> None:
        with patch.object(
            pmr,
            "fetch_domain_model_status",
            new=AsyncMock(
                return_value={
                    "status_reason": "not_configured",
                    "chat": {"configured": False},
                    "embedding": {"configured": False},
                }
            ),
        ):
            with self.assertRaises(pmr.PlatformModelError) as ctx:
                await pmr.build_domain_chat_config("dom-empty")
        self.assertEqual(ctx.exception.code, "not_configured")

    async def test_resolve_verified_domain_id_rejects_cross_domain_project(self) -> None:
        user = SimpleNamespace(id=42, settings={pmr.PLATFORM_MODEL_MANAGE_SETTING_KEY: True})
        with (
            patch.object(pmr, "resolve_project_domain_id", new=AsyncMock(return_value="dom-b")),
            patch.object(pmr, "_user_identity_domain", new=AsyncMock(return_value="dom-a")),
        ):
            with self.assertRaises(pmr.ForbiddenException):
                await pmr.resolve_verified_domain_id(db=object(), project_id=9, user=user)

    async def test_resolve_verified_domain_id_rejects_missing_identity_and_context_mismatch(
        self,
    ) -> None:
        local_user = SimpleNamespace(id=7, settings={})
        with (
            patch.object(pmr, "resolve_project_domain_id", new=AsyncMock(return_value="dom-b")),
            patch.object(pmr, "_user_identity_domain", new=AsyncMock(return_value=None)),
        ):
            with self.assertRaises(pmr.ForbiddenException):
                await pmr.resolve_verified_domain_id(db=object(), project_id=9, user=local_user)

        with pmr.platform_domain_scope("dom-a"):
            with patch.object(
                pmr, "resolve_project_domain_id", new=AsyncMock(return_value="dom-b")
            ):
                with self.assertRaises(pmr.ForbiddenException):
                    await pmr.resolve_verified_domain_id(db=object(), project_id=9)

    async def test_embedding_cache_signature_keys_by_domain_and_model(self) -> None:
        from app.models.column_embedding_cache import resolve_embedding_signature

        self.assertEqual(resolve_embedding_signature(), "")
        with pmr.platform_domain_scope("dom-a", embedding_model="text-embedding-v3"):
            sig_a_v3 = resolve_embedding_signature()
        with pmr.platform_domain_scope("dom-a", embedding_model="text-embedding-v4"):
            sig_a_v4 = resolve_embedding_signature()
        with pmr.platform_domain_scope("dom-b", embedding_model="text-embedding-v4"):
            sig_b_v4 = resolve_embedding_signature()

        self.assertTrue(sig_a_v3)
        self.assertNotEqual(sig_a_v3, sig_a_v4)
        self.assertNotEqual(sig_a_v4, sig_b_v4)

    async def test_resolve_verified_domain_id_fails_closed_when_unresolved(self) -> None:
        with patch.object(pmr, "resolve_project_domain_id", new=AsyncMock(return_value=None)):
            with self.assertRaises(pmr.PlatformModelError) as ctx:
                await pmr.resolve_verified_domain_id(db=object(), project_id=9)
        self.assertEqual(ctx.exception.code, "domain_unresolved")

    async def test_embed_texts_for_domain_orders_vectors_and_maps_422(self) -> None:
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.post.side_effect = [
            _FakeResponse(
                200,
                {
                    "data": [
                        {"index": 1, "embedding": [0.4, 0.5]},
                        {"index": 0, "embedding": [0.1, 0.2]},
                    ]
                },
            ),
            _FakeResponse(
                422,
                {"error": {"code": "MODEL_NOT_CONFIGURED", "message": "missing embedding"}},
            ),
        ]
        with patch.object(pmr.httpx, "AsyncClient", return_value=mock_client):
            vectors = await pmr.embed_texts_for_domain("dom-a", ["first", "second"])
            self.assertEqual(vectors, [[0.1, 0.2], [0.4, 0.5]])

            with self.assertRaises(pmr.PlatformModelError) as ctx:
                await pmr.embed_texts_for_domain("dom-b", ["first"])
            self.assertEqual(ctx.exception.code, "not_configured")

    async def test_build_platform_model_payload_exposes_permission_and_disables_local_switch(
        self,
    ) -> None:
        with patch.object(
            pmr,
            "fetch_domain_model_status",
            new=AsyncMock(
                return_value={
                    "status_reason": "not_configured",
                    "chat": {"configured": False},
                    "embedding": {"configured": False},
                }
            ),
        ):
            admin_payload = await pmr.build_platform_model_payload(
                "dom-a",
                can_manage_models=True,
                conversation_id="conv-1",
            )
            member_payload = await pmr.build_platform_model_payload(
                "dom-a",
                can_manage_models=False,
            )

        self.assertTrue(admin_payload["platform_managed"])
        self.assertTrue(admin_payload["can_manage_platform_models"])
        self.assertFalse(admin_payload["can_switch"])
        self.assertFalse(admin_payload["can_promote"])
        self.assertEqual(admin_payload["conversation_id"], "conv-1")
        self.assertFalse(member_payload["can_manage_platform_models"])


if __name__ == "__main__":
    unittest.main()

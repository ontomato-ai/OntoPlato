"""Exercise reranking through the dedicated model gateway route."""

import json
import unittest
from unittest.mock import patch

import httpx

from leases import LeaseStore, Model
from server import DATA, app


class ModelGatewayRerankTest(unittest.IsolatedAsyncioTestCase):
    async def test_custom_openai_rerank_uses_configured_model_and_returns_scores(self):
        store = LeaseStore()
        lease = store.issue({"qwen3-rerank": Model(
            litellm_params={"model": "custom_openai/qwen3-rerank", "api_base": "https://rerank.example.com/v1",
                           "api_key": "test-key", "max_retries": 0, "timeout": 8},
            model_info={"mode": "rerank", "additional_request_parameters": {"top_n": 2}},
        )})
        upstream_requests = []

        async def upstream(request):
            upstream_requests.append(request)
            return httpx.Response(200, json={"results": [
                {"index": 1, "relevance_score": 0.91}, {"index": 0, "relevance_score": 0.12},
            ]})

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app(DATA, store)), base_url="http://gateway.test",
        ) as client:
            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
                response = await client.post("/v1/rerank", headers={"Authorization": f"Bearer {lease.token}"},
                    json={"model": "qwen3-rerank", "query": "值班", "documents": ["other", "relevant"]})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"results": [
            {"index": 1, "relevance_score": 0.91}, {"index": 0, "relevance_score": 0.12},
        ]})
        (request,) = upstream_requests
        self.assertEqual(str(request.url), "https://rerank.example.com/v1/rerank")
        self.assertEqual(request.headers["Authorization"], "Bearer test-key")
        self.assertEqual(json.loads(request.content), {
            "model": "qwen3-rerank", "query": "值班", "documents": ["other", "relevant"], "top_n": 2,
        })

    async def test_rerank_rejects_invalid_scores_and_duplicate_candidates(self):
        store = LeaseStore()
        lease = store.issue({"reranker": Model(
            litellm_params={"model": "custom_openai/reranker", "api_base": "https://rerank.example.com/v1", "api_key": "test-key"},
            model_info={"mode": "rerank"},
        )})
        invalid_results = [
            [{"index": 0, "relevance_score": "high"}],
            [{"index": 0, "relevance_score": 1.1}],
            [{"index": 0, "relevance_score": 0.8}, {"index": 0, "relevance_score": 0.4}],
        ]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(DATA, store)), base_url="http://gateway.test") as client:
            for results in invalid_results:
                async def upstream(_request):
                    return httpx.Response(200, json={"results": results})
                with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
                    response = await client.post("/v1/rerank", headers={"Authorization": f"Bearer {lease.token}"},
                        json={"model": "reranker", "query": "query", "documents": ["document"]})
                self.assertEqual(response.status_code, 502)

    async def test_rerank_rejects_chat_models_and_invalid_requests(self):
        store = LeaseStore()
        lease = store.issue({"chat": Model(litellm_params={"model": "openai/gpt"}, model_info={"mode": "chat"})})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(DATA, store)), base_url="http://gateway.test") as client:
            headers = {"Authorization": f"Bearer {lease.token}"}
            wrong_model = await client.post("/v1/rerank", headers=headers,
                json={"model": "chat", "query": "query", "documents": ["doc"]})
            invalid = await client.post("/v1/rerank", headers=headers,
                json={"model": "chat", "query": "", "documents": []})
        self.assertEqual(wrong_model.status_code, 400)
        self.assertEqual(invalid.status_code, 400)

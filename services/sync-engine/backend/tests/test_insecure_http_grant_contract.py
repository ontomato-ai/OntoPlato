"""数据面 API 源授权的「明文 HTTP」口径回归（2026-10-10，目标 ⑧ 真机缺陷）。

真机现象（项目 359，批次 5344）：明文 HTTP API 源在平台侧可以接入、探测、认证、建模、发布，
但同步期 100% 失败 —— `source access grant requires an HTTPS base URL`。
根因是**两侧口径不一致**：平台侧受 `API_SOURCE_ALLOW_INSECURE_HTTP` 控制（compose 也已把该 env
传给 data-sync 容器），而数据面 `SourceAccessGrant` **无条件**要求 https。

本文件锁住修好后的契约：
1. 开关关闭（默认）时行为不变 —— http 仍被拒（默认安全姿态不能被这次改动放宽）；
2. 开关打开时 http 放行，且 host 头按 http 默认端口 80 计算（非默认端口要带端口）；
3. https 路径不受影响。
"""

from __future__ import annotations

import pytest

from app.config import settings
from app.sources.http_api import SourceAccessGrant


def _payload(base_url: str) -> dict:
    return {
        "connector_key": "http_api",
        "provider_key": "mock_api",
        "provider_version": "2",
        "runtime_kind": "declarative_rest_json",
        "resource_id": "records",
        "expires_at": "2099-01-01T00:00:00Z",
        "base_url": base_url,
        "headers": {},
        "provider_config": {"resource_path": "/api/records"},
    }


def _grant(base_url: str) -> SourceAccessGrant:
    return SourceAccessGrant.from_payload(
        _payload(base_url),
        expected_connector="http_api",
        expected_provider="mock_api",
        expected_provider_version="2",
        expected_resource="records",
        allowed_hosts={"host.docker.internal"},
    )


def test_plain_http_grant_is_rejected_while_the_development_switch_is_off(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", False, raising=False)

    with pytest.raises(ValueError, match="HTTPS base URL"):
        _grant("http://host.docker.internal:18099")


def test_plain_http_grant_is_accepted_once_the_development_switch_is_on(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", True, raising=False)
    # 私网地址仍要求主机在私网白名单里（两道门互不替代，跟部署姿态一致）
    monkeypatch.setattr(settings, "API_SOURCE_PRIVATE_HOSTS", "host.docker.internal", raising=False)

    grant = _grant("http://host.docker.internal:18099")

    assert grant.base_url == "http://host.docker.internal:18099"
    # http 的默认端口是 80：非默认端口必须带在 Host 头里，否则请求会打到 80
    assert grant.host_header == "host.docker.internal:18099"
    assert grant.sni_hostname == "host.docker.internal"


def test_plain_http_grant_still_needs_the_private_host_allowlist(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", True, raising=False)
    monkeypatch.setattr(settings, "API_SOURCE_PRIVATE_HOSTS", "", raising=False)

    with pytest.raises(ValueError, match="private or local address"):
        _grant("http://host.docker.internal:18099")


def test_https_grant_keeps_the_original_host_header_rule(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", True, raising=False)

    grant = SourceAccessGrant.from_payload(
        _payload("https://93.184.216.34"),
        expected_connector="http_api",
        expected_provider="mock_api",
        expected_provider_version="2",
        expected_resource="records",
        allowed_hosts={"93.184.216.34"},
    )

    assert grant.host_header == "93.184.216.34"
    assert grant.sni_hostname == "93.184.216.34"


def test_unlisted_api_source_host_error_names_the_deployment_allowlist(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_ALLOW_INSECURE_HTTP", True, raising=False)

    with pytest.raises(ValueError, match="API_SOURCE_ALLOWED_HOSTS.*mingdao.uino.com|mingdao.uino.com.*API_SOURCE_ALLOWED_HOSTS"):
        SourceAccessGrant.from_payload(
            _payload("https://mingdao.uino.com/api"),
            expected_connector="http_api",
            expected_provider="mock_api",
            expected_provider_version="2",
            expected_resource="records",
            allowed_hosts={"other.example.com"},
        )

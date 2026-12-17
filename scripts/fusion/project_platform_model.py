#!/usr/bin/env python3
"""把平台已配置的模型投影到治理后端的模型配置里。

现场不需要知道 Base URL、模型名或 API Key：平台侧已经存了一份（密钥是封装过的），
本脚本用平台自己的运行令牌解封，再通过治理后端的模型接口写入"通用模型 + 轻量模型"
两条配置。重复执行是安全的：名字相同则以平台为准更新，不会产生重复条目。

依赖：宿主机上的 docker CLI（读取平台数据库与运行时令牌）、node（解封密钥）、
治理后端可访问。

用法：
  python3 scripts/fusion/project_platform_model.py \
    --platform-pg ontoplato-fusion-test-postgres-1 \
    --agent-runtime ontoplato-fusion-test-agent-runtime-1 \
    --governance-api http://127.0.0.1:18080 \
    --admin-user admin --admin-password "$GOVERNANCE_ADMIN_PASSWORD" \
    --env-file /path/to/fusion.env \
    --domain-id <平台域ID>

安全：密钥只在进程内存里使用，不打印、不落盘、不写日志。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

DEFAULT_NAME = "平台默认模型（自动投影）"
LIGHT_NAME = "平台轻量模型（自动投影）"
EMBEDDING_NAME = "平台向量模型（自动投影）"
DECRYPT_JS = """
const { createDecipheriv, createHash } = require('node:crypto');
const sealed = process.env.SEALED_MODEL_KEY, token = process.env.MODEL_RUNTIME_TOKEN;
const PREFIX = 'enc:v1:', IV = 12, TAG = 16;
const raw = Buffer.from(sealed.slice(PREFIX.length), 'base64url');
const key = createHash('sha256').update(token, 'utf8').digest();
const d = createDecipheriv('aes-256-gcm', key, raw.subarray(0, IV));
d.setAuthTag(raw.subarray(raw.length - TAG));
process.stdout.write(Buffer.concat([d.update(raw.subarray(IV, raw.length - TAG)), d.final()]).toString('utf8'));
"""


def run(cmd: list[str], env: dict | None = None) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **(env or {})})
    if result.returncode != 0:
        raise SystemExit(f"命令失败：{' '.join(cmd[:4])}…\n{result.stderr[:300]}")
    return result.stdout


def read_env_token(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("ONTOMATO_MODEL_RUNTIME_TOKEN="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    raise SystemExit(f"未能从 {path} 读到 ONTOMATO_MODEL_RUNTIME_TOKEN")


def discover_domains(args) -> list[str]:
    out = run([
        args.docker, "exec", args.platform_pg, "psql", "-w", "-U", args.pg_user, "-d", args.pg_db,
        "-At", "-c",
        "select domain_id from agent_runtime.model_settings "
        "where coalesce(settings->>'defaultModel', '') <> '' order by domain_id",
    ])
    return [line.strip() for line in out.splitlines() if line.strip()]


def discover_context_window_tokens(args) -> int:
    """平台上所有域声明的最大上下文窗口；平台目录是全局配置，取最大值避免低估。"""
    out = run([
        args.docker, "exec", args.platform_pg, "psql", "-w", "-U", args.pg_user, "-d", args.pg_db,
        "-At", "-c",
        "select coalesce(max((m.value->>'contextWindow')::bigint), 0) "
        "from agent_runtime.model_settings s, jsonb_each(coalesce(s.settings->'models','{}'::jsonb)) m "
        "where (m.value->>'contextWindow') ~ '^[0-9]+$'",
    ])
    try:
        return int(out.strip() or 0)
    except ValueError:
        return 0


def read_platform_settings(args) -> dict:
    out = run([
        args.docker, "exec", args.platform_pg, "psql", "-w", "-U", args.pg_user, "-d", args.pg_db,
        "-At", "-c",
        f"select settings::text from agent_runtime.model_settings where domain_id='{args.domain_id}'",
    ])
    raw = out.strip()
    if not raw:
        raise SystemExit(f"平台里没有域 {args.domain_id} 的模型设置")
    settings = json.loads(raw)
    models = settings.get("models") or {}
    default_id = settings.get("defaultModel")
    lightweight_id = settings.get("lightweightModel")
    embedding_id = settings.get("embeddingModel")
    if not default_id:
        raise SystemExit("平台没有设置默认模型")
    if default_id not in models:
        raise SystemExit(f"平台默认模型 {default_id} 不在模型清单里")
    connections = settings.get("connections") or {}
    resolved = []
    for model_id, model in models.items():
        connection = connections.get(model.get("connection"))
        if not connection or not connection.get("apiBase"):
            # 连接不完整的模型直接跳过：投影出去也调不通，只会给用户一个坏选项。
            continue
        resolved.append({"id": model_id, "model": model, "connection_id": model.get("connection"), "connection": connection})
    if not resolved:
        raise SystemExit("平台没有可用的模型连接")
    return {
        "models": resolved,
        "default_id": default_id,
        "lightweight_id": lightweight_id,
        "embedding_id": embedding_id,
        "connections": connections,
    }


def decrypt_key(args, sealed: str, token: str) -> str:
    out = subprocess.run(
        ["node", "-e", DECRYPT_JS], capture_output=True, text=True,
        env={**os.environ, "SEALED_MODEL_KEY": sealed, "MODEL_RUNTIME_TOKEN": token},
    )
    if out.returncode != 0:
        raise SystemExit(f"解封模型密钥失败：{out.stderr[:200]}")
    return out.stdout


def api(args, method: str, path: str, payload: dict | None, token: str | None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(args.governance_api + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raise SystemExit(f"治理后端拒绝 {method} {path}：{error.code} {error.read()[:200]!r}")
    except urllib.error.URLError as error:
        raise SystemExit(f"治理后端不可达：{error.reason}")


def login(args) -> str:
    body = urllib.parse.urlencode({"username": args.admin_user, "password": args.admin_password}).encode()
    request = urllib.request.Request(
        args.governance_api + "/api/v1/auth/login", data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read() or b"{}")
    token = payload.get("access_token") or (payload.get("data") or {}).get("access_token")
    if not token:
        raise SystemExit("治理后端登录失败")
    return token


def upsert(args, token: str, scene: str, name: str, base_url: str, model_name: str, api_key: str,
           *, make_default: bool = True) -> str:
    existing = api(args, "GET", "/api/v1/llm-configs", None, token)
    rows = existing if isinstance(existing, list) else (existing.get("data") or [])
    target = next((row for row in rows if row.get("name") == name), None)
    # context_window_k 是运行时判断“上下文超限”的权威字段，必须与 tokens 一致；
    # 之前固定写 32，导致 128k 的模型在 32k 就被判定超限。
    context_window_tokens = getattr(args, "context_window_tokens", 0) or int(
        os.environ.get("PLATFORM_MODEL_CONTEXT_TOKENS", "128000"))
    config = {
        "context_window_tokens": context_window_tokens,
        "context_window_k": max(8, context_window_tokens // 1000),
        "max_input_tokens": int(context_window_tokens * 0.9375),
        "timeout_seconds": 120,
    }
    body = {"name": name, "scene": scene, "base_url": base_url, "model_name": model_name,
            "api_key": api_key, "is_active": True, "make_default": make_default, "config": config}
    if target:
        api(args, "PUT", f"/api/v1/llm-configs/{target['id']}", body, token)
        return f"更新 {target['id']}"
    created = api(args, "POST", "/api/v1/llm-configs", body, token)
    return f"新建 {created.get('id')}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform-pg", required=True, help="平台 PostgreSQL 容器名")
    parser.add_argument("--agent-runtime", help="保留参数，当前未使用")
    parser.add_argument("--governance-api", default="http://127.0.0.1:18080")
    parser.add_argument("--admin-user", default="admin")
    parser.add_argument("--admin-password", default=os.environ.get("GOVERNANCE_ADMIN_PASSWORD", ""))
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--domain-id", help="留空则自动选择平台里已配置默认模型的首个域")
    parser.add_argument("--all-domains", action="store_true", help="投影所有已配置默认模型的域（全局配置，后者覆盖前者）")
    parser.add_argument("--pg-user", default="ontoplato")
    parser.add_argument("--pg-db", default="ontoplato")
    parser.add_argument("--docker", default=os.environ.get("DOCKER_BIN", "docker"))
    args = parser.parse_args()

    domains = discover_domains(args)
    if args.domain_id:
        domains = [args.domain_id]
    # 默认投影所有已配置的域：全局配置需要合并各域提供的模型（默认、轻量、向量）。
    elif not args.all_domains:
        domains = domains[:]
    if not domains:
        raise SystemExit("平台里没有已配置默认模型的域")
    if not args.admin_password:
        raise SystemExit("缺少治理管理员密码：传 --admin-password 或设置 GOVERNANCE_ADMIN_PASSWORD")
    token = read_env_token(args.env_file)
    access = login(args)
    args.context_window_tokens = discover_context_window_tokens(args) or int(
        os.environ.get("PLATFORM_MODEL_CONTEXT_TOKENS", "128000"))
    if len(domains) > 1:
        print(f"注意：治理侧模型配置是全局的，将按顺序投影 {len(domains)} 个域，最后一个生效")

    projected: list[str] = []
    default_model = None
    lightweight_model = None
    embedding_model = None
    default_credentials = None
    for domain in domains:
        args.domain_id = domain
        settings = read_platform_settings(args)
        key_cache: dict[str, str] = {}
        default_credentials = None
        for entry in settings["models"]:
            connection = entry["connection"]
            connection_id = str(entry.get("connection_id") or "")
            if connection_id not in key_cache:
                key_cache[connection_id] = decrypt_key(args, connection.get("apiKey") or "", token)
            api_key = key_cache[connection_id]
            base_url = str(connection.get("apiBase") or "").rstrip("/")
            model_name = entry["model"].get("model") or entry["model"].get("name")
            if not model_name:
                continue
            is_default = entry["id"] == settings["default_id"]
            is_lightweight = settings["lightweight_id"] == entry["id"]
            is_embedding = entry["id"] == settings.get("embedding_id") or str(entry["model"].get("type") or "").lower() == "embedding"
            if is_embedding:
                name, scene, make_default = EMBEDDING_NAME, "embedding", True
                embedding_model = (model_name, base_url)
            elif is_default:
                name, scene, make_default = DEFAULT_NAME, "default", True
                default_model = (model_name, base_url)
                default_credentials = (base_url, model_name, api_key)
            elif is_lightweight:
                name, scene, make_default = LIGHT_NAME, "lightweight", True
                lightweight_model = (model_name, base_url)
            else:
                name, scene, make_default = f"平台模型：{model_name}", "default", False
            result = upsert(args, access, scene, name, base_url, model_name, api_key, make_default=make_default)
            line = f"{name} ({model_name}) -> {result}"
            if line not in projected:
                projected.append(line)

    if default_model is None or default_credentials is None:
        raise SystemExit("平台默认模型没有可投影的连接")
    if lightweight_model is None:
        # 轻量模型未单独配置时，沿用默认模型（与平台口径一致），不能留下旧的轻量配置。
        base_url, model_name, api_key = default_credentials
        result = upsert(args, access, "lightweight", LIGHT_NAME, base_url, model_name, api_key, make_default=True)
        line = f"{LIGHT_NAME} ({model_name}) -> {result}"
        if line not in projected:
            projected.append(line)
        lightweight_model = default_model

    print(f"平台默认模型：{default_model[0]} @ {default_model[1]}")
    if embedding_model:
        print(f"平台向量模型：{embedding_model[0]} @ {embedding_model[1]}")
    for line in projected:
        print(line)
    return 0

if __name__ == "__main__":
    sys.exit(main())

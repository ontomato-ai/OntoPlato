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
    --admin-user admin --admin-password admin123 \
    --env-file /data/ontoplato-fusion-test/.env \
    --domain-id 641489841650000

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
    model_id = settings.get("defaultModel")
    if not model_id:
        raise SystemExit("平台没有设置默认模型")
    model = (settings.get("models") or {}).get(model_id)
    if not model:
        raise SystemExit(f"平台默认模型 {model_id} 不在模型清单里")
    connection = (settings.get("connections") or {}).get(model.get("connection"))
    if not connection or not connection.get("apiBase"):
        raise SystemExit("平台默认模型缺少连接配置")
    return {"model": model, "connection": connection}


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


def upsert(args, token: str, scene: str, name: str, base_url: str, model_name: str, api_key: str) -> str:
    existing = api(args, "GET", "/api/v1/llm-configs", None, token)
    rows = existing if isinstance(existing, list) else (existing.get("data") or [])
    target = next((row for row in rows if row.get("name") == name), None)
    config = {"context_window_tokens": 128000, "max_input_tokens": 120000, "timeout_seconds": 120}
    body = {"name": name, "scene": scene, "base_url": base_url, "model_name": model_name,
            "api_key": api_key, "is_active": True, "make_default": True, "config": config}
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
    parser.add_argument("--admin-password", default="admin123")
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--domain-id", required=True)
    parser.add_argument("--pg-user", default="ontoplato")
    parser.add_argument("--pg-db", default="ontoplato")
    parser.add_argument("--docker", default=os.environ.get("DOCKER_BIN", "docker"))
    args = parser.parse_args()

    token = read_env_token(args.env_file)
    settings = read_platform_settings(args)
    api_key = decrypt_key(args, settings["connection"]["apiKey"], token)
    base_url = settings["connection"]["apiBase"].rstrip("/")
    model_name = settings["model"].get("model") or settings["model"].get("name")
    if not model_name:
        raise SystemExit("平台模型缺少模型名")

    access = login(args)
    results = [
        upsert(args, access, "default", DEFAULT_NAME, base_url, model_name, api_key),
        upsert(args, access, "lightweight", LIGHT_NAME, base_url, model_name, api_key),
    ]
    print(f"平台模型：{model_name} @ {base_url}")
    print("通用模型：" + results[0])
    print("轻量模型：" + results[1])
    return 0


if __name__ == "__main__":
    sys.exit(main())

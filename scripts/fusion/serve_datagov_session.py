#!/usr/bin/env python3
"""Session bridge for the fused governance module.

The platform page holds the reader's session; the governance backend holds its
own users. This service turns one into the other without either side trusting
the browser's word:

1. the caller presents the platform token in the ``tk`` header;
2. the token is verified against the platform's own verify endpoint;
3. the verified identity is signed as an assertion (HMAC, shared secret);
4. the assertion is exchanged at the backend for a normal access token;
5. the token goes back to the caller, which hands it to the module frame.

Only the platform origin may call it, and the shared secret never leaves the
server side.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ASSERTION_TTL_SECONDS = 300
MAX_BODY_BYTES = 8 * 1024


def read_secret(path: Path | None) -> bytes:
    env = os.environ.get("PLATFORM_ASSERTION_SECRET", "").strip()
    if env:
        return env.encode("utf-8")
    if path and path.is_file():
        return path.read_text(encoding="utf-8").strip().encode("utf-8")
    raise SystemExit("no assertion secret: set PLATFORM_ASSERTION_SECRET or pass --secret-file")


def verify_platform_token(platform: str, token: str, timeout: float = 8.0) -> dict | None:
    # The gateway rejects a form-encoded body, so send an empty JSON object.
    request = urllib.request.Request(
        f"{platform}/api/auth/verify",
        data=b"{}",
        method="POST",
        headers={"tk": token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read() or b"{}")
    except (urllib.error.URLError, ValueError, OSError):
        return None
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return None
    data = payload.get("data")
    return data if isinstance(data, dict) else None


def sign_assertion(secret: bytes, claims: dict, ttl: int = ASSERTION_TTL_SECONDS) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    expires = str(int(time.time()) + ttl)
    signature = hmac.new(secret, f"{payload}.{expires}".encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{expires}.{signature}"


def exchange(backend: str, assertion: str, project_id: int | None = None, domain_id: str = "", timeout: float = 10.0) -> dict:
    payload = {"assertion": assertion}
    if project_id:
        payload["project_id"] = project_id
    if domain_id:
        payload["domain_id"] = domain_id
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{backend}/api/v1/platform/session",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


class Handler(BaseHTTPRequestHandler):
    server_version = "fusion-session/1"

    def log_message(self, *_args):
        pass

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", self.server.allow_origin)
        self.send_header("Access-Control-Allow-Headers", "tk, content-type")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Vary", "Origin")

    def reply(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.cors()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        if origin and origin != self.server.allow_origin:
            return self.reply(403, {"error": "origin_not_allowed"})
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        if urlsplit(self.path).path != "/session":
            return self.reply(404, {"error": "not_found"})
        origin = self.headers.get("Origin", "")
        if origin and origin != self.server.allow_origin:
            return self.reply(403, {"error": "origin_not_allowed"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            return self.reply(413, {"error": "payload_too_large"})
        request_body = {}
        if length:
            try:
                request_body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self.reply(400, {"error": "invalid_body"})
            if not isinstance(request_body, dict):
                return self.reply(400, {"error": "invalid_body"})
        token = (self.headers.get("tk") or "").strip()
        if not token:
            return self.reply(401, {"error": "missing_platform_token"})
        user = verify_platform_token(self.server.platform, token)
        if not user:
            return self.reply(401, {"error": "platform_token_rejected"})
        subject = str(user.get("userId") or user.get("id") or user.get("userName") or "").strip()
        if not subject:
            return self.reply(401, {"error": "platform_identity_incomplete"})
        claims = {
            "sub": subject,
            "login": str(user.get("userName") or user.get("loginCode") or ""),
            "name": str(user.get("displayName") or user.get("userName") or ""),
            # The platform reports domain roles; a domain administrator maps to the
            # backend administrator. Keep the check explicit rather than "any role".
            "platformAdmin": bool(
                user.get("superuser")
                or user.get("isSuperuser")
                or any(str(role).lower() in {"admin", "domain_admin", "domain-admin"} for role in (user.get("roles") or []))
            ),
            "domainId": str(user.get("domainId") or ""),
        }
        try:
            assertion = sign_assertion(self.server.secret, claims)
            project_id = request_body.get("projectId")
            project_id = int(project_id) if isinstance(project_id, (int, str)) and str(project_id).isdigit() else None
            session = exchange(self.server.backend, assertion, project_id, str(request_body.get("domainId") or ""))
        except (urllib.error.URLError, ValueError, OSError):
            return self.reply(502, {"error": "backend_unavailable"})
        access = session.get("access_token")
        if not access:
            return self.reply(502, {"error": "backend_refused", "detail": session})
        return self.reply(200, {
            "accessToken": access,
            "userId": session.get("user_id"),
            "username": session.get("username"),
            "roleCode": session.get("role_code"),
            "expiresIn": ASSERTION_TTL_SECONDS,
        })


class Server(ThreadingHTTPServer):
    daemon_threads = True
    disable_nagle_algorithm = True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=15977)
    parser.add_argument("--platform", default="http://127.0.0.1:3000")
    parser.add_argument("--backend", default="http://127.0.0.1:18083")
    parser.add_argument("--allow-origin", default="http://127.0.0.1:3000")
    parser.add_argument("--secret-file", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"https?://[A-Za-z0-9.:-]+", args.platform):
        parser.error("--platform must be a single origin")
    if not re.fullmatch(r"https?://[A-Za-z0-9.:-]+", args.backend):
        parser.error("--backend must be a single origin")
    server = Server((args.listen, args.port), Handler)
    server.platform = args.platform
    server.backend = args.backend
    server.allow_origin = args.allow_origin
    server.secret = read_secret(args.secret_file)
    print(f"session bridge on {args.listen}:{args.port} -> {args.backend} for {args.allow_origin}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Serve the fused Data Governance and Sync Engine single-page bundles.

Both UI bundles are built into the data-gov-api image and mounted under
``/apps/app-datagov-workbench/`` (with the sync bundle nested at ``/sync``).
Serving them from the governance backend keeps UI and API versions aligned
inside a single image while injecting the platform session handoff and iframe
readiness script into ``index.html`` on SPA requests.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

MOUNT_PATH = "/apps/app-datagov-workbench"
DEFAULT_UI_DIST = "/app/static/datagov-ui"
SHELL_CACHE_CONTROL = "no-cache, no-store"
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"

_SESSION_RE = re.compile(r"^[A-Za-z0-9._-]{20,4096}$")
_READY_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{8,128}$")

router = APIRouter(include_in_schema=False)


def governance_ui_dist() -> Path:
    return Path(os.environ.get("DATAGOV_UI_DIST") or DEFAULT_UI_DIST)


def _inject_before_head_close(html: str, snippet: str) -> str:
    if "</head>" in html:
        return html.replace("</head>", snippet + "</head>", 1)
    return snippet + html


def _render_spa_html(index_file: Path, request: Request) -> HTMLResponse:
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Not Found")

    html = index_file.read_text(encoding="utf-8")

    handed = request.query_params.get("datagovSession", "")
    if _SESSION_RE.match(handed):
        serialized = json.dumps(handed)
        script = (
            f"<script>try{{localStorage.setItem('accessToken',{serialized});"
            f"window.__DATAGOV_EMBED_CONTEXT__=Object.freeze("
            f"{{origin:location.origin,token:{serialized}}});}}catch(e){{}}</script>"
        )
        html = _inject_before_head_close(html, script)

    ready_token = request.query_params.get("datagovPreviewReady", "")
    if _READY_TOKEN_RE.match(ready_token):
        serialized_token = json.dumps(ready_token)
        ready_script = (
            "<script>(function(){"
            f"var token={serialized_token};"
            "if(!token||window.parent===window)return;"
            "var origin=location.origin;"
            "window.__DATAGOV_EMBED_CONTEXT__=Object.freeze({origin:origin,token:token});"
            "function post(){try{window.parent.postMessage({type:'datagov:workbench-ready',token:token},origin);}catch(e){}}"
            "var observer=new MutationObserver(check);"
            "function check(){var shell=document.querySelector('.project-shell');"
            "if(!shell||!shell.getClientRects().length)return;"
            "observer.disconnect();requestAnimationFrame(post);}"
            "observer.observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden']});"
            "check();setTimeout(post,8000);"
            "})();</script>"
        )
        html = _inject_before_head_close(html, ready_script)

    return HTMLResponse(
        content=html,
        headers={
            "Cache-Control": SHELL_CACHE_CONTROL,
            "X-Content-Type-Options": "nosniff",
        },
    )


def _serve_bundle(bundle_dir: Path, relative_path: str, request: Request) -> Response:
    base = bundle_dir.resolve()
    cleaned = relative_path.lstrip("/")

    if cleaned:
        candidate = (base / cleaned).resolve()
        if not candidate.is_relative_to(base):
            raise HTTPException(status_code=404, detail="Not Found")
        if candidate == base / "index.html":
            return _render_spa_html(candidate, request)
        if candidate.is_file():
            rel_posix = candidate.relative_to(base).as_posix()
            cache_control = (
                ASSET_CACHE_CONTROL
                if rel_posix.startswith("assets/")
                else SHELL_CACHE_CONTROL
            )
            return FileResponse(
                candidate,
                headers={
                    "Cache-Control": cache_control,
                    "X-Content-Type-Options": "nosniff",
                },
            )
        last_segment = cleaned.rsplit("/", 1)[-1]
        if "." in last_segment:
            raise HTTPException(status_code=404, detail="Not Found")

    return _render_spa_html(base / "index.html", request)


@router.get(f"{MOUNT_PATH}/sync")
@router.get(f"{MOUNT_PATH}/sync/{{rest:path}}")
async def serve_sync_ui(request: Request, rest: str = "") -> Response:
    return _serve_bundle(governance_ui_dist() / "sync", rest, request)


@router.get(MOUNT_PATH)
@router.get(f"{MOUNT_PATH}/{{rest:path}}")
async def serve_governance_ui(request: Request, rest: str = "") -> Response:
    return _serve_bundle(governance_ui_dist(), rest, request)

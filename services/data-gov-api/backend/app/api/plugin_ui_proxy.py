"""Remote plugin UI proxy endpoints."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import Response
from plugins.contracts import find_ui_proxy_plugin, plugin_ui_proxy_entry, remote_ui_base
from plugins.remote_url import remote_localhost_candidates

router = APIRouter(prefix="/plugins/remote-ui", tags=["插件 UI 代理"])

DIST_DIR = Path(__file__).resolve().parents[3] / "data-sync-service" / "frontend" / "dist"
INDEX_FILE = DIST_DIR / "index.html"


def _list_remote_plugins() -> list[dict]:
    try:
        from plugins.remote_service import remote_plugin_service
    except Exception:
        return []
    return remote_plugin_service.list_plugins()


def _resolve_plugin(plugin_name: str) -> Optional[dict]:
    return find_ui_proxy_plugin(_list_remote_plugins(), plugin_name)


def _resolve_remote_ui_base(plugin_name: str) -> Optional[str]:
    plugin = _resolve_plugin(plugin_name)
    if not plugin:
        return None
    return remote_ui_base(plugin) or None


def _proxy_dist_index_html(plugin_name: str, html: str) -> str:
    return _rewrite_remote_ui_text(plugin_name, html)


def _rewrite_remote_ui_text(plugin_name: str, content: str) -> str:
    proxy_entry = plugin_ui_proxy_entry(plugin_name).rstrip("/")
    legacy_proxy_entry = proxy_entry.removeprefix("/api/v1")
    content = content.replace(f'"{legacy_proxy_entry}/', f'"{proxy_entry}/')
    content = content.replace(f"'{legacy_proxy_entry}/", f"'{proxy_entry}/")
    content = content.replace(f"({legacy_proxy_entry}/", f"({proxy_entry}/")
    for root_path in ("/@vite/", "/src/", "/node_modules/"):
        content = content.replace(f'src="{root_path}', f'src="{proxy_entry}{root_path}')
        content = content.replace(f"src='{root_path}", f"src='{proxy_entry}{root_path}")
        content = content.replace(f'href="{root_path}', f'href="{proxy_entry}{root_path}')
        content = content.replace(f"href='{root_path}", f"href='{proxy_entry}{root_path}")
        content = content.replace(f'from "{root_path}', f'from "{proxy_entry}{root_path}')
        content = content.replace(f"from '{root_path}", f"from '{proxy_entry}{root_path}")
        content = content.replace(f'import "{root_path}', f'import "{proxy_entry}{root_path}')
        content = content.replace(f"import '{root_path}", f"import '{proxy_entry}{root_path}")
        content = content.replace(f'import("{root_path}', f'import("{proxy_entry}{root_path}')
        content = content.replace(f"import('{root_path}", f"import('{proxy_entry}{root_path}")
    content = content.replace('src="/assets/', f'src="{proxy_entry}/assets/')
    content = content.replace('href="/assets/', f'href="{proxy_entry}/assets/')
    content = content.replace('href="/vite.svg"', f'href="{proxy_entry}/vite.svg"')
    return content


@router.get("/{plugin_name}/ui", include_in_schema=False)
@router.get("/{plugin_name}/ui/", include_in_schema=False)
async def remote_ui_index(plugin_name: str):
    plugin = _resolve_plugin(plugin_name)
    if not plugin:
        return Response(status_code=404)
    remote_base = _resolve_remote_ui_base(plugin_name)
    for remote_candidate in remote_localhost_candidates(remote_base):
        proxied = await _proxy_remote_ui(remote_candidate, "", None, plugin_name)
        if proxied is not None:
            return proxied
    if not INDEX_FILE.exists():
        return Response(status_code=404)
    html = INDEX_FILE.read_text(encoding="utf-8")
    return Response(content=_proxy_dist_index_html(plugin_name, html), media_type="text/html")


@router.get("/{plugin_name}/ui/{path:path}", include_in_schema=False)
async def remote_ui_assets(plugin_name: str, path: str, request: Request):
    plugin = _resolve_plugin(plugin_name)
    if not plugin:
        return Response(status_code=404)
    remote_base = _resolve_remote_ui_base(plugin_name)
    for remote_candidate in remote_localhost_candidates(remote_base):
        proxied = await _proxy_remote_ui(remote_candidate, path, request, plugin_name)
        if proxied is not None:
            return proxied
    asset_path = DIST_DIR / path
    if asset_path.exists() and asset_path.is_file():
        return Response(content=asset_path.read_bytes(), media_type=_guess_media_type(path))
    if not Path(path).suffix and INDEX_FILE.exists():
        html = INDEX_FILE.read_text(encoding="utf-8")
        return Response(content=_proxy_dist_index_html(plugin_name, html), media_type="text/html")

    return Response(status_code=404)


async def _proxy_remote_ui(remote_base: str, path: str, request: Request | None, plugin_name: str) -> Response | None:
    if path == "@vite/client":
        return Response(content=_vite_client_noop(), media_type="application/javascript")

    legacy_proxy_entry = plugin_ui_proxy_entry(plugin_name).removeprefix("/api/v1").strip("/")
    if path:
        remote_path = f"{legacy_proxy_entry}/{path}".strip("/") if legacy_proxy_entry else path
        url = f"{remote_base.rstrip('/')}/{remote_path}".rstrip("/")
    else:
        url = f"{remote_base.rstrip('/')}/{legacy_proxy_entry}/"
    url = _append_raw_query(url, request)
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            upstream = await client.get(url)
    except httpx.RequestError:
        return None
    if path and (_should_try_plain_vite_asset_path(path, upstream)):
        fallback_url = f"{remote_base.rstrip('/')}/{path}".rstrip("/")
        fallback_url = _append_raw_query(fallback_url, request)
        try:
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                upstream = await client.get(fallback_url)
        except httpx.RequestError:
            return None

    excluded_headers = {"content-encoding", "transfer-encoding", "connection", "content-length"}
    headers = {k: v for k, v in upstream.headers.items() if k.lower() not in excluded_headers}
    content = upstream.content
    media_type = upstream.headers.get("content-type")
    if _should_rewrite_remote_ui_response(path, media_type):
        content = _rewrite_remote_ui_text(plugin_name, content.decode("utf-8")).encode("utf-8")
        if headers.get("etag"):
            headers.pop("etag", None)
            headers.pop("ETag", None)
        if headers.get("content-md5"):
            headers.pop("content-md5", None)
    return Response(content=content, status_code=upstream.status_code, headers=headers, media_type=upstream.headers.get("content-type"))


def _append_raw_query(url: str, request: Request | None) -> str:
    if request is None or not request.url.query:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{request.url.query}"


def _should_rewrite_remote_ui_response(path: str, media_type: str | None) -> bool:
    content_type = (media_type or "").lower()
    if "text/html" in content_type or "javascript" in content_type or "text/css" in content_type:
        return True
    suffix = Path(path).suffix.lower()
    return suffix in {"", ".html", ".js", ".mjs", ".css", ".vue", ".ts"}


def _looks_like_vite_fallback_for_asset(path: str, response: httpx.Response) -> bool:
    suffix = Path(path).suffix.lower()
    if suffix not in {".js", ".mjs", ".css", ".vue", ".ts"}:
        return False
    content_type = str(response.headers.get("content-type") or "").lower()
    if "text/html" not in content_type:
        return False
    return response.status_code == 200


def _should_try_plain_vite_asset_path(path: str, response: httpx.Response) -> bool:
    suffix = Path(path).suffix.lower()
    if suffix not in {".js", ".mjs", ".css", ".vue", ".ts"}:
        return False
    if response.status_code >= 400:
        return True
    return _looks_like_vite_fallback_for_asset(path, response)


def _vite_client_noop() -> str:
    return """
class HMRContext {
  constructor(ownerPath) {
    this.ownerPath = ownerPath
    this.data = {}
  }
  accept() {}
  acceptDeps() {}
  dispose() {}
  prune() {}
  decline() {}
  invalidate(message) {
    console.debug('[vite] HMR disabled for proxied remote plugin', this.ownerPath, message || '')
  }
  on() {}
  off() {}
  send() {}
}
function createHotContext(ownerPath) {
  return new HMRContext(ownerPath)
}
function updateStyle(id, content) {
  let style = document.querySelector(`style[data-vite-dev-id="${id}"]`)
  if (!style) {
    style = document.createElement('style')
    style.setAttribute('type', 'text/css')
    style.setAttribute('data-vite-dev-id', id)
    document.head.appendChild(style)
  }
  style.textContent = content
}
function removeStyle(id) {
  const style = document.querySelector(`style[data-vite-dev-id="${id}"]`)
  if (style) style.remove()
}
function injectQuery(url, queryToInject) {
  if (!queryToInject) return url
  const [path, hash = ''] = url.split('#')
  const separator = path.includes('?') ? '&' : '?'
  return `${path}${separator}${queryToInject}${hash ? `#${hash}` : ''}`
}
class ErrorOverlay extends HTMLElement {}
if (typeof customElements !== 'undefined' && !customElements.get('vite-error-overlay')) {
  customElements.define('vite-error-overlay', ErrorOverlay)
}
export { ErrorOverlay, createHotContext, injectQuery, removeStyle, updateStyle }
"""


def _guess_media_type(path: str) -> str | None:
    suffix = Path(path).suffix.lower()
    if suffix == ".js":
        return "application/javascript"
    if suffix == ".css":
        return "text/css"
    if suffix == ".svg":
        return "image/svg+xml"
    if suffix == ".png":
        return "image/png"
    if suffix == ".jpg" or suffix == ".jpeg":
        return "image/jpeg"
    if suffix == ".json":
        return "application/json"
    if suffix == ".html":
        return "text/html"
    return None

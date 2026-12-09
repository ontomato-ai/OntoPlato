#!/usr/bin/env python3
"""Serve a DataGov UI build for an isolated OntoPlato preview.

By default this process never connects to a business API: it serves captured
or built assets with a synthetic identity and rejects every write. With
``--api-origin`` it forwards ``/api/`` to an explicitly named backend on the same
browser origin, and the real sign-in applies instead of the fixture identity.
"""

import argparse
import gzip
import hashlib
import http.client
import json
import os
import mimetypes
import re
import shutil
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import urllib.parse
from urllib.parse import parse_qs, urlsplit

SYNC_PREFIX = '/api/v1/plugins/remote-ui/remote.data_sync_service/ui/'
SYNC_PAGES = {'', 'start', 'start/data', 'start/semantic', 'api-sources', 'runs', 'flows', 'tools', 'execution'}
WORKBENCH = '/project/1/workbench'
USER = {'id': 1, 'username': 'fusion-ui-fixture', 'is_superuser': True, 'token_version': 1}
PROJECT = {'id': 1, 'name': '治理测试域', 'status': 'active'}
BOOTSTRAP = b"""<script>localStorage.setItem('accessToken','fixture.'+btoa(JSON.stringify({exp:Math.floor(Date.now()/1000)+600}))+'.fixture');localStorage.setItem('userInfo',JSON.stringify({id:1,username:'fusion-ui-fixture',is_superuser:true}));</script>"""


def cache_file(cache, key):
    name = hashlib.sha256(key.encode()).hexdigest()
    meta = cache / (name + '.json')
    content = cache / name
    if not meta.is_file() or not content.is_file():
        return None
    cached_key, mime = json.loads(meta.read_text())
    if cached_key != key:
        return None
    return mime, content.read_bytes()


def fixture_data(path, sync_enabled):
    fixtures = {
        '/auth/me': USER,
        '/auth/permission-snapshot': {'user': USER, 'system': [], 'projects': []},
        '/projects/1': PROJECT,
        '/projects': {'items': [PROJECT], 'total': 1},
        '/license/status': {'enabled': False, 'licensed': True},
        '/plugins': {'plugins': []},
    }
    if sync_enabled:
        fixtures['/plugins']['plugins'].append({
            'name': 'remote.data_sync_service', 'display_name': '数据同步',
            'enabled': True, 'runtime_active': True,
            'frontend_entries': [{'type': 'project_menu', 'key': 'project-data-sync', 'label': '数据同步', 'entry_url': SYNC_PREFIX}],
        })
    return fixtures.get(path)


def sync_asset(root, route, prefix=None):
    if not root:
        return None
    # A hosted deployment may omit the trailing slash; accept both spellings.
    prefix = (prefix or SYNC_PREFIX)
    base = prefix.rstrip('/')
    if route == base:
        route = ''
    elif route.startswith(base + '/'):
        route = route[len(base):].lstrip('/')
    else:
        return None
    relative = 'index.html' if route in SYNC_PAGES or not route else route
    if not re.fullmatch(r'(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.[A-Za-z0-9]+', relative):
        return None
    path = (root / relative).resolve()
    if root not in path.parents or not path.is_file():
        return None
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    body = path.read_bytes()
    if relative == 'index.html':
        body = body.replace(b'</head>', b'<style>:root{--color-accent:#315fdb;--color-accent-hover:#254dbd;--color-accent-active:#1f419e;--color-accent-soft:#eff5ff;--color-accent-border:#c1d4fb}</style></head>', 1)
    return mime, body


class PreviewServer(ThreadingHTTPServer):
    disable_nagle_algorithm = True
    request_queue_size = 128


def dist_asset(dist, prefix, path):
    if not dist or not path.startswith(prefix):
        return None
    relative = path[len(prefix):]
    if relative in ('', WORKBENCH[1:], 'project/1/plugins/project-data-sync'):
        relative = 'index.html'
    # Only serve a Vite artifact or public asset in this directory. Never fall
    # back to HTML on a missing script/style, even for a deep application URL.
    if not re.fullmatch(r'(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+', relative):
        return None
    if any(segment.startswith('.') for segment in relative.split('/')):
        return None
    file = (dist / relative).resolve()
    if dist not in file.parents or not file.is_file():
        return None
    mime = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
    return mime, file


HOP_HEADERS = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
               'te', 'trailer', 'transfer-encoding', 'upgrade', 'host'}


def query_param(path, name):
    values = parse_qs(urlsplit(path).query).get(name) or []
    return values[0] if values else ""


def proxy_api(handler, origin):
    """Forward one API request to the real DataGov backend on the same origin.

    The preview origin stays the only browser origin, so the application keeps
    working without CORS changes; nothing is cached and no credentials are stored.
    """
    target = urlsplit(origin)
    body = None
    length = handler.headers.get('Content-Length')
    if length is not None and int(length) > 0:
        body = handler.rfile.read(int(length))
    headers = {k: v for k, v in handler.headers.items() if k.lower() not in HOP_HEADERS}
    connection = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=300)
    try:
        connection.request(handler.command, handler.path, body=body, headers=headers)
        response = connection.getresponse()
        raw_length = response.getheader('Content-Length')
        content_type = response.getheader('Content-Type') or ''

        handler.send_response(response.status, response.reason)
        for key, value in response.getheaders():
            if key.lower() not in HOP_HEADERS | {'content-length'}:
                handler.send_header(key, value)
        handler.send_header('X-Content-Type-Options', 'nosniff')
        if raw_length is not None:
            handler.send_header('Content-Length', raw_length)
            handler.end_headers()
            if handler.command != 'HEAD':
                while chunk := response.read(64 * 1024):
                    handler.wfile.write(chunk)
        else:
            handler.send_header('Transfer-Encoding', 'chunked')
            handler.end_headers()
            while chunk := response.read(1):
                handler.wfile.write(b'%x\r\n%s\r\n' % (len(chunk), chunk))
                handler.wfile.flush()
            handler.wfile.write(b'0\r\n\r\n')
    finally:
        connection.close()


class UpstreamSession:
    """Migration-only bridge: mint a real session for the embedded app.

    The three-pane UI still talks to its own backend, which needs a session that
    the platform user does not have. While pages are being moved onto platform
    reads, the test host signs in once with a service account and hands the
    token to the frame, so a platform user can actually open the module.
    Unset the credentials to disable it; this class then stays unused.
    """

    def __init__(self, origin, user=None, password=None):
        self.origin = origin
        self.user = user
        self.password = password
        self.token = None
        self.expires = 0.0

    @property
    def enabled(self):
        return bool(self.origin and self.user and self.password)

    def get(self):
        if not self.enabled:
            return None
        now = time.time()
        if self.token and now < self.expires:
            return self.token
        target = urlsplit(self.origin)
        body = urllib.parse.urlencode({'username': self.user, 'password': self.password}).encode()
        connection = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=15)
        try:
            connection.request('POST', '/api/v1/auth/login', body,
                               {'Content-Type': 'application/x-www-form-urlencoded'})
            response = connection.getresponse()
            if response.status != 200:
                return None
            token = json.loads(response.read()).get('access_token')
        except (OSError, ValueError):
            return None
        finally:
            connection.close()
        if not isinstance(token, str) or not token:
            return None
        self.token = token
        self.expires = now + 600
        return token


def serve(cache, sync_root, host, port, parent_origin, dist=None, prefix='/', api_origin=None, sync_prefix=SYNC_PREFIX, session=None, session_bridge=''):
    hashed = {}
    if dist:
        for file in (dist / 'assets').iterdir():
            if not file.is_file() or not re.search(r'-[\w-]{8}\.[\w]+$', file.name):
                continue
            mime = mimetypes.guess_type(file.name)[0] or ''
            hashed[file] = gzip.compress(file.read_bytes(), compresslevel=5, mtime=0) if mime in {'text/javascript', 'application/javascript', 'text/css', 'image/svg+xml'} else None

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        # Headers and body leave in two writes; without TCP_NODELAY each response
        # waits for a delayed ACK, which costs ~200ms per asset.
        disable_nagle_algorithm = True

        def log_message(self, *_):
            pass

        def send_headers(self, status, mime, size, *, immutable=False, vary=False, compressed=False):
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(size))
            self.send_header('Cache-Control', 'private, max-age=31536000, immutable' if immutable else 'no-store')
            if vary:
                self.send_header('Vary', 'Accept-Encoding')
            if compressed:
                self.send_header('Content-Encoding', 'gzip')
            self.send_header('X-Content-Type-Options', 'nosniff')
            if 'text/html' in mime:
                self.send_header('Content-Security-Policy', f"frame-ancestors 'self' {parent_origin}".strip())
            if self.close_connection:
                self.send_header('Connection', 'close')
            self.end_headers()

        def send_body(self, status, mime, body):
            self.send_headers(status, mime, len(body))
            if self.command != 'HEAD':
                self.wfile.write(body)

        def send_json(self, status, data):
            self.send_body(status, 'application/json; charset=utf-8', json.dumps(data).encode())

        def do_OPTIONS(self):
            # The host page exchanges its session cross-origin; answer the
            # preflight here so the bridge only sees the real request.
            if session_bridge and urlsplit(self.path).path == '/session':
                return proxy_api(self, session_bridge)
            self.send_response(204)
            self.send_header('Allow', 'GET, HEAD, POST, OPTIONS')
            self.send_header('Content-Length', '0')
            self.end_headers()
        def do_POST(self):
            if session_bridge and urlsplit(self.path).path == '/session':
                return proxy_api(self, session_bridge)
            if api_origin and urlsplit(self.path).path.startswith('/api/'):
                return proxy_api(self, api_origin)
            # Do not read unknown request bodies; close HTTP/1.1 before the next request.
            self.close_connection = True
            self.send_json(403, {'code': 403, 'message': '界面预览仅供查看'})

        do_PUT = do_PATCH = do_DELETE = do_POST

        def do_GET(self):
            route = self.path
            path = urlsplit(route).path
            if sync_root and (path == sync_prefix.rstrip('/') or path.startswith(sync_prefix)):
                result = sync_asset(sync_root, path, sync_prefix)
                return self.send_body(200, *result) if result else self.send_error(404)
            if session_bridge and path == '/session':
                return proxy_api(self, session_bridge)
            if api_origin and path.startswith('/api/'):
                return proxy_api(self, api_origin)
            if path.startswith('/api/v1/'):
                data = fixture_data(path.removeprefix('/api/v1'), sync_root is not None)
                if data is None:
                    return self.send_json(503, {'code': 503, 'message': '预览模式，业务接口待接入'})
                return self.send_json(200, {'code': 0, 'success': True, 'data': data})
            if dist:
                # Keep the existing isolated gallery panel URL during artifact cutover.
                if prefix != '/' and path in {'/', WORKBENCH}:
                    self.send_response(307)
                    query = urlsplit(route).query
                    self.send_header('Location', prefix.rstrip('/') + WORKBENCH + ('?' + query if query else ''))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                result = dist_asset(dist, prefix, path)
                if not result:
                    return self.send_error(404)
                mime, file = result
                if file.name == 'index.html':
                    return self.send_body(200, mime, self.preview_html(file.read_bytes(), path))
                compressed = hashed.get(file)
                accepts_gzip = re.search(r'(?:^|,)\s*gzip\s*(?:;\s*q\s*=\s*(?:1(?:\.0+)?|0\.\d*[1-9]\d*))?\s*(?:,|$)', self.headers.get('Accept-Encoding', ''), re.I)
                body = compressed if accepts_gzip else None
                self.send_headers(200, mime, len(body) if body is not None else file.stat().st_size,
                                  immutable=file in hashed, vary=compressed is not None, compressed=body is not None)
                if self.command != 'HEAD':
                    if body is not None:
                        return self.wfile.write(body)
                    with file.open('rb') as stream:
                        shutil.copyfileobj(stream, self.wfile, 64 * 1024)
                return
            result = cache_file(cache, route)
            if not result and path in {'/', WORKBENCH, '/project/1/plugins/project-data-sync'}:
                result = cache_file(cache, WORKBENCH)
            if not result:
                return self.send_error(404)
            mime, body = result
            if 'text/html' in mime:
                body = self.preview_html(body, path)
            self.send_body(200, mime, body)

        def preview_html(self, body, path):
            # With a live backend the real sign-in applies; a synthetic identity
            # would make every authorized request look like a fixture user.
            preamble = b'' if api_origin else BOOTSTRAP
            handed_over = query_param(self.path, 'datagovSession')
            if handed_over and re.fullmatch(r'[A-Za-z0-9._-]{20,4096}', handed_over):
                preamble += ("<script>try{localStorage.setItem('accessToken',"
                             f"{json.dumps(handed_over)})"
                             "}catch(e){}</script>").encode()
            elif os.environ.get('DATAGOV_PREVIEW_FALLBACK_AUTH') == '1' and api_origin and session is not None and session.enabled:
                # Migration bridge: without it the frame sits on its own sign-in page
                # and the panel never receives the ready handshake.
                token = session.get()
                if token:
                    preamble += ("<script>try{if(!localStorage.getItem('accessToken'))"
                                 f"localStorage.setItem('accessToken',{json.dumps(token)})"
                                 "}catch(e){}</script>").encode()
            if path == prefix:
                route = json.dumps(prefix.rstrip('/') + WORKBENCH)
                preamble = f"<script>history.replaceState(null,'',{route}+location.search+location.hash)</script>".encode() + preamble
            if parent_origin:
                # An iframe load event is earlier than the lazy workbench route. Report
                # only after the shell is laid out; never send identity or business data.
                ready = """<script>(()=>{
const token=new URLSearchParams(location.search).get('datagovPreviewReady');
if(!token||window.parent===window)return;
const origin=%s;
window.__DATAGOV_EMBED_CONTEXT__=Object.freeze({origin,token});
const observer=new MutationObserver(check);
function check(){const shell=document.querySelector('.project-shell');if(!shell||!shell.getClientRects().length)return;
observer.disconnect();requestAnimationFrame(()=>window.parent.postMessage({type:'datagov:workbench-ready',token},origin));}
observer.observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden']});check();
})();</script>""" % json.dumps(parent_origin)
                preamble += ready.encode()
            return body.replace(b'<head>', b'<head>' + preamble, 1)

        do_HEAD = do_GET

    with PreviewServer((host, port), Handler) as server:
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--cache-dir', type=Path)
    source.add_argument('--dist-dir', type=Path)
    parser.add_argument('--prefix', default='/')
    parser.add_argument('--sync-ui-dir', type=Path)
    parser.add_argument('--sync-ui-prefix', default=SYNC_PREFIX)
    parser.add_argument('--listen', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=15174)
    parser.add_argument('--parent-origin', default='')
    parser.add_argument('--api-origin', default='')
    parser.add_argument('--session-bridge', default='')
    args = parser.parse_args()
    if args.parent_origin and not re.fullmatch(r'https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?', args.parent_origin):
        parser.error('--parent-origin must be a single HTTP(S) origin')
    if not re.fullmatch(r'/(?:[A-Za-z0-9_-]+/)*', args.prefix) or args.prefix.startswith('/api/'):
        parser.error('--prefix must be an absolute non-API path ending in /')
    if args.cache_dir and (args.prefix != '/' or not cache_file(args.cache_dir, WORKBENCH)):
        parser.error('--cache-dir requires a root-mounted captured workbench')
    dist = args.dist_dir.resolve() if args.dist_dir else None
    if dist:
        try:
            info = json.loads((dist / 'build-info.json').read_text())
            if not dist_asset(dist, args.prefix, info['entry']) or not dist_asset(dist, args.prefix, args.prefix):
                raise ValueError('missing entry or index')
            if info['contract'] != 'frontend-build/v1':
                raise ValueError('incorrect contract')
        except (OSError, ValueError, KeyError, TypeError):
            parser.error('--dist-dir must contain a complete build matching --prefix')
    sync_root = args.sync_ui_dir.resolve() if args.sync_ui_dir else None
    if sync_root and not (sync_root / 'index.html').is_file():
        parser.error('--sync-ui-dir is missing index.html')
    sync_prefix = args.sync_ui_prefix
    if not re.fullmatch(r'/(?:[A-Za-z0-9_.-]+/)+', sync_prefix) or sync_prefix.startswith('/api/'):
        parser.error('--sync-ui-prefix must be an absolute path ending in / and outside /api/')
    api_origin = None
    if args.api_origin:
        if not re.fullmatch(r'https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?', args.api_origin):
            parser.error('--api-origin must be a single HTTP(S) origin without a path')
        if not dist:
            parser.error('--api-origin applies to a complete build, not a captured cache')
        api_origin = args.api_origin
    session = UpstreamSession(api_origin or '', os.environ.get('DATAGOV_PREVIEW_USER'), os.environ.get('DATAGOV_PREVIEW_PASSWORD'))
    if session.enabled:
        # Sign in once at start-up: otherwise the first reader's HTML request pays
        # the upstream login round trip before a single byte of the app is sent.
        session.get()
    serve(args.cache_dir, sync_root, args.listen, args.port, args.parent_origin, dist, args.prefix, api_origin, sync_prefix, session, args.session_bridge)


if __name__ == '__main__':
    main()



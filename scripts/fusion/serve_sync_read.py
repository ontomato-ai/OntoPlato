#!/usr/bin/env python3
"""Loopback-only pilot service; never publish this listener to browsers."""
import argparse
import json
import os
import re
import socketserver
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from sync_read_port import Refused, read_release, read_releases


def serve(port, settings, socket_path=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, status, body):
            encoded = json.dumps(body).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(encoded)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(encoded)

        def do_GET(self):
            try:
                url = urlsplit(self.path)
                match = re.fullmatch(r'/releases(?:/([1-9][0-9]{0,18}))?', url.path)
                if not match or url.scheme or url.netloc:
                    raise Refused(404)
                query = parse_qsl(url.query, keep_blank_values=True, max_num_fields=1)
                batch = match[1]
                if query and (batch or query[0][0] != 'page' or not re.fullmatch(r'[1-9][0-9]{0,2}', query[0][1])):
                    raise Refused(400)
                credentials = self.headers.get_all('tk') or []
                args = dict(settings, tk=credentials[0] if len(credentials) == 1 else None)
                result = read_release(**args, batch_id=int(batch)) if batch else read_releases(**args, page=int(query[0][1]) if query else 1)
                self.reply(200, {'data': result})
            except ValueError:
                self.reply(400, {'error': 'invalid_request'})
            except Refused as error:
                self.reply(error.status, {'error': {400: 'invalid_request', 401: 'authentication_required', 403: 'access_denied', 404: 'not_found'}.get(error.status, 'upstream_unavailable')})

        def reject_write(self):
            self.close_connection = True
            self.reply(405, {'error': 'read_only'})

        do_POST = do_PUT = do_PATCH = do_DELETE = reject_write

    if socket_path:
        class UnixHandler(Handler):
            def address_string(self):
                return 'local'

        # Refuse to unlink pre-existing paths. Give the container group access
        # via a dedicated shared directory and socket group, never a TCP port.
        if not socket_path.is_absolute() or socket_path.suffix != '.sock' or socket_path.exists() or socket_path.is_symlink():
            raise ValueError('Expected an unused absolute Unix socket path')
        with socketserver.UnixStreamServer(str(socket_path), UnixHandler) as server:
            os.chmod(socket_path, 0o660)
            server.serve_forever()
    else:
        with HTTPServer(('127.0.0.1', port), Handler) as server:
            server.serve_forever()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    listener = p.add_mutually_exclusive_group()
    listener.add_argument('--port', type=int, default=15177)
    listener.add_argument('--socket', type=Path)
    p.add_argument('--platform', default='http://127.0.0.1:3000')
    p.add_argument('--engine', required=True)
    p.add_argument('--projects', type=Path, required=True)
    p.add_argument('--engine-env', type=Path, required=True)
    args = p.parse_args()
    for origin in (args.platform, args.engine):
        if not re.fullmatch(r'https?://[0-9A-Za-z.-]+:[0-9]{1,5}', origin):
            p.error('expected an explicit service origin without credentials')
    tokens = [line.partition('=')[2] for line in args.engine_env.read_text().splitlines() if line.startswith('DATA_SYNC_INTERNAL_TOKEN=')]
    if len(tokens) != 1 or not tokens[0].strip():
        p.error('missing unambiguous internal token')
    projects = json.loads(args.projects.read_text())
    if not isinstance(projects, dict) or not projects or any(not d.isdecimal() or type(v) is not int or v < 1 for d, v in projects.items()) or len(set(projects.values())) != len(projects):
        p.error('expected unique explicit domain-to-project mapping')
    serve(args.port, dict(platform=args.platform, engine=args.engine, engine_token=tokens[0], projects=projects), args.socket)


if __name__ == '__main__':
    main()

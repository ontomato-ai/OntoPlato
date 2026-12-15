"""Private, supervised native SDK worker for the embedded Linux image.

No listening socket. The parent passes one endpoint of a socketpair so native
stdout/stderr can go to container logs without contaminating the protocol.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import socket
import struct
import subprocess
import sys
import threading

log = logging.getLogger(__name__)
MAX_FRAME = 2 * 1024 * 1024


def receive_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise EOFError("embedded SDK worker exited")
        data.extend(part)
    return bytes(data)


def receive(sock):
    (size,) = struct.unpack("!I", receive_exact(sock, 4))
    if not 0 < size <= MAX_FRAME:
        raise ValueError("invalid SDK message size")
    return json.loads(receive_exact(sock, size))


def send(sock, value):
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > MAX_FRAME:
        raise ValueError("SDK message exceeds limit")
    sock.sendall(struct.pack("!I", len(data)) + data)


class EmbeddedWorker:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.channel = None

    def stop(self):
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        if self.process is not None:
            process, self.process = self.process, None
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)

    def invoke(self, path, payload):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self.stop()
                self.channel, child = socket.socketpair()
                try:
                    self.process = subprocess.Popen(
                        [sys.executable, "-m", __name__, str(child.fileno())],
                        pass_fds=(child.fileno(),),
                        stdin=subprocess.DEVNULL,
                    )
                finally:
                    child.close()
                self.channel.settimeout(30)
            try:
                send(self.channel, [path, payload])
                reply = receive(self.channel)
                if reply.get("ok"):
                    return reply["result"]
                raise RuntimeError("embedded SDK operation failed")
            except (EOFError, OSError, ValueError):
                log.error(
                    "embedded_sdk_worker_unavailable operation=%s returncode=%s",
                    path.rsplit("/", 1)[-1],
                    self.process.poll(),
                )
                self.stop()
                raise  # Never replay a mutating license operation.


worker = EmbeddedWorker()
atexit.register(worker.stop)


def serve(fd):
    from .embedded import _invoke

    with socket.socket(fileno=fd) as sock:
        try:
            while True:
                path, payload = receive(sock)
                try:
                    result = _invoke(path, payload)
                except Exception:
                    send(sock, {"ok": False})
                else:
                    send(sock, {"ok": True, "result": result})
        except (EOFError, BrokenPipeError, ConnectionResetError):
            return


if __name__ == "__main__":
    try:
        serve(int(sys.argv[1]))
    finally:
        os._exit(0)  # Native scheduler threads can outlive the IPC endpoint.

"""Start local bridges and supervise the sandboxed process inside the PID namespace."""
import json
import os
import resource
import socket
import subprocess
import sys
import time


command = sys.argv[1:]
with os.fdopen(4) as config:
    spec = json.load(config)

environment = spec["env"]
relays = spec["relays"]
limits = spec["limits"]
pass_channel_fd = bool(spec["passChannelFd"])

for relay in relays:
    name = relay["name"]
    port = int(relay["port"])
    bridge = subprocess.Popen(
        ["/usr/bin/socat", f"TCP4-LISTEN:{port},bind=127.0.0.1,fork", f"UNIX-CONNECT:/relay/{name}.sock"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 5
    while True:
        if bridge.poll() is not None or time.monotonic() >= deadline:
            sys.exit(f"network bridge: {name} failed to listen on {port}")
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.01)


def apply_limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if limits.get("fileBytes") is not None:
        v = int(limits["fileBytes"])
        resource.setrlimit(resource.RLIMIT_FSIZE, (v, v))
    if limits.get("cpuSeconds") is not None:
        v = int(limits["cpuSeconds"])
        resource.setrlimit(resource.RLIMIT_CPU, (v, v))
    if limits.get("memoryBytes") is not None:
        v = int(limits["memoryBytes"])
        resource.setrlimit(resource.RLIMIT_AS, (v, v))


# Reap orphaned descendants as PID 1. Exiting PID 1 ends the whole namespace.
pass_fds = (3,) if pass_channel_fd else ()
engine = subprocess.Popen(command, env=environment, pass_fds=pass_fds, preexec_fn=apply_limits)
if pass_channel_fd:
    os.close(3)
while True:
    pid, status = os.wait()
    if pid == engine.pid:
        code = os.waitstatus_to_exitcode(status)
        os.write(5, str(code).encode("ascii"))
        sys.exit(code if code >= 0 else 128 - code)

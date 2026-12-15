import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { connect, createServer, Socket } from "node:net";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const [role, ...args] = process.argv.slice(2);
const node = process.execPath;
const script = fileURLToPath(import.meta.url);

if (role === "--supervise") {
  const [path, launch] = args;
  const ownStatus = await readFile("/proc/self/status", "utf8");
  const [supervisor, local] = ownStatus.match(/^NSpid:\s+(\d+)\s+(\d+)$/m).slice(1).map(Number);
  if (local !== 1) throw new Error("Fixture supervisor must be PID 1");
  const sentinel = spawn("python3", ["-c", [
    "import re, time",
    "print(re.search(r'^NSpid:\\s+(\\d+)', open('/proc/self/status').read(), re.M).group(1), flush=True)",
    "time.sleep(60)",
  ].join("\n")], { stdio: ["ignore", "pipe", "inherit"] });
  const [pid] = await once(sentinel.stdout, "data");
  await writeFile("namespace-pids", JSON.stringify({ supervisor, sentinel: Number(pid.toString().trim()) }));
  const channel = connect(path);
  await once(channel, "connect");
  const child = spawn(node, [launch], { stdio: [0, 1, 2, channel] });
  channel.destroy();
  const [code] = await once(child, "close");
  process.exit(code ?? 1);
} else {
  const directory = await mkdtemp("/tmp/dsh-namespace-");
  const path = join(directory, "bridge.sock");
  const pipe = new Socket({ fd: 3, readable: true, writable: true });
  // sudo closes inherited descriptors above stderr. Relay the private bytes
  // over a socket owned by this fixture and reopen FD 3 inside the namespace.
  const server = createServer(socket => { pipe.pipe(socket).pipe(pipe); });
  server.listen(path);
  await once(server, "listening");
  try {
    const child = spawn("sudo", [
      "-n", "--preserve-env=ONTO_DSH_CONFIG,ONTO_DSH_LEASE,HOME,TMPDIR",
      "unshare", "--pid", "--fork", "--kill-child=SIGKILL",
      "setpriv", "--reuid", String(process.getuid()), "--regid", String(process.getgid()), "--clear-groups",
      node, script, "--supervise", path, role,
    ], { stdio: ["inherit", "inherit", "inherit"] });
    const [code] = await once(child, "close");
    process.exitCode = code ?? 1;
  } finally {
    pipe.destroy();
    server.close();
    await rm(directory, { recursive: true });
  }
}

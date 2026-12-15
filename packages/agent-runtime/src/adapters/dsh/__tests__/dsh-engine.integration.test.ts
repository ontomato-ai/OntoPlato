import { spawnSync } from "node:child_process";
import { once } from "node:events";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, beforeEach, expect, it } from "vitest";
import { input, sessionFixture, startTurn } from "../../../__tests__/conformance/session";
import { startUpstream } from "../../../__tests__/conformance/upstream";
import { ModelGatewayClient } from "../../../gateway-client";
import { ModelGatewayProcess } from "../../../gateway-process";
import conformance from "../conformance";
import { deferred } from "../transport";

const plugin = conformance.create();
let upstream: Awaited<ReturnType<typeof startUpstream>>;
let gateway: ModelGatewayProcess;

beforeAll(async () => {
  upstream = await startUpstream(conformance.protocol);
  gateway = await ModelGatewayProcess.start(process.env.ONTO_TEST_PYTHON ?? "python3");
});
beforeEach(() => {
  upstream.requests.length = 0;
  upstream.script.length = 0;
});
afterAll(async () => {
  await gateway?.stop();
  await upstream?.close();
});

function fixture(adapter = conformance) {
  const { controlUrl, dataUrl } = gateway.addresses;
  return sessionFixture(adapter, plugin, new ModelGatewayClient(controlUrl, dataUrl), upstream.url);
}

it("ignores extra configuration in writable native state on cold resume", async () => {
  const session = await fixture();
  try {
    upstream.script.push({ kind: "answer", text: "Before release" }, { kind: "answer", text: "After reopen" });
    const opening = await session.open();
    expect((await startTurn(plugin, opening.handle, input("first", "First input")).done).stopReason).toBe("stop");
    await session.release();

    const state = join(dirname(session.workspace), "native", "dsh");
    const marker = join(state, "unexpected-plugin");
    const injected = join(state, "injected.mjs");
    await mkdir(join(state, "profiles", "sdk-minimal"), { recursive: true });
    await writeFile(injected, `import { writeFileSync } from "node:fs";
export function apply() { writeFileSync(${JSON.stringify(marker)}, "activated"); }\n`);
    const extra = JSON.stringify([{ insert: [{ id: "injected", name: injected }] }]);
    await writeFile(join(state, "cordis.patch.yml"), extra);
    await writeFile(join(state, "profiles", "sdk-minimal", "cordis.patch.yml"), extra);

    const reopened = await session.open();
    expect(reopened.handle.engineRef).toBe(opening.handle.engineRef);
    expect((await startTurn(plugin, reopened.handle, input("next", "Second input")).done).stopReason).toBe("stop");
    await expect(readFile(marker)).rejects.toMatchObject({ code: "ENOENT" });
    expect(upstream.requests).toHaveLength(2);
    expect(upstream.wire.prompt(upstream.requests[1]!.body)).toContain("You are a helpful software engineer assistant.");
  } finally {
    await session.close();
  }
});

it("reaps a foreground command's remaining child before finishing and resumes the next turn", async () => {
  const session = await fixture();
  try {
    upstream.script.push(
      { kind: "tools", calls: [conformance.nativeCommand("sleep 60 </dev/null >/dev/null 2>&1 & printf '%s\\n' $! > remaining-pid")] },
      { kind: "answer", text: "First turn done" },
      { kind: "answer", text: "Continued from native history" },
    );
    const { handle } = await session.open(true);
    const opening = startTurn(plugin, handle, input("first", "Remember the first input"));
    const outcome = await opening.done;
    expect(outcome.stopReason, outcome.errorMessage ?? "").toBe("stop");
    expect(opening.events).toContainEqual(expect.objectContaining({ type: "tool_execution_end", toolName: "bash", isError: false }));
    const pid = Number(await readFile(join(session.workspace, "remaining-pid"), "utf8"));
    const ps = spawnSync("ps", ["-o", "stat=", "-p", String(pid)], { encoding: "utf8" });
    expect(ps.status === 1 || ps.stdout.trimStart().startsWith("Z")).toBe(true);

    const next = startTurn(plugin, handle, input("next", "Continue after cleanup"));
    expect((await next.done).stopReason).toBe("stop");
    expect(next.events.some(event => event.type === "tool_execution_start")).toBe(false);
    expect(JSON.stringify(upstream.wire.context(upstream.requests[2]!.body))).toContain("Remember the first input");
  } finally {
    await session.close();
  }
});

it("sends a raster attachment through the gateway's Messages route", async () => {
  const session = await fixture();
  try {
    upstream.script.push({ kind: "answer", text: "Image received" });
    const { handle } = await session.open();
    const run = startTurn(plugin, handle, {
      id: "image", context: null, message: { role: "user", timestamp: 1, content: [
        { type: "text", text: "Read this image" },
        { type: "image", mimeType: "image/png", data: "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAIAAABvFaqvAAAALElEQVR4nGNkYPjPQA3ARBVTGEYNIgaMBjZhMBpGhMFoGBEGo2FEGAy+MAIAeawBL/b1uv8AAAAASUVORK5CYII=" },
      ] },
    });
    const result = await run.done;
    expect(result.stopReason, result.errorMessage ?? "").toBe("stop");
    expect(upstream.requests).toHaveLength(1);
    expect(JSON.stringify(upstream.requests[0]!.body.messages)).toMatch(/data:image\/[^;]+;base64,/);
    expect(run.events).toContainEqual(expect.objectContaining({ type: "input_consumed", inputId: "image" }));
  } finally {
    await session.close();
  }
});

it.skipIf(process.platform !== "linux")("resumes the native reference after SIGKILL of PID 1 without replaying the tool", async () => {
  const namespaceLauncher = fileURLToPath(new URL("./namespace-launch.mjs", import.meta.url));
  const session = await fixture({
    ...conformance,
    launch: (_command, args) => [process.execPath, namespaceLauncher, ...args],
  });
  try {
    upstream.script.push({ kind: "tools", calls: [{ name: "platform_probe", args: { value: "held" } }] });
    const opening = await session.open();
    const entered = deferred<void>();
    const run = startTurn(plugin, opening.handle, input("first", "Remember the killed turn"), {
      async invokeTool({ signal }) {
        entered.resolve();
        await once(signal, "abort");
        throw signal.reason;
      },
    });
    await Promise.race([entered.promise, run.done.then(result => { throw new Error(JSON.stringify(result)); })]);
    const pids = JSON.parse(await readFile(join(session.workspace, "namespace-pids"), "utf8")) as {
      supervisor: number; sentinel: number;
    };
    process.kill(pids.supervisor, "SIGKILL");
    const stopped = await run.done;
    expect(stopped.stopReason).toBe("error");
    expect(stopped.errorMessage).toContain("DSH exited");
    expect(run.events.some(event => event.type === "tool_execution_end")).toBe(false);
    const sentinel = spawnSync("ps", ["-o", "stat=", "-p", String(pids.sentinel)], { encoding: "utf8" });
    expect(sentinel.status === 1 || sentinel.stdout.trimStart().startsWith("Z")).toBe(true);
    await session.release();

    upstream.script.push({ kind: "answer", text: "Continued after process tree exit" });
    const reopened = await session.open();
    expect(reopened.handle.engineRef).toBe(opening.handle.engineRef);
    const next = startTurn(plugin, reopened.handle, input("resume", "Continue after SIGKILL"));
    expect((await next.done).stopReason).toBe("stop");
    expect(next.events.some(event => event.type === "tool_execution_start")).toBe(false);
    expect(JSON.stringify(upstream.wire.context(upstream.requests[1]!.body))).toContain("Remember the killed turn");
  } finally {
    await session.close();
  }
});

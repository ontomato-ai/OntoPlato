import { spawn } from "node:child_process";
import { once } from "node:events";
import { watch } from "node:fs";
import { readFile, readdir } from "node:fs/promises";
import { join } from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import type { HarnessTurnHost } from "../adapters/contract";
import type { TurnEvent } from "../engine-turn";
import { ModelGatewayClient } from "../gateway-client";
import { ModelGatewayProcess } from "../gateway-process";
import type { ConformanceAdapter } from "./conformance/adapter";
import { input, platformPrompt, providerKey, providerModel, sessionFixture, startTurn, text, tool } from "./conformance/session";
import { startUpstream } from "./conformance/upstream";

const adapters = (await readdir(new URL("../adapters/", import.meta.url), { withFileTypes: true }))
  .filter(entry => entry.isDirectory())
  .sort((a, b) => a.name.localeCompare(b.name));
const descriptions = await Promise.all(adapters.map(async entry => {
  const dir = new URL(`../adapters/${entry.name}/`, import.meta.url);
  const files = await readdir(dir);
  if (!files.includes("index.ts")) return;
  if (!files.includes("conformance.ts")) {
    throw new Error(`Adapter "${entry.name}" declares index.ts without conformance.ts`);
  }
  const mod = await import(`../adapters/${entry.name}/conformance.ts`) as { default?: ConformanceAdapter };
  if (!mod.default) {
    throw new Error(`Adapter ${entry.name}/conformance.ts must default-export a ConformanceAdapter`);
  }
  return mod.default;
}));

const answer = { kind: "answer", text: "The fixture answer" } as const;
const platformResult = (value: string) => ({
  isError: false,
  result: { content: [text(`Returned ${value}`)], details: {} },
});
const opening = input("opening", "Start the fixture turn");
const stepped = (events: TurnEvent[]) =>
  events.filter(event => event.type === "turn_start" || event.type === "turn_end").map(event => event.type);
const consumed = (events: TurnEvent[]) =>
  events.filter(event => event.type === "input_consumed").map(event => event.inputId);
const messages = (events: TurnEvent[]) =>
  events.filter(event => event.type === "message_end").map(event => event.message);
const assistant = (events: TurnEvent[]) => messages(events).filter(message => message.role === "assistant");

function expectAnswer(events: TurnEvent[], value: string = answer.text) {
  expect(assistant(events).at(-1)?.content).toContainEqual(text(value));
}

function heldTool() {
  let entered!: () => void;
  let release!: () => void;
  const running = new Promise<void>(resolve => { entered = resolve; });
  const gate = new Promise<void>(resolve => { release = resolve; });
  const invokeTool: HarnessTurnHost["invokeTool"] = async () => {
    entered();
    await gate;
    return platformResult("held");
  };
  return { running, release, invokeTool };
}

const requireAllAdapters = Boolean(process.env.CI && process.env.CI !== "false" && process.env.CI !== "0");
const activeDescriptions = descriptions.filter(adapter => adapter !== undefined);
if (activeDescriptions.length === 0) {
  throw new Error("No engine conformance adapters were discovered under packages/agent-runtime/src/adapters");
}

for (const adapter of activeDescriptions) {
  const plugin = adapter.create();
  if (!plugin && requireAllAdapters) {
    describe(`${adapter.name} engine conformance`, () => {
      it("provides a runnable engine binary in CI", () => {
        throw new Error(
          `Conformance adapter "${adapter.name}" did not provide an engine plugin in CI; install its binary via assembly.json and set its test environment variable`,
        );
      });
    });
    continue;
  }
  describe.skipIf(!plugin)(`${adapter.name} engine conformance`, () => {
    const limits = adapter.limitations ?? {};
    const wireName = adapter.platformToolName?.(tool.name) ?? tool.name;
    const call = (value: string) => ({ name: wireName, args: { value } });
    const nativeTools = adapter.nativeTools ?? plugin?.nativeTools ?? [];
    const exhausted = adapter.lengthContinuation?.exhausted;
    let upstream: Awaited<ReturnType<typeof startUpstream>>;
    let gateway: ModelGatewayProcess;
    let session: Awaited<ReturnType<typeof sessionFixture>>;

    beforeAll(async () => {
      for (const name of nativeTools) {
        expect(plugin!.nativeTools, "Declared fixture tool must belong to the engine").toContain(name);
      }
      upstream = await startUpstream(adapter.protocol);
      gateway = await ModelGatewayProcess.start(process.env.ONTO_TEST_PYTHON ?? "python3");
    });
    afterAll(async () => {
      await gateway?.stop();
      await upstream?.close();
    });
    beforeEach(async () => {
      upstream.requests.length = 0;
      upstream.script.length = 0;
      const { controlUrl, dataUrl } = gateway.addresses;
      session = await sessionFixture(adapter, plugin!, new ModelGatewayClient(controlUrl, dataUrl), upstream.url);
    });
    afterEach(async () => session.close());

    function checkRequests(engineTools = false) {
      expect(upstream.requests).toHaveLength(upstream.script.length);
      for (const { path, authorization, body } of upstream.requests) {
        // This key and the mapped model exist only in the lease's gateway-side entry.
        expect(path).toBe(upstream.wire.path);
        expect(authorization).toBe(`Bearer ${providerKey}`);
        expect(body.model).toBe(providerModel);
        expect(body.tools?.map(entry => entry.function?.name ?? entry.name).sort()).toEqual(
          [wireName, ...(engineTools ? nativeTools : [])].sort(),
        );
        const prompt = upstream.wire.prompt(body);
        expect(prompt).toContain(platformPrompt);
        expect(prompt).toMatch(adapter.nativeInstructions);
      }
    }

    const requestContext = (index: number) => JSON.stringify(upstream.wire.context(upstream.requests[index]!.body));
    const turn = (handle: Parameters<typeof startTurn>[1], value = opening, options?: Parameters<typeof startTurn>[3]) =>
      startTurn(plugin!, handle, value, options);
    async function stopped(target: ReturnType<typeof turn>, reason = "stop") {
      const result = await target.done;
      const toolSurface = upstream.requests.map(({ body }) => body.tools?.map(entry => entry.function?.name ?? entry.name));
      expect(result.stopReason, [result.errorMessage, ...session.stderr, JSON.stringify(toolSurface)].join("\n")).toBe(reason);
      return result;
    }

    it("answers through a single leased model call and acknowledges the opening input", async () => {
      upstream.script.push(answer);
      const { handle } = await session.open();
      const run = turn(handle);
      await stopped(run);
      expectAnswer(run.events);
      expect(stepped(run.events)).toEqual(["turn_start", "turn_end"]);
      expect(consumed(run.events)).toEqual([opening.id]);
      checkRequests();
    });

    function assertPlatformCalls(events: TurnEvent[], values: string[]) {
      const started = events.filter(event => event.type === "tool_execution_start");
      // Tools of one model call may run in parallel, so engines can report their starts in either order.
      expect(started.map(event => event.args.value).sort()).toEqual([...values].sort());
      for (const { toolCallId, args } of started) {
        const display = { kind: "other" };
        expect(assistant(events).flatMap(message => message.content)).toContainEqual(expect.objectContaining({
          type: "toolCall", id: toolCallId, name: tool.name, arguments: args, display,
        }));
        expect(events).toContainEqual(expect.objectContaining({
          type: "tool_execution_end", toolCallId, toolName: tool.name, display, isError: false,
        }));
        expect(messages(events)).toContainEqual(expect.objectContaining({
          role: "toolResult", toolCallId, toolName: tool.name, content: platformResult(String(args.value)).result.content,
        }));
      }
    }

    it.each([["a platform tool", ["first"]], ["multiple platform tools", ["first", "second"]]] as const)(
      "executes %s from one model call and returns their results",
      async (_label, values) => {
        upstream.script.push({ kind: "tools", calls: values.map(call) }, answer);
        const { handle } = await session.open();
        const run = turn(handle, opening, { invokeTool: async ({ args }) => platformResult(String(args.value)) });
        await stopped(run);
        expectAnswer(run.events);
        expect(consumed(run.events)).toEqual([opening.id]);
        assertPlatformCalls(run.events, [...values]);
        const steps = stepped(run.events);
        const expected = ["turn_start", "turn_end", "turn_start", "turn_end"];
        const possible = limits.modelCallBoundary && values.length > 1
          ? [expected, [...expected, "turn_start", "turn_end"]]
          : [expected];
        expect(possible, limits.modelCallBoundary).toContainEqual(steps);
        checkRequests();
        for (const value of values) expect(requestContext(1)).toContain(`Returned ${value}`);
      },
    );

    it("takes inputs during a tool or takes them in the next turn when steering is unavailable", async () => {
      upstream.script.push({ kind: "tools", calls: [call("held")] }, answer);
      const { handle } = await session.open();
      const held = heldTool();
      const run = turn(handle, opening, { invokeTool: held.invokeTool });
      const later = input("later", "Later input during the tool", "New host context");
      await Promise.race([held.running, stopped(run)]);
      const accepts = !limits.steering;
      try {
        if (accepts) expect(await run.steer(later)).toEqual({ accepted: true });
        else expect(handle.steer, limits.steering).toBeUndefined();
      } finally {
        held.release();
      }
      await stopped(run);
      if (accepts) {
        expect(consumed(run.events)).toEqual([opening.id, later.id]);
      } else {
        expect(consumed(run.events)).toEqual([opening.id]);
        expect(requestContext(1)).not.toContain(later.message.content);
        upstream.script.push(answer);
        const next = turn(handle, later);
        await stopped(next);
        expect(consumed(next.events)).toEqual([later.id]);
      }
      checkRequests();
      expect(requestContext(upstream.requests.length - 1)).toContain("New host context");
      expect(requestContext(upstream.requests.length - 1)).toContain("Later input during the tool");
    });

    it("interrupts a platform tool without reporting an authoritative result", async () => {
      upstream.script.push({ kind: "tools", calls: [call("cancel")] });
      const { handle, sandbox } = await session.open();
      let entered!: () => void;
      const running = new Promise<void>(resolve => { entered = resolve; });
      const run = turn(handle, opening, { async invokeTool({ signal }) {
        entered();
        await once(signal, "abort");
        throw signal.reason;
      } });
      await Promise.race([running, stopped(run, "aborted")]);
      if (limits.interruption) {
        expect(handle.interrupt, limits.interruption).toBeUndefined();
        await sandbox.stop();
      } else {
        await handle.interrupt!();
        await stopped(run, "aborted");
      }
      await run.done;
      expect(consumed(run.events)).toEqual([opening.id]);
      expect(run.events.filter(event => event.type === "tool_execution_start")).toMatchObject([
        { toolName: tool.name, display: { kind: "other" } },
      ]);
      expect(run.events.filter(event => event.type === "tool_execution_end")).toEqual([]);
      checkRequests();
    });

    it.skipIf(!adapter.nativeCommand)("interrupts a running native command and reports its display", async () => {
      const command = "echo $$ > fixture-pid && mv fixture-pid fixture-running && exec sleep 60";
      const native = adapter.nativeCommand!(command);
      upstream.script.push({ kind: "tools", calls: [native] });
      const { handle, sandbox } = await session.open(true);
      let markRunning!: () => void;
      const running = new Promise<void>(resolve => { markRunning = resolve; });
      const watcher = watch(session.workspace, (_event, filename) => {
        if (filename === "fixture-running") markRunning();
      });
      let toolStarted!: () => void;
      const reported = new Promise<void>(resolve => { toolStarted = resolve; });
      const run = turn(handle, opening, { onEvent(event) {
        if (event.type === "tool_execution_start") toolStarted();
      } });
      try {
        await Promise.race([Promise.all([running, reported]), stopped(run, "aborted")]);
      } finally {
        watcher.close();
      }
      if (limits.interruption) await sandbox.stop();
      else {
        await handle.interrupt!();
        await stopped(run, "aborted");
      }
      await run.done;
      expect(consumed(run.events)).toEqual([opening.id]);
      expect(run.events).toContainEqual(expect.objectContaining({
        type: "tool_execution_start", toolName: native.name,
        display: { kind: "command", command: expect.stringContaining(command) },
      }));
      expect(run.events.filter(event => event.type === "tool_execution_end")).toEqual([]);
      const pid = (await readFile(join(session.workspace, "fixture-running"), "utf8")).trim();
      const ps = spawn("ps", ["-o", "stat=", "-p", pid]);
      let status = "";
      ps.stdout.setEncoding("utf8").on("data", chunk => { status += chunk; });
      const [exit] = await once(ps, "close");
      expect(exit === 1 || status.trim().startsWith("Z")).toBe(true);
      checkRequests(true);
    });

    it("closes and resumes a native reference with the tool result in context and no execution replay", async () => {
      upstream.script.push({ kind: "tools", calls: [call("remember")] }, answer, answer);
      const first = await session.open();
      const initial = turn(first.handle, opening, { invokeTool: async () => platformResult("remember") });
      await stopped(initial);
      assertPlatformCalls(initial.events, ["remember"]);
      expect(consumed(initial.events)).toEqual([opening.id]);
      await session.release();
      const resumed = await session.open();
      expect(resumed.handle.engineRef).toBe(first.handle.engineRef);
      const next = turn(resumed.handle, input("resume", "Continue after reopening"));
      await stopped(next);
      expectAnswer(next.events);
      expect(consumed(next.events)).toEqual(["resume"]);
      expect(next.events.some(event => event.type === "tool_execution_start")).toBe(false);
      checkRequests();
      expect(requestContext(2)).toContain("Start the fixture turn");
      expect(requestContext(2)).toContain("Returned remember");
    });

    it("carries recorded history into a new native session without replaying tools", async () => {
      upstream.script.push(answer);
      const history = [
        input("history", "Historic user input").message,
        {
          role: "assistant", content: [
            text("Historic assistant output"),
            { type: "toolCall", id: "recorded_call", name: tool.name, arguments: { value: "history" }, display: { kind: "other" } },
          ], api: null, provider: null, model: null, origin: "runtime", timestamp: 2, usage: null, stopReason: "toolUse",
        },
        {
          role: "toolResult", toolCallId: "recorded_call", toolName: tool.name,
          timestamp: 3, isError: false, content: [text("Historic tool result")],
        },
      ] satisfies Parameters<typeof session.open>[1];
      const { handle, handoff } = await session.open(false, history);
      expect(plugin!.importsHistory).toBe(!limits.historyImport);
      if (limits.historyImport) expect(handoff).toContain("handed over as text");
      else expect(handoff).toBeUndefined();
      const run = turn(handle, opening, { context: handoff });
      await stopped(run);
      expectAnswer(run.events);
      expect(consumed(run.events)).toEqual([opening.id]);
      if (handoff) session.handoffTaken();
      expect(run.events.some(event => event.type === "tool_execution_start")).toBe(false);
      checkRequests();
      for (const value of ["Historic user input", "Historic assistant output", "Historic tool result"]) {
        expect(requestContext(0)).toContain(value);
      }
    });

    it("reports the length stop when the engine exposes it", async () => {
      const partial = "Truncated fixture output";
      upstream.script.push({ kind: "length", text: partial });
      if (adapter.lengthContinuation) upstream.script.push(answer);
      const { handle } = await session.open();
      const run = turn(handle);
      const result = await run.done;
      checkRequests();
      if (adapter.lengthContinuation) {
        expect(result.stopReason, result.errorMessage ?? undefined).toBe("stop");
        expectAnswer(run.events);
        expect(assistant(run.events).flatMap(message => message.content)).toContainEqual(text(partial));
        expect(requestContext(1)).toContain(opening.message.content);
      } else if (!limits.lengthStop) {
        expect(result.stopReason).toBe("length");
        expectAnswer(run.events, partial);
        expect(assistant(run.events).at(-1)?.stopReason).toBe("length");
      } else {
        expect(result.stopReason, limits.lengthStop).toMatch(/^(stop|error)$/);
        expect(assistant(run.events).flatMap(message => message.content), result.errorMessage ?? undefined)
          .toContainEqual(text(partial));
      }
      expect(consumed(run.events)).toEqual([opening.id]);
    });

    it.runIf(exhausted)("reports the engine error after exhausting length continuations", async () => {
      const { continuations, errorMessage } = exhausted!;
      upstream.script.push(...Array.from({ length: continuations + 1 }, (_, index) =>
        ({ kind: "length", text: `Truncated fixture output ${index + 1}` } as const)));
      const { handle } = await session.open();
      const run = turn(handle);
      expect((await stopped(run, "error")).errorMessage).toMatch(errorMessage);
      expect(consumed(run.events)).toEqual([opening.id]);
      checkRequests();
      for (let index = 1; index <= continuations; index++) {
        expect(requestContext(index)).toContain(opening.message.content);
      }
    });

    it("ends with a readable error when the upstream rejects a model call", async () => {
      const error = "The fixture upstream refused this request";
      upstream.script.push(...Array.from({ length: adapter.rejectedCallAttempts ?? 1 }, () =>
        ({ kind: "error", text: error } as const)));
      const { handle } = await session.open();
      const run = turn(handle);
      expect((await stopped(run, "error")).errorMessage).toContain(error);
      expect(consumed(run.events)).toEqual([opening.id]);
      checkRequests();
    });
  });
}

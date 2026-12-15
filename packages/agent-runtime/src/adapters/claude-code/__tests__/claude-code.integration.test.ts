import { once } from "node:events";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { ModelGatewayClient } from "../../../gateway-client";
import { ModelGatewayProcess } from "../../../gateway-process";
import { input, sessionFixture, startTurn, text, tool } from "../../../__tests__/conformance/session";
import { startUpstream } from "../../../__tests__/conformance/upstream";
import claude from "../conformance";

const plugin = claude.create();

describe.skipIf(!plugin)("Claude Code native session after cancellation", () => {
  let gateway: ModelGatewayProcess;

  beforeAll(async () => {
    gateway = await ModelGatewayProcess.start(process.env.ONTO_TEST_PYTHON ?? "python3");
  });

  afterAll(async () => gateway?.stop());

  it("resumes the same transcript after interrupting a platform tool", async () => {
    const upstream = await startUpstream(claude.protocol);
    const { controlUrl, dataUrl } = gateway.addresses;
    const session = await sessionFixture(claude, plugin!, new ModelGatewayClient(controlUrl, dataUrl), upstream.url);
    try {
      const toolName = claude.platformToolName(tool.name);
      upstream.script.push(
        { kind: "tools", calls: [{ name: toolName, args: { value: "hold" } }] },
        { kind: "answer", text: "Continued the interrupted conversation" },
      );
      const first = await session.open();
      let entered!: () => void;
      const running = new Promise<void>(resolve => { entered = resolve; });
      const run = startTurn(plugin!, first.handle, input("initial", "First input before cancellation"), {
        async invokeTool({ signal, onUpdate }) {
          onUpdate({ text: "Waiting for cancellation" });
          entered();
          await once(signal, "abort");
          throw signal.reason;
        },
      });
      await Promise.race([running, run.done.then(result => {
        throw new Error(result.errorMessage ?? `Turn ended with ${result.stopReason} before the tool began`);
      })]);
      await first.handle.interrupt!();
      expect((await run.done).stopReason).toBe("aborted");
      expect(run.events).toContainEqual(expect.objectContaining({
        type: "tool_execution_update", partialResult: { text: "Waiting for cancellation" },
      }));
      expect(run.events.some(event => event.type === "tool_execution_end")).toBe(false);
      await session.release();

      const resumed = await session.open();
      expect(resumed.handle.engineRef).toBe(first.handle.engineRef);
      const next = startTurn(plugin!, resumed.handle, input("resume", "Continue after cancellation"));
      expect((await next.done).stopReason).toBe("stop");
      expect(next.events).toContainEqual(expect.objectContaining({
        type: "message_end",
        message: expect.objectContaining({ content: [text("Continued the interrupted conversation")] }),
      }));
      expect(upstream.requests).toHaveLength(2);
      const context = JSON.stringify(upstream.wire.context(upstream.requests[1]!.body));
      expect(context).toContain("First input before cancellation");
      expect(context).toContain("Continue after cancellation");
    } finally {
      await session.close();
      await upstream.close();
    }
  });
});

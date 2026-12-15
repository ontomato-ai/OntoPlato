import { once } from "node:events";
import { afterAll, beforeAll, expect, it } from "vitest";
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
afterAll(async () => {
  await gateway?.stop();
  await upstream?.close();
});

it("resumes the same native session after cancelling a platform tool", async () => {
  const { controlUrl, dataUrl } = gateway.addresses;
  const session = await sessionFixture(conformance, plugin, new ModelGatewayClient(controlUrl, dataUrl), upstream.url);
  try {
    upstream.script.push({ kind: "tools", calls: [{ name: "platform_probe", args: { value: "held" } }] });
    const opening = await session.open();
    const entered = deferred<void>();
    const run = startTurn(plugin, opening.handle, input("opening", "Remember the first input"), {
      async invokeTool({ signal }) {
        entered.resolve();
        await once(signal, "abort");
        throw signal.reason;
      },
    });
    await Promise.race([entered.promise, run.done.then(result => { throw new Error(JSON.stringify(result)); })]);
    await opening.sandbox.stop();
    expect((await run.done).stopReason).toBe("aborted");
    expect(run.events.some(event => event.type === "tool_execution_end")).toBe(false);
    await session.release();

    upstream.script.push({ kind: "answer", text: "Continued after cancellation" });
    const reopened = await session.open();
    expect(reopened.handle.engineRef).toBe(opening.handle.engineRef);
    const next = startTurn(plugin, reopened.handle, input("resume", "Continue after cancellation"));
    expect((await next.done).stopReason).toBe("stop");
    expect(next.events.some(event => event.type === "tool_execution_start")).toBe(false);
    expect(JSON.stringify(upstream.wire.context(upstream.requests[1]!.body))).toContain("Remember the first input");
  } finally {
    await session.close();
  }
});

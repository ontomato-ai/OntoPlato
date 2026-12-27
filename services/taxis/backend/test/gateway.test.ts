import { it, expect } from "vitest";
import { once } from "node:events";
import { createServer } from "node:http";
import { httpAdapters, type Job } from "../src/worker.js";

it("correlates a submitted job and its async receipt over the gateway wire protocol", async () => {
  const token = crypto.randomUUID();
  const key = crypto.randomUUID();
  const observed: { method: string | undefined; key: string | undefined; url: string | undefined }[] = [];
  const server = createServer(async (req, res) => {
    if (req.headers.authorization !== "Bearer " + token) {
      res.writeHead(403).end();
      return;
    }
    observed.push({ method: req.method, key: req.headers["idempotency-key"]?.toString(), url: req.url });
    if (req.method === "POST") {
      let body = "";
      for await (const part of req) body += part;
      const data = JSON.parse(body);
      if (data.context.question !== "Prepare plan" || data.operationKey !== key) {
        res.writeHead(400).end();
        return;
      }
      res.end(JSON.stringify({ state: "running", ref: "job/17" }));
    } else res.end(JSON.stringify({ state: "succeeded", result: { kind: "plan", plan: { tasks: [] } } }));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("Missing test socket");
    const url = "http://127.0.0.1:" + address.port;
    const adapter = httpAdapters(JSON.stringify({ example: { url, token } })).get("example")!;
    const job: Job = {
      domain: "example",
      projectId: crypto.randomUUID(),
      operationKey: key,
      executionId: crypto.randomUUID(),
      kind: "plan",
      actor: "pm",
      agentRef: "planning",
      context: { question: "Prepare plan" },
    };
    const receipt = await adapter.submit(job);
    if (receipt.state !== "running") throw new Error("Expected an asynchronous response");
    expect((await adapter.status(receipt.ref, job)).state).toBe("succeeded");
    expect(observed).toEqual([
      { method: "POST", key, url: "/runs" },
      { method: "GET", key, url: "/runs/job%2F17" },
    ]);
  } finally {
    server.close();
  }
});

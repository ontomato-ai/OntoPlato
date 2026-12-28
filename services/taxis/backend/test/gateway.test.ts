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

it("[hermes] submits native runs, checks correlation, decodes the result and confirms a stop", async () => {
  const token = crypto.randomUUID();
  const calls: string[] = [];
  const bodies: Record<string, string>[] = [];
  let stopped = false;
  const server = createServer(async (req, res) => {
    if (req.headers.authorization !== "Bearer " + token) {
      res.writeHead(403).end();
      return;
    }
    calls.push(req.method + " " + req.url);
    if (req.url === "/v1/runs") {
      let raw = "";
      for await (const chunk of req) raw += chunk;
      bodies.push(JSON.parse(raw));
      res.writeHead(202).end(JSON.stringify({ run_id: "run_17", status: "started" }));
    } else if (req.url === "/v1/runs/run_17")
      res.end(
        JSON.stringify({
          run_id: "run_17",
          status: "completed",
          output: JSON.stringify({ kind: "work", content: "done" }),
        }),
      );
    else if (req.url === "/v1/runs/run_18/stop") {
      stopped = true;
      res.end(JSON.stringify({ run_id: "run_18", status: "stopping" }));
    } else res.end(JSON.stringify({ run_id: "run_18", status: stopped ? "cancelled" : "running" }));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const addr = server.address();
    if (!addr || typeof addr === "string") throw new Error("Missing listener");
    const adapter = httpAdapters(
      JSON.stringify({
        native: {
          protocol: "hermes",
          url: "http://127.0.0.1:" + addr.port,
          token,
          agents: { reporter: { instructions: "Research", model: "local" } },
        },
      }),
    ).get("native")!;
    const job: Job = {
      kind: "work",
      actor: "alex",
      domain: "demo",
      agentRef: "reporter",
      projectId: crypto.randomUUID(),
      executionId: crypto.randomUUID(),
      operationKey: crypto.randomUUID(),
      context: { contract: { key: "research" } },
    };
    expect(await adapter.submit({ ...job, agentRef: "unknown" })).toMatchObject({ state: "failed" });
    expect(await adapter.submit(job)).toEqual({ state: "running", ref: "run_17" });
    expect(bodies[0]).toMatchObject({ model: "local", instructions: expect.stringContaining("Research") });
    expect(JSON.parse(bodies[0]!.input!)).toEqual(job);
    expect(await adapter.status("run_17", job)).toMatchObject({
      state: "succeeded",
      result: { kind: "work", content: "done" },
    });
    await expect(adapter.status("other", job)).rejects.toMatchObject({ code: "RUN_MISMATCH" });
    expect(await adapter.cancel!("run_18", job.operationKey)).toBe("pending");
    expect(await adapter.cancel!("run_18", job.operationKey)).toBe("cancelled");
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual(["POST /v1/runs", "POST /v1/runs/run_18/stop"]);
  } finally {
    server.close();
  }
});

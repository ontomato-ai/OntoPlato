import { createServer, type ServerResponse } from "node:http";
import { expect, it } from "vitest";
import { connectMcp, mcpToolDeclaration } from "../tools";

it("negotiates SSE only at initialization, keeps headers on both transports and never replays an action", async () => {
  let events: ServerResponse | undefined;
  let initializations = 0;
  let actions = 0;
  const seen: string[] = [];
  const server = createServer(async (req, res) => {
    seen.push(String(req.headers.authorization));
    if (req.url === "/sse" && req.method === "POST") {
      initializations++;
      res.writeHead(405).end();
      return;
    }
    if (req.url === "/sse" && req.method === "GET") {
      events = res;
      res.writeHead(200, { "content-type": "text/event-stream" });
      res.write("event: endpoint\ndata: /messages\n\n");
      return;
    }
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const rpc = JSON.parse(raw);
    if (rpc.method === "tools/call") {
      actions++;
      res.writeHead(503).end("Action response lost");
      return;
    }
    res.writeHead(202).end();
    if (rpc.id === undefined) return;
    const result =
      rpc.method === "initialize"
        ? {
            protocolVersion: "2025-03-26",
            capabilities: { tools: {} },
            serverInfo: { name: "legacy", version: "1" },
          }
        : {
            tools: [
              {
                name: "side_effect",
                inputSchema: { type: "object", properties: {} },
              },
            ],
          };
    events!.write(
      `event: message\ndata: ${JSON.stringify({ jsonrpc: "2.0", id: rpc.id, result })}\n\n`,
    );
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string")
    throw new Error("Missing test address");
  let connection: Awaited<ReturnType<typeof connectMcp>> | undefined;
  try {
    connection = await connectMcp(
      [
        {
          id: "c75f007f-de1e-4057-bdc2-8b7983ef94f3",
          name: "Legacy",
          url: `http://127.0.0.1:${address.port}/sse`,
          headers: { authorization: "fixture-header" },
        },
      ],
      "fixture",
      new AbortController().signal,
    );
    expect(connection.tools.map((tool) => tool.declaration.name)).toEqual(["side_effect"]);
    await expect(
      connection.tools[0].execute({
        toolCallId: "call",
        toolName: "side_effect",
        args: {},
        signal: new AbortController().signal,
      }),
    ).rejects.toThrow();
    expect(initializations).toBe(1);
    expect(actions).toBe(1);
    expect(seen.every((value) => value === "fixture-header")).toBe(true);
  } finally {
    await connection?.close();
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

it("forwards MCP progress notifications and aborts in-flight calls via signal", async () => {
  let events: ServerResponse | undefined;
  let releaseCall!: () => void;
  const callStarted = new Promise<void>((resolve) => {
    releaseCall = resolve;
  });
  const server = createServer(async (req, res) => {
    if (req.url === "/sse" && req.method === "POST") {
      res.writeHead(405).end();
      return;
    }
    if (req.url === "/sse" && req.method === "GET") {
      events = res;
      res.writeHead(200, { "content-type": "text/event-stream" });
      res.write("event: endpoint\ndata: /messages\n\n");
      return;
    }
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const rpc = JSON.parse(raw);
    res.writeHead(202).end();
    if (rpc.id === undefined) return;
    if (rpc.method === "initialize") {
      events!.write(
        `event: message\ndata: ${JSON.stringify({
          jsonrpc: "2.0",
          id: rpc.id,
          result: {
            protocolVersion: "2025-03-26",
            capabilities: { tools: {} },
            serverInfo: { name: "legacy", version: "1" },
          },
        })}\n\n`,
      );
      return;
    }
    if (rpc.method === "tools/list") {
      events!.write(
        `event: message\ndata: ${JSON.stringify({
          jsonrpc: "2.0",
          id: rpc.id,
          result: {
            tools: [
              {
                name: "long_query",
                description: "Long running query",
                inputSchema: { type: "object", properties: { q: { type: "string" } } },
              },
            ],
          },
        })}\n\n`,
      );
      return;
    }
    if (rpc.method === "tools/call") {
      const token = rpc.params?._meta?.progressToken;
      if (token !== undefined) {
        events!.write(
          `event: message\ndata: ${JSON.stringify({
            jsonrpc: "2.0",
            method: "notifications/progress",
            params: { progressToken: token, progress: 1, total: 2, message: "halfway" },
          })}\n\n`,
        );
      }
      if (rpc.params?.arguments?.q === "cancel") {
        releaseCall();
        return;
      }
      setTimeout(() => {
        events!.write(
          `event: message\ndata: ${JSON.stringify({
            jsonrpc: "2.0",
            id: rpc.id,
            result: { content: [{ type: "text", text: "done" }] },
          })}\n\n`,
        );
      }, 20);
    }
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Missing test address");
  let connection: Awaited<ReturnType<typeof connectMcp>> | undefined;
  try {
    connection = await connectMcp(
      [
        {
          id: "c75f007f-de1e-4057-bdc2-8b7983ef94f3",
          name: "Legacy",
          url: `http://127.0.0.1:${address.port}/sse`,
          headers: {},
        },
      ],
      "fixture",
      new AbortController().signal,
    );
    const [tool] = connection.tools;
    expect(tool.declaration).toEqual(
      mcpToolDeclaration({
        name: "long_query",
        description: "Long running query",
        inputSchema: { type: "object", properties: { q: { type: "string" } } },
      }),
    );

    const updates: string[] = [];
    const done = await tool.execute({
      toolCallId: "c1",
      toolName: "long_query",
      args: { q: "ok" },
      signal: new AbortController().signal,
      onUpdate: (partial) => updates.push(partial.text),
    });
    expect(updates).toEqual(["halfway"]);
    expect(done).toEqual({
      result: { content: [{ type: "text", text: "done" }], details: {} },
      isError: false,
    });

    const controller = new AbortController();
    const pending = tool.execute({
      toolCallId: "c2",
      toolName: "long_query",
      args: { q: "cancel" },
      signal: controller.signal,
    });
    await callStarted;
    controller.abort(new Error("stop"));
    await expect(pending).rejects.toThrow();
  } finally {
    await connection?.close();
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

it("exposes two same-named MCP tools without routing either alias to the other service", async () => {
  const shared = "read_" + "x".repeat(59);
  const secondary = "unique_tool";
  const server = createServer(async (req, res) => {
    if (req.method !== "POST") {
      res.writeHead(405).end();
      return;
    }
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const rpc = JSON.parse(raw);
    if (rpc.id === undefined) {
      res.writeHead(202).end();
      return;
    }
    const descriptor = (name: string) => ({ name, inputSchema: { type: "object" } });
    const result = rpc.method === "initialize" ? {
      protocolVersion: "2025-03-26", capabilities: { tools: {} }, serverInfo: { name: "fixture", version: "1" },
    } : rpc.method === "tools/list" ? {
      tools: [descriptor(shared), ...(req.url === "/orders" ? [descriptor(secondary)] : [])],
    } : {
      content: [{ type: "text", text: `${req.url}:${rpc.params.name}:${req.headers.authorization}` }],
    };
    res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ jsonrpc: "2.0", id: rpc.id, result }));
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Missing test address");
  const config = (id: string, path: string) => ({
    id, name: path, url: `http://127.0.0.1:${address.port}/${path}`, headers: { Authorization: `fixture-${path}` },
  });
  const services = [config("orders-id", "orders"), config("tickets-id", "tickets")];
  const signal = new AbortController().signal;
  const connections: Awaited<ReturnType<typeof connectMcp>>[] = [];
  async function connect(configs: typeof services, reserved?: string[]) {
    const connection = await connectMcp(configs, "fixture", signal, reserved);
    connections.push(connection);
    return connection.tools;
  }
  try {
    const [orders, unique, tickets] = await connect(services);
    const visible = [orders, tickets].map(({ declaration }) => declaration.name);
    expect(new Set(visible).size).toBe(2);
    for (const name of visible) {
      expect(name).not.toBe(shared);
      expect(name).toMatch(/^[a-zA-Z0-9_-]{1,64}$/);
    }
    expect(unique.declaration.name).toBe(secondary);
    const reversed = await connect([services[1], { ...services[0], name: "renamed" }]);
    expect(reversed[0].declaration.name).toBe(visible[1]);
    expect(reversed[1].declaration.name).toBe(visible[0]);
    const [withReserved, , stillTickets] = await connect(services, [visible[0]]);
    expect(withReserved.declaration.name).not.toBe(visible[0]);
    expect(stillTickets.declaration.name).toBe(visible[1]);

    for (const [tool, path] of [[orders, "orders"], [tickets, "tickets"]] as const) {
      const result = await tool.execute({ toolName: tool.declaration.name, toolCallId: path, args: {}, signal });
      expect(result.result.content).toEqual([{ type: "text", text: `/${path}:${shared}:fixture-${path}` }]);
    }
    await expect(connectMcp([services[0], services[0]], "fixture", signal)).rejects.toThrow();
    const [onlyOrders] = await connect([services[0]]);
    expect(onlyOrders.declaration.name).toBe(shared);
  } finally {
    await Promise.all(connections.map((connection) => connection.close()));
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

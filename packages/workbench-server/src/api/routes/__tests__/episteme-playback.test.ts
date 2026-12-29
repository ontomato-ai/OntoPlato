import express from "express";
import type { Server } from "node:http";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { AuthFailedError } from "../../../utils/backend-client";
import { verifyCredentialIdentity } from "../../../identity/credential-identity";
import { epistemePlaybackRouter } from "../episteme-playback";

vi.mock("../../../identity/credential-identity", () => ({ verifyCredentialIdentity: vi.fn() }));
const version = "318bbb70-022a-4ab4-b7a6-d1b486d23835";
const nativeFetch = globalThis.fetch;
const upstream = vi.fn<Parameters<typeof globalThis.fetch>, ReturnType<typeof globalThis.fetch>>();
let server: Server;
let url: string;

beforeAll(async () => {
  vi.stubGlobal("fetch", upstream);
  const app = express();
  app.use("/api/episteme", epistemePlaybackRouter);
  server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  url = `http://127.0.0.1:${(server.address() as { port: number }).port}/api/episteme/versions/${version}/playback`;
});
afterAll(async () => {
  server.closeAllConnections();
  await new Promise<void>(resolve => server.close(() => resolve()));
  vi.unstubAllGlobals();
});
beforeEach(() => {
  upstream.mockReset();
  vi.mocked(verifyCredentialIdentity).mockReset().mockImplementation(async (token, kind) => {
    if (token !== "current-session" || kind !== "token") throw new AuthFailedError("Invalid credential");
    return { id: "reader", domainId: "domain-a", interactiveLogin: true };
  });
});
const browser = { Cookie: "ontomato_app_entry=current-session", "Sec-Fetch-Site": "same-origin" };

it("passes the native player's range and verified identity through to Data Engine", async () => {
  upstream.mockResolvedValue(new Response("xyz", {
    status: 206, headers: {
      "Content-Range": "bytes 21-23/100", "Content-Length": "3", "Accept-Ranges": "bytes", "Content-Type": "video/mp4",
    },
  }));
  const response = await nativeFetch(url, { headers: { ...browser, Range: "bytes=21-23" } });
  expect(response.status).toBe(206);
  expect(response.headers.get("Content-Range")).toBe("bytes 21-23/100");
  expect(response.headers.get("Content-Type")).toBe("video/mp4");
  expect(response.headers.get("Cache-Control")).toBe("private, no-store");
  expect(await response.text()).toBe("xyz");
  const [endpoint, init] = upstream.mock.calls[0]!;
  expect(String(endpoint)).toMatch(new RegExp(`/episteme/files/${version}/playback$`));
  expect(new Headers(init?.headers).get("range")).toBe("bytes=21-23");
  expect(new Headers(init?.headers).get("tk")).toBe("current-session");
  expect(new Headers(init?.headers).has("cookie")).toBe(false);
});

it("rejects anonymous or cross-origin reads before asking for media", async () => {
  expect((await nativeFetch(url, { headers: { Range: "bytes=0-0" } })).status).toBe(401);
  expect((await nativeFetch(url, { headers: { ...browser, "Sec-Fetch-Site": "cross-site", Range: "bytes=0-0" } })).status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
});

it("does not turn an upstream access denial into bytes or expose its size", async () => {
  upstream.mockResolvedValue(new Response("rejected", { status: 403, headers: { "Content-Range": "bytes */100" } }));
  const response = await nativeFetch(url, { headers: { ...browser, Range: "bytes=0-0" } });
  expect(response.status).toBe(403);
  expect(response.headers.get("Content-Range")).toBeNull();
});

it("forwards the unsatisfiable-range status and the total length to an authorized player", async () => {
  upstream.mockResolvedValue(new Response(null, { status: 416, headers: { "Content-Range": "bytes */100", "Content-Length": "0" } }));
  const response = await nativeFetch(url, { headers: { ...browser, Range: "bytes=1000-" } });
  expect(response.status).toBe(416);
  expect(response.headers.get("Content-Range")).toBe("bytes */100");
  expect(await response.text()).toBe("");
});

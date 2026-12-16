import { afterEach, expect, it, vi } from "vitest";
import { bindCodeCallbacks, openCodeCallbackBridge } from "../code";

const workerFetch = globalThis.fetch;
const request = {
  callbacks: { ontology: "https://ontology.example.org", praxis: "https://praxis.example.org" },
  environment: { values: {}, secrets: { ONTOMATO_TK: "host-grant", ONTOMATO_CALLER_TK: "praxis-token" } },
};

afterEach(() => { vi.unstubAllGlobals(); });

it("keeps the upstream grant outside the worker and binds identity to this run", async () => {
  const { environment, callbacks } = bindCodeCallbacks(request, "run-a");
  const other = bindCodeCallbacks(request, "run-b");
  expect(environment.ONTOMATO_TK).toBeTruthy();
  expect(Object.values(environment)).not.toContain("host-grant");
  expect(environment.ONTOMATO_CALLER_TK).toBe("praxis-token");
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn(async (_url: URL, _init: RequestInit) =>
    new Response(Uint8Array.of(0, 255), { headers: { "X-Ontomato-File-Bytes": "2" } }));
  vi.stubGlobal("fetch", upstream);
  try {
    const url = bridge.baseUrl + "/ontology/internal/ontology/query/vector-attachment";
    for (const token of [undefined, "forged", other.environment.ONTOMATO_TK]) {
      const rejected = await workerFetch(url, { method: "POST", headers: token ? { tk: token } : {} });
      expect(rejected.status).toBe(403);
    }
    expect(upstream).not.toHaveBeenCalled();
    const result = await workerFetch(url, {
      method: "POST", body: "{}",
      headers: {
        tk: environment.ONTOMATO_TK, authorization: "Bearer other", "x-ontomato-domain-id": "other",
        "x-ontomato-session-id": "other", "x-ontomato-run-id": "other", "x-api-key": "other",
      },
    });
    expect(result.status).toBe(200);
    expect(result.headers.get("X-Ontomato-File-Bytes")).toBe("2");
    expect(new Uint8Array(await result.arrayBuffer())).toEqual(Uint8Array.of(0, 255));
    const headers = new Headers(upstream.mock.calls[0][1].headers);
    expect(headers.get("tk")).toBe("host-grant");
    expect(headers.get("x-ontomato-run-id")).toBe("run-a");
    for (const name of ["authorization", "x-api-key", "x-ontomato-domain-id", "x-ontomato-session-id"])
      expect(headers.has(name)).toBe(false);

    // Even a public browser URL reaches the ontology only with the execution grant.
    upstream.mockImplementationOnce(async (_url, init) =>
      new Response(null, { status: new Headers(init.headers).get("tk") === "host-grant" ? 403 : 200 }));
    const download = await workerFetch(bridge.baseUrl + "/ontology/vectorResource/resource/vector-Item-files-d1/item.pdf",
      { headers: { tk: environment.ONTOMATO_TK } });
    expect(download.status).toBe(403);
  } finally {
    await bridge.close();
  }
});

it("does not enable anonymous ontology requests when only Praxis is bound", async () => {
  const { callbacks, environment } = bindCodeCallbacks({
    callbacks: request.callbacks, environment: { values: {}, secrets: {} },
  }, "unbound");
  expect(environment.ONTOMATO_TK).toBeUndefined();
  expect(callbacks.ontology).toBeUndefined();
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn();
  vi.stubGlobal("fetch", upstream);
  try {
    const denied = await workerFetch(bridge.baseUrl + "/ontology/any", { headers: { tk: "other" } });
    expect(denied.status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();
  } finally {
    await bridge.close();
  }
});

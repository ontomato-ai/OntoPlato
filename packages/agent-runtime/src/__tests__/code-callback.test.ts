import { afterEach, expect, it, vi } from "vitest";
import { codeExecutionRequestSchema } from "@ontomato/contracts/agent-runtime-code";
import { bindCodeCallbacks, openCodeCallbackBridge } from "../code";

const workerFetch = globalThis.fetch;
const request = {
  callbacks: { ontology: "https://ontology.example.org", praxis: "https://praxis.example.org" },
  environment: { values: {}, secrets: { ONTOMATO_TK: "host-grant", ONTOMATO_CALLER_TK: "praxis-token" } },
};

afterEach(() => { vi.unstubAllGlobals(); });

it("keeps upstream grants and login tokens outside the worker and binds each channel to this run", async () => {
  const { environment, callbacks } = bindCodeCallbacks(request, "run-a");
  const other = bindCodeCallbacks(request, "run-b");
  expect(environment.ONTOMATO_TK).toBeTruthy();
  expect(environment.ONTOMATO_CALLER_TK).toBeTruthy();
  expect(environment.ONTOMATO_CALLER_TK).not.toBe(environment.ONTOMATO_TK);
  expect(environment.ONTOMATO_CALLER_APIKEY).toBeUndefined();
  expect(Object.values(environment)).not.toContain("host-grant");
  expect(Object.values(environment)).not.toContain("praxis-token");
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn(async (_url: URL, _init: RequestInit) =>
    new Response(Uint8Array.of(0, 255), { headers: { "X-Ontomato-File-Bytes": "2" } }));
  vi.stubGlobal("fetch", upstream);
  try {
    const url = bridge.baseUrl + "/ontology/internal/ontology/query/vector-attachment";
    for (const token of [undefined, "forged", other.environment.ONTOMATO_TK, environment.ONTOMATO_CALLER_TK]) {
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

    // Praxis callback rejects missing, forged, cross-run, or ontology tokens.
    const praxisUrl = bridge.baseUrl + "/praxis/runs";
    for (const token of [undefined, "forged", other.environment.ONTOMATO_CALLER_TK, environment.ONTOMATO_TK]) {
      const rejected = await workerFetch(praxisUrl, { method: "GET", headers: token ? { tk: token } : {} });
      expect(rejected.status).toBe(403);
    }
    const praxisCall = await workerFetch(praxisUrl, {
      method: "POST",
      body: "{}",
      headers: {
        tk: environment.ONTOMATO_CALLER_TK,
        authorization: "Bearer forged",
        "x-api-key": "forged-key",
        "x-ontomato-domain-id": "domain-1",
      },
    });
    expect(praxisCall.status).toBe(200);
    const praxisHeaders = new Headers(upstream.mock.calls[2][1].headers);
    expect(praxisHeaders.get("tk")).toBe("praxis-token");
    expect(praxisHeaders.get("authorization")).toBe("Bearer praxis-token");
    expect(praxisHeaders.has("x-api-key")).toBe(false);
    expect(praxisHeaders.get("x-ontomato-domain-id")).toBe("domain-1");
  } finally {
    await bridge.close();
  }
});

it("keeps API keys outside the worker and injects x-api-key on Praxis callbacks", async () => {
  const { environment, callbacks } = bindCodeCallbacks({
    callbacks: { praxis: "https://praxis.example.org/api/praxis" },
    environment: { values: {}, secrets: { ONTOMATO_CALLER_APIKEY: "praxis-api-key" } },
  }, "run-apikey");
  expect(environment.ONTOMATO_CALLER_TK).toBeTruthy();
  expect(environment.ONTOMATO_CALLER_APIKEY).toBeUndefined();
  expect(Object.values(environment)).not.toContain("praxis-api-key");
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn(async (_url: URL, _init: RequestInit) =>
    new Response("[]", { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", upstream);
  try {
    const response = await workerFetch(bridge.baseUrl + "/praxis/runs?status=waiting", {
      method: "GET",
      headers: {
        tk: environment.ONTOMATO_CALLER_TK,
        authorization: "Bearer forged",
        "x-api-key": "forged-key",
        "x-ontomato-domain-id": "domain-1",
      },
    });
    expect(response.status).toBe(200);
    expect(upstream).toHaveBeenCalledTimes(1);
    expect(upstream.mock.calls[0][0].toString()).toBe("https://praxis.example.org/api/praxis/runs?status=waiting");
    const headers = new Headers(upstream.mock.calls[0][1].headers);
    expect(headers.get("x-api-key")).toBe("praxis-api-key");
    expect(headers.has("tk")).toBe(false);
    expect(headers.has("authorization")).toBe(false);
    expect(headers.get("x-ontomato-domain-id")).toBe("domain-1");
  } finally {
    await bridge.close();
  }
});

it("does not enable anonymous ontology or Praxis requests without host credentials", async () => {
  const { callbacks, environment } = bindCodeCallbacks({
    callbacks: request.callbacks, environment: { values: {}, secrets: {} },
  }, "unbound");
  expect(environment.ONTOMATO_TK).toBeUndefined();
  expect(environment.ONTOMATO_CALLER_TK).toBeUndefined();
  expect(callbacks.ontology).toBeUndefined();
  expect(callbacks.praxis).toBeUndefined();
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn();
  vi.stubGlobal("fetch", upstream);
  try {
    const deniedOntology = await workerFetch(bridge.baseUrl + "/ontology/any", { headers: { tk: "other" } });
    const deniedPraxis = await workerFetch(bridge.baseUrl + "/praxis/runs", { headers: { tk: "other" } });
    expect(deniedOntology.status).toBe(403);
    expect(deniedPraxis.status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();
  } finally {
    await bridge.close();
  }
});

it("rejects conflicting caller credentials in the contract and callback binding", () => {
  const conflicting = {
    language: "python" as const,
    locale: "en",
    files: [{ path: "main.py", content: "print('ok')" }],
    entry: "main.py",
    arguments: [],
    outputPaths: [],
    environment: {
      values: {},
      secrets: { ONTOMATO_CALLER_TK: "caller-token", ONTOMATO_CALLER_APIKEY: "caller-key" },
    },
    callbacks: { praxis: "https://praxis.example.org" },
    libraries: [],
    limits: {},
  };
  expect(() => codeExecutionRequestSchema.parse(conflicting)).toThrow(
    /ONTOMATO_CALLER_TK and ONTOMATO_CALLER_APIKEY/,
  );
  expect(() => bindCodeCallbacks(conflicting, "conflict")).toThrow(
    /ONTOMATO_CALLER_TK and ONTOMATO_CALLER_APIKEY/,
  );
});

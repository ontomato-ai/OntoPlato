import { afterEach, expect, it, vi } from "vitest";
import { codeExecutionRequestSchema } from "@ontomato/contracts/agent-runtime-code";
import { bindCodeCallbacks, openCodeCallbackBridge } from "../code";

const workerFetch = globalThis.fetch;
const request = {
  callbacks: { ontology: "https://ontology.example.org", praxis: "https://praxis.example.org", knowledge: "https://workbench.example.org/api/episteme" },
  environment: { values: {}, secrets: { ONTOMATO_TK: "host-grant", ONTOMATO_CALLER_TK: "praxis-token" } },
};

afterEach(() => { vi.unstubAllGlobals(); });

it("keeps upstream grants and login tokens outside the worker and binds each channel to this run", async () => {
  const { environment, callbacks } = bindCodeCallbacks(request, "run-a", "domain-1");
  const other = bindCodeCallbacks(request, "run-b", "domain-1");
  expect(environment.ONTOMATO_TK).toBeTruthy();
  expect(environment.ONTOMATO_CALLER_TK).toBeTruthy();
  expect(environment.ONTOMATO_CALLER_TK).not.toBe(environment.ONTOMATO_TK);
  expect(environment.ONTOMATO_CALLER_APIKEY).toBeUndefined();
  expect(environment.ONTOMATO_KNOWLEDGE_URL).toBeUndefined();
  expect(environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN).toBeTruthy();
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
    for (const name of ["authorization", "x-api-key", "x-ontomato-domain-id", "x-ontomato-session-id",
      "x-ontomato-caller-token", "x-ontomato-caller-apikey"])
      expect(headers.has(name)).toBe(false);

    const interfaceCall = await workerFetch(bridge.baseUrl + "/ontology/writeFunctionOperation/callInterface", {
      method: "POST",
      body: "{}",
      headers: {
        tk: environment.ONTOMATO_TK,
        "x-ontomato-caller-token": "forged",
        "x-ontomato-caller-apikey": "forged-key",
      },
    });
    expect(interfaceCall.status).toBe(200);
    const interfaceHeaders = new Headers(upstream.mock.calls.at(-1)![1].headers);
    expect(interfaceHeaders.get("tk")).toBe("host-grant");
    expect(interfaceHeaders.get("x-ontomato-caller-token")).toBe("praxis-token");
    expect(interfaceHeaders.has("x-ontomato-caller-apikey")).toBe(false);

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
    const praxisCallIndex = upstream.mock.calls.findIndex(([url]) =>
      url.toString() === "https://praxis.example.org/runs");
    const praxisHeaders = new Headers(upstream.mock.calls[praxisCallIndex][1].headers);
    expect(praxisHeaders.get("tk")).toBe("praxis-token");
    expect(praxisHeaders.get("authorization")).toBe("Bearer praxis-token");
    expect(praxisHeaders.has("x-api-key")).toBe(false);
    expect(praxisHeaders.get("x-ontomato-domain-id")).toBe("domain-1");

    const knowledgeUrl = bridge.baseUrl + "/knowledge/upload?wait=false";
    for (const [method, path] of [["GET", "/upload"], ["POST", "/search"]]) {
      const rejected = await workerFetch(bridge.baseUrl + "/knowledge" + path, {
        method, headers: { tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN! },
      });
      expect(rejected.status).toBe(403);
    }
    const denied = await workerFetch(knowledgeUrl, { method: "POST", headers: { tk: "forged" } });
    expect(denied.status).toBe(403);
    const upload = await workerFetch(knowledgeUrl, {
      method: "POST", body: "multipart-body",
      headers: { tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN!, "content-type": "multipart/form-data; boundary=test",
        "idempotency-key": "upload-1", "x-ontomato-domain-id": "forged-domain", authorization: "Bearer forged" },
    });
    expect(upload.status).toBe(200);
    const uploadCallIndex = upstream.mock.calls.findIndex(([url]) => url.toString() === "https://workbench.example.org/api/episteme/upload?wait=false");
    const uploadCall = upstream.mock.calls[uploadCallIndex];
    expect(await new Response(uploadCall[1].body as BodyInit).text()).toBe("multipart-body");
    const uploadHeaders = new Headers(uploadCall[1].headers);
    expect(uploadHeaders.get("authorization")).toBe("Bearer praxis-token");
    expect(uploadHeaders.get("tk")).toBe("praxis-token");
    expect(uploadHeaders.get("x-ontomato-domain-id")).toBe("domain-1");
    expect(uploadHeaders.get("idempotency-key")).toBe("upload-1");
    const bind = await workerFetch(bridge.baseUrl + "/knowledge/attribute-documents/bind", {
      method: "POST", body: JSON.stringify({
        class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
        document_id: "doc-1", space_id: "space-1",
      }),
      headers: { tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN!, "content-type": "application/json" },
    });
    expect(bind.status).toBe(200);
    const bindCallIndex = upstream.mock.calls.findIndex(([url]) =>
      url.toString() === "https://workbench.example.org/api/episteme/attribute-documents/bind");
    const bindHeaders = new Headers(upstream.mock.calls[bindCallIndex][1].headers);
    expect(bindHeaders.get("tk")).toBe("praxis-token");
    expect(bindHeaders.get("x-ontomato-domain-id")).toBe("domain-1");
    const append = await workerFetch(bridge.baseUrl + "/knowledge/attribute-documents/append?wait=false", {
      method: "POST", body: JSON.stringify({
        class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
        section_title: "Follow-up", content: "Called about renewal.",
      }),
      headers: {
        tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN!, "content-type": "application/json",
        "idempotency-key": "append-1",
      },
    });
    expect(append.status).toBe(200);
    const appendCallIndex = upstream.mock.calls.findIndex(([url]) =>
      url.toString() === "https://workbench.example.org/api/episteme/attribute-documents/append?wait=false");
    const appendHeaders = new Headers(upstream.mock.calls[appendCallIndex][1].headers);
    expect(appendHeaders.get("tk")).toBe("praxis-token");
    expect(appendHeaders.get("x-ontomato-domain-id")).toBe("domain-1");
    expect(appendHeaders.get("idempotency-key")).toBe("append-1");
  } finally {
    await bridge.close();
  }
});

it("keeps API keys outside the worker and injects x-api-key on Praxis callbacks", async () => {
  const { environment, callbacks } = bindCodeCallbacks({
    callbacks: { ontology: "https://ontology.example.org", praxis: "https://praxis.example.org/api/praxis", knowledge: "https://workbench.example.org/api/episteme" },
    environment: { values: {}, secrets: { ONTOMATO_TK: "host-grant", ONTOMATO_CALLER_APIKEY: "praxis-api-key" } },
  }, "run-apikey", "run-apikey-domain");
  expect(environment.ONTOMATO_CALLER_TK).toBeTruthy();
  expect(environment.ONTOMATO_CALLER_APIKEY).toBeUndefined();
  expect(environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN).toBeTruthy();
  expect(Object.values(environment)).not.toContain("praxis-api-key");
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn(async (_url: URL, _init: RequestInit) =>
    new Response("[]", { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", upstream);
  try {
    const interfaceCall = await workerFetch(bridge.baseUrl + "/ontology/writeFunctionOperation/callInterface", {
      method: "POST",
      body: "{}",
      headers: {
        tk: environment.ONTOMATO_TK,
        "x-ontomato-caller-token": "forged",
        "x-ontomato-caller-apikey": "forged-key",
      },
    });
    expect(interfaceCall.status).toBe(200);
    const interfaceCallArgs = upstream.mock.calls.at(-1)!;
    expect(interfaceCallArgs[0].toString()).toBe(
      "https://ontology.example.org/writeFunctionOperation/callInterface",
    );
    const interfaceHeaders = new Headers(interfaceCallArgs[1].headers);
    expect(interfaceHeaders.get("tk")).toBe("host-grant");
    expect(interfaceHeaders.get("x-ontomato-caller-apikey")).toBe("praxis-api-key");
    expect(interfaceHeaders.has("x-ontomato-caller-token")).toBe(false);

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
    expect(upstream).toHaveBeenCalledTimes(2);
    expect(upstream.mock.calls[1][0].toString()).toBe("https://praxis.example.org/api/praxis/runs?status=waiting");
    const headers = new Headers(upstream.mock.calls[1][1].headers);
    expect(headers.get("x-api-key")).toBe("praxis-api-key");
    expect(headers.has("tk")).toBe(false);
    expect(headers.has("authorization")).toBe(false);
    expect(headers.get("x-ontomato-domain-id")).toBe("domain-1");
    const upload = await workerFetch(bridge.baseUrl + "/knowledge/upload", {
      method: "POST", body: "multipart-body",
      headers: { tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN!, "content-type": "multipart/form-data; boundary=test" },
    });
    expect(upload.status).toBe(200);
    const uploadHeaders = new Headers(upstream.mock.calls.at(-1)![1].headers);
    expect(uploadHeaders.get("x-api-key")).toBe("praxis-api-key");
    expect(uploadHeaders.has("authorization")).toBe(false);
    expect(uploadHeaders.get("x-ontomato-domain-id")).toBe("run-apikey-domain");
  } finally {
    await bridge.close();
  }
});

it("returns a simulated knowledge receipt for Action trials without forwarding upload bytes", async () => {
  const { environment, callbacks } = bindCodeCallbacks({
    callbacks: {
      ontology: "https://ontology.example.org",
      knowledge: "https://workbench.example.org/api/episteme",
      knowledgeTrial: true,
    },
    environment: { values: {}, secrets: { ONTOMATO_TK: "host-grant", ONTOMATO_CALLER_TK: "caller-token" } },
  }, "run-trial", "domain-trial");
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn();
  vi.stubGlobal("fetch", upstream);
  try {
    const response = await workerFetch(bridge.baseUrl + "/knowledge/upload?wait=false", {
      method: "POST",
      body: "multipart-test-file-bytes",
      headers: { tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN!, "content-type": "multipart/form-data; boundary=test" },
    });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({
      success: true,
      trial: true,
      documents: [{ id: "action-trial-upload", status: "simulated" }],
    });
    const bind = await workerFetch(bridge.baseUrl + "/knowledge/attribute-documents/bind", {
      method: "POST",
      body: JSON.stringify({
        class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
        document_id: "doc-1", space_id: "space-1",
      }),
      headers: {
        tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN!,
        "content-type": "application/json",
      },
    });
    expect(await bind.json()).toEqual({
      success: true, trial: true, linked: true,
      class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
      document_id: "doc-1", space_id: "space-1",
    });
    const append = await workerFetch(bridge.baseUrl + "/knowledge/attribute-documents/append?wait=true", {
      method: "POST",
      body: JSON.stringify({
        class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
        section_title: "Follow-up", content: "Called about renewal.",
      }),
      headers: {
        tk: environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN!,
        "content-type": "application/json", "idempotency-key": "append-trial",
      },
    });
    expect(await append.json()).toEqual({
      success: true, trial: true, document_id: "action-trial-document",
      version_id: "action-trial-version", state: "simulated",
    });
    expect(upstream).not.toHaveBeenCalled();
  } finally {
    await bridge.close();
  }
});

it("preserves a token-only caller on Interface callbacks without exposing a Praxis token", async () => {
  const { environment, callbacks } = bindCodeCallbacks({
    callbacks: { ontology: "https://ontology.example.org" },
    environment: { values: {}, secrets: { ONTOMATO_TK: "host-grant", ONTOMATO_CALLER_TK: "caller-token" } },
  }, "run-token-only");
  expect(environment.ONTOMATO_CALLER_TK).toBeUndefined();
  expect(callbacks.praxis).toBeUndefined();
  expect(Object.values(environment)).not.toContain("caller-token");
  const bridge = await openCodeCallbackBridge(callbacks, new AbortController().signal);
  const upstream = vi.fn(async (_url: URL, _init: RequestInit) => new Response("{}", { status: 200 }));
  vi.stubGlobal("fetch", upstream);
  try {
    const interfaceCall = await workerFetch(bridge.baseUrl + "/ontology/writeFunctionOperation/callInterface", {
      method: "POST",
      headers: { tk: environment.ONTOMATO_TK, "x-ontomato-caller-token": "forged" },
    });
    expect(interfaceCall.status).toBe(200);
    const headers = new Headers(upstream.mock.calls[0][1].headers);
    expect(headers.get("x-ontomato-caller-token")).toBe("caller-token");
    expect(headers.has("x-ontomato-caller-apikey")).toBe(false);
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

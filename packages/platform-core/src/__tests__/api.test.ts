import { beforeEach, describe, expect, it, vi } from "vitest";
import { clearAuth, setApiKey, setToken, getToken } from "@ontomato/platform-auth";
import { installWorkbenchI18n } from "../i18n";
import { apiGet, apiPost, ApiRequestError, nodeApiFetch, nodeApiRequest } from "../utils/api";
import { fetchWorkbench, type BrowserEventRequest } from "../utils/browser-events";
import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function headerValue(headers: Record<string, string>, name: string): string | undefined {
  const key = Object.keys(headers).find(candidate => candidate.toLowerCase() === name.toLowerCase());
  return key === undefined ? undefined : headers[key];
}

describe("shared request boundary", () => {
  beforeEach(() => {
    localStorage.clear();
    clearAuth();
    installWorkbenchI18n();
    vi.unstubAllGlobals();
  });

  it("a token sends tk first, an apiKey alone sends x-api-key, neither sends no credential header; the language is the current UI locale", async () => {
    const fetchMock = vi.fn(async (..._args: Parameters<typeof fetch>) => jsonResponse(200, { success: true }));
    vi.stubGlobal("fetch", fetchMock);
    setToken("tok");
    setApiKey("key");
    await apiGet("/action/queryById");
    clearAuth();
    setApiKey("key");
    await apiGet("x");
    clearAuth();
    await apiGet("x");
    const headers = fetchMock.mock.calls.map((call) => (call[1] as Parameters<typeof fetch>[1])!.headers as Record<string, string>);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/data-query/action/queryById");
    expect(headers[0]).toMatchObject({ tk: "tok", "Accept-Language": "en" });
    expect(headers[0]["x-api-key"]).toBeUndefined();
    expect(headers[1]).toMatchObject({ "x-api-key": "key" });
    expect(headers[1].tk).toBeUndefined();
    expect(headers[2].tk).toBeUndefined();
    expect(headers[2]["x-api-key"]).toBeUndefined();
  });

  it("merges JSON content types case-insensitively while preserving preview identity and credentials", async () => {
    setToken("tok");
    const fetchMock = vi.fn(async (..._args: Parameters<typeof fetch>) => jsonResponse(200, { success: true }));
    vi.stubGlobal("fetch", fetchMock);
    const previewHeaders = {
      ...Object.fromEntries(new Headers({ "Content-Type": "application/json" })),
      [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader,
    };

    await nodeApiRequest("/api/domain-component-packages/resolve", {
      method: "POST",
      headers: previewHeaders,
      body: JSON.stringify({ componentIds: [] }),
    });
    await nodeApiFetch("/custom-json", "POST", {}, { headers: new Headers({ "content-type": "application/vnd.test+json" }) });

    const requests = fetchMock.mock.calls.map(call => call[1] as RequestInit);
    for (const init of requests) {
      const headers = init.headers as Record<string, string>;
      expect(Object.keys(headers).filter(name => name.toLowerCase() === "content-type")).toHaveLength(1);
      expect(headerValue(headers, "tk")).toBe("tok");
    }
    expect(headerValue(requests[0]!.headers as Record<string, string>, "content-type")).toBe("application/json");
    expect(headerValue(requests[0]!.headers as Record<string, string>, EXECUTION_CONTEXT_HEADER)).toBe(previewExecutionContextHeader);
    expect(headerValue(requests[1]!.headers as Record<string, string>, "content-type")).toBe("application/vnd.test+json");
    expect(headerValue(requests[1]!.headers as Record<string, string>, EXECUTION_CONTEXT_HEADER)).toBeUndefined();
    expect(String(requests[0]!.body)).toBe(JSON.stringify({ componentIds: [] }));
  });

  it("does not add a JSON content type to a multipart body", async () => {
    setToken("tok");
    const fetchMock = vi.fn(async (..._args: Parameters<typeof fetch>) => jsonResponse(200, { success: true }));
    vi.stubGlobal("fetch", fetchMock);
    const form = new FormData();
    form.append("file", new Blob(["x"]), "x.txt");

    await nodeApiFetch("/upload", "POST", form, { headers: { [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader } });

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    const headers = init.headers as Record<string, string>;
    expect(Object.keys(headers).filter(name => name.toLowerCase() === "content-type")).toHaveLength(0);
    expect(headerValue(headers, EXECUTION_CONTEXT_HEADER)).toBe(previewExecutionContextHeader);
    expect(headerValue(headers, "tk")).toBe("tok");
    expect(init.body).toBe(form);
  });

  it("sends a binary file unchanged through the shared node request boundary", async () => {
    setToken("tok");
    const fetchMock = vi.fn(async (..._args: Parameters<typeof fetch>) => jsonResponse(200, {}));
    vi.stubGlobal("fetch", fetchMock);
    const bytes = new Blob([new Uint8Array([0, 255, 128])]);
    await nodeApiRequest("/api/application-files/app/files/model.glb?use=main", {
      method: "PUT", headers: { "Content-Type": "application/octet-stream", "If-None-Match": "*" }, body: bytes,
    });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.body).toBe(bytes);
    expect(headerValue(init.headers as Record<string, string>, "content-type")).toBe("application/octet-stream");
    expect(headerValue(init.headers as Record<string, string>, "tk")).toBe("tok");
  });

  it("non-identity statuses produce a generic ApiRequestError without clearing the current login", async () => {
    setToken("tok");
    vi.stubGlobal("fetch", async () =>
      jsonResponse(400, {
        success: false,
        error: {
          code: "VALIDATION_ERROR",
          message: "Invalid",
          fieldErrors: [
            { field: "a", code: "invalid_format", message: "bad" },
            { field: "b", code: "required", message: "worse" },
          ],
        },
      })
    );
    const error = await apiPost("/x", {}).catch((e) => e);
    expect(error).toBeInstanceOf(ApiRequestError);
    expect(error.status).toBe(400);
    expect(error.message).toContain("Invalid");
    expect(error.message).toContain("a: bad");
    expect(error.message).toContain("b: worse");
    expect(error.message).toContain("：");
    expect(error.message).toContain("；");
    expect(getToken()).toBe("tok");
  });

  it("if the credential changed by the time a successful response's JSON is read, it is dropped as an expired session; otherwise it is returned, and business failures throw the original message", async () => {
    setToken("old");
    vi.stubGlobal("fetch", async () => {
      const res = jsonResponse(200, { success: true, data: 1 });
      const json = res.json.bind(res);
      res.json = async () => {
        clearAuth();
        setToken("new");
        return json();
      };
      return res;
    });
    await expect(apiGet("/x")).rejects.toMatchObject({ name: "AbortError", message: "Not logged in or session expired" });

    clearAuth();
    setToken("same");
    vi.stubGlobal("fetch", async () => jsonResponse(200, { success: true, data: 2 }));
    await expect(apiGet("/x")).resolves.toEqual({ success: true, data: 2 });
    vi.stubGlobal("fetch", async () => jsonResponse(200, { success: false, message: "denied" }));
    await expect(apiGet("/x")).rejects.toThrow("denied");
  });

  it("uses the same event connection identity for the native and SDK API bases", async () => {
    const postMessage = vi.fn((_request: BrowserEventRequest, [port]: MessagePort[]) => {
      port!.postMessage({ type: "subscribed" });
      port!.close();
    });
    vi.stubGlobal("SharedWorker", class extends EventTarget {
      port = { postMessage };
    });

    const relativeBase = "/workbench/api";
    const absoluteBase = new URL(relativeBase, window.location.href).href;
    const path = "/assistant/sessions/run-events";
    const responses = await Promise.all([
      fetchWorkbench(relativeBase, path, {}),
      fetchWorkbench(absoluteBase, path, {}),
    ]);
    expect(postMessage.mock.calls.map(([request]) => request.base)).toEqual([absoluteBase, absoluteBase]);

    await Promise.all(responses.map(response => response.body!.cancel()));
  });
});

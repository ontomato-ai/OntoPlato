import { beforeEach, describe, expect, it, vi } from "vitest";
import { clearAuth, setApiKey, setToken, getToken } from "@ontomato/platform-auth";
import { installWorkbenchI18n } from "../i18n";
import { apiGet, apiPost, ApiRequestError } from "../utils/api";
import { fetchWorkbench, type BrowserEventRequest } from "../utils/browser-events";

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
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

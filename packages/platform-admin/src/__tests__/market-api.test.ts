import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { createPlatformClient, platformApi } from "../api";

function harness(fetchMock: Mock) {
  vi.stubGlobal("fetch", fetchMock);
  const client = createPlatformClient({
    apiBase: "/api",
    credential: { type: "token", token: "token-1" },
    locale: () => "en",
  });
  return platformApi(client);
}

function jsonResponse(body: unknown): Response {
  return Response.json(body);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("deployment market API client", () => {
  it("uses the workbench path under the gateway API root without duplicating /api", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ canChange: true, items: [], diagnostics: [] }));
    const api = harness(fetchMock);

    await api.getMarketDeploymentCatalog({ source: "private", kind: "component-package", search: "charts" });

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/market/deployment/catalog?source=private&kind=component-package&search=charts");
    expect((init.headers as Record<string, string>).tk).toBe("token-1");
    expect((init.headers as Record<string, string>)["Accept-Language"]).toBe("en");
  });

  it("encodes catalogue object path parameters and optional versions", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ entry: {} }));
    const api = harness(fetchMock);

    await api.getMarketDeploymentCatalogEntry("public", "example:component-package:charts", "1.1.0");

    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toBe("/api/market/deployment/catalog/public/example%3Acomponent-package%3Acharts?version=1.1.0");
  });

  it("sends multipart file preflight as FormData without a JSON content type", async () => {
    const fetchMock = vi.fn(async () => jsonResponse([]));
    const api = harness(fetchMock);
    const file = new File([new Uint8Array([1])], "charts.zip", { type: "application/zip" });
    const request = { operation: "install", artifact: { id: "example:component-package:charts", version: "1.1.0" } } as const;

    await api.preflightMarketDeploymentFiles(request, [file]);

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/market/deployment/preflight");
    expect(init.method).toBe("POST");
    expect(init.body).toBeInstanceOf(FormData);
    const headers = init.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBeUndefined();
    const form = init.body as FormData;
    expect(form.get("request")).toBe(JSON.stringify(request));
    expect(form.getAll("packages")).toHaveLength(1);
    expect((form.getAll("packages")[0] as File).name).toBe("charts.zip");
  });

  it("downloads the offline bundle as binary and decodes the attachment filename", async () => {
    const fetchMock = vi.fn(async () => new Response(new Blob(["zip"], { type: "application/zip" }), {
      status: 200,
      headers: { "content-disposition": "attachment; filename=\"bundle.zip\"; filename*=UTF-8''ontoplato-market-%E7%BB%84%E5%90%88.zip" },
    }));
    const api = harness(fetchMock);
    const input = {
      source: "public" as const,
      id: "example:component-package:charts",
      version: "1.1.0",
      platformVersion: "5.1.0",
    };

    const download = await api.downloadMarketDeploymentBundle(input);

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/market/deployment/catalog/bundle");
    expect(init.method).toBe("POST");
    expect(init.body).toBe(JSON.stringify(input));
    expect(download.filename).toBe("ontoplato-market-组合.zip");
    expect(download.blob.size).toBe(3);
  });

  it("preserves structured error details and the service error code on HTTP failures", async () => {
    const details = {
      completed: [{
        installation: {
          instanceId: "00000000-4000-8000-8000-000000000002",
          id: "example:component-package:dependencies",
          version: "1.0.0",
        },
        restartRequired: false,
      }],
      failed: { id: "example:component-package:charts", version: "1.1.0" },
      ownerApplied: false,
    };
    const fetchMock = vi.fn(async () => Response.json({
      success: false,
      error: { code: "MARKET_PACKAGE_OPERATION_FAILED", message: "Package recording failed" },
      details,
    }, { status: 409 }));
    const api = harness(fetchMock);

    await expect(api.getMarketDeploymentCatalog()).rejects.toMatchObject({
      name: "PlatformHttpError",
      status: 409,
      code: "MARKET_PACKAGE_OPERATION_FAILED",
      details,
      serviceMessageMissing: false,
    });
  });

  it("marks status-only HTTP failures so display layers can localize them", async () => {
    const fetchMock = vi.fn(async () => new Response("Bad gateway", { status: 502 }));
    const api = harness(fetchMock);

    await expect(api.getMarketDeploymentCatalog()).rejects.toMatchObject({
      name: "PlatformHttpError",
      message: "",
      status: 502,
      code: null,
      serviceMessageMissing: true,
    });
  });

  it("uses DELETE for uninstall and JSON for source preflight and catalog-coordinate adoption", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({}));
    const api = harness(fetchMock);
    const instanceId = "00000000-4000-8000-8000-000000000001";

    await api.uninstallMarketDeploymentInstallation(instanceId);
    await api.preflightMarketDeploymentSource({
      operation: "install",
      source: "public",
      id: "example:component-package:charts",
      version: "1.1.0",
    });
    await api.preflightMarketDeploymentAdopt({
      kind: "component-package",
      assetId: "@example/charts",
      source: { source: "public", id: "example:component-package:charts", version: "1.1.0" },
    });

    const uninstall = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(uninstall[0]).toBe(`/api/market/deployment/installations/${instanceId}`);
    expect(uninstall[1].method).toBe("DELETE");
    const source = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(source[0]).toBe("/api/market/deployment/source/preflight");
    expect((source[1].headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    const adopt = fetchMock.mock.calls[2] as unknown as [string, RequestInit];
    expect(adopt[0]).toBe("/api/market/deployment/adopt/preflight");
    expect((adopt[1].headers as Record<string, string>)["Content-Type"]).toBe("application/json");
  });
});

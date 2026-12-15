import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";
import en from "element-plus/es/locale/lang/en";
import { resolvePanelAssets } from "@ontomato/panel-runtime";



localStorage.setItem("data_agent_token", "session-token");
installWorkbenchI18n();

const DIGEST_A = "a".repeat(64);
const DIGEST_B = "b".repeat(64);

describe("resolvePanelAssets", () => {
  const createdUrls: string[] = [];
  const revokedUrls: string[] = [];
  let blobCounter = 0;

  beforeEach(() => {
    createdUrls.length = 0;
    revokedUrls.length = 0;
    blobCounter = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => {
      const url = `blob:https://host/asset-${++blobCounter}`;
      createdUrls.push(url);
      return url;
    });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation((url) => {
      revokedUrls.push(url);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("performs zero requests when panel content has no app-asset references", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    const prepared = await resolvePanelAssets(
      { html: `<div id="app"><img src="/static/logo.png" /></div>` },
      { kind: "registered", applicationId: "app-a", useId: "main" },
    );

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(prepared.html).toBe(`<div id="app"><img src="/static/logo.png" /></div>`);
    prepared.dispose();
  });

  it("fetches formal assets with authenticated no-store requests, rewrites HTML and CSS, and revokes on dispose", async () => {
    const requests: Array<{ url: string; cacheControl: string | null; tk: string | null }> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      requests.push({ url, cacheControl: headers.get("cache-control"), tk: headers.get("tk") });
      return new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), {
        status: 200,
        headers: { "Content-Type": "image/png" },
      });
    }));

    const prepared = await resolvePanelAssets(
      {
        html: `<div id="app"><img src="app-asset:assets/hero.png" /></div><style>.a { background: url("app-asset:assets/hero.png"); }</style>`,
        style: `.b { background-image: url('app-asset:assets/nested/bg.webp'); }`,
      },
      {
        kind: "registered",
        applicationId: "app-a",
        useId: "main",
        manifest: {
          "assets/hero.png": { digest: DIGEST_A, mime: "image/png", size: 4 },
          "assets/nested/bg.webp": { digest: DIGEST_B, mime: "image/webp", size: 4 },
        },
      },
    );

    expect(requests.map(r => r.url).sort()).toEqual([
      `/api/application-assets/app-a/${DIGEST_A}/assets/hero.png?use=main`,
      `/api/application-assets/app-a/${DIGEST_B}/assets/nested/bg.webp?use=main`,
    ]);
    for (const req of requests) {
      expect(req.cacheControl).toBe("no-store");
      expect(req.tk).toBe("session-token");
    }
    expect(prepared.html).not.toContain("app-asset:");
    expect(prepared.style).not.toContain("app-asset:");
    expect(createdUrls).toHaveLength(2);

    prepared.dispose();
    expect(revokedUrls.sort()).toEqual([...createdUrls].sort());
  });

  it("loads formal manifest on demand when not bundled and supports app-candidate and candidate previews", async () => {
    const seenUrls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string | URL) => {
      const url = String(input);
      seenUrls.push(url);
      if (url === "/api/application-assets/app-a?use=main") {
        return Response.json({
          applicationId: "app-a",
          assets: { "assets/hero.png": { digest: DIGEST_A, mime: "image/png", size: 4 } },
        });
      }
      return new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), { status: 200 });
    }));

    const reg = await resolvePanelAssets(
      { html: `<img src="app-asset:assets/hero.png" />` },
      { kind: "registered", applicationId: "app-a", useId: "main" },
    );
    const appPrev = await resolvePanelAssets(
      { html: `<img src="app-asset:assets/hero.png" />` },
      { kind: "app-candidate", appId: "app-a", ref: "working" },
    );
    const wsPrev = await resolvePanelAssets(
      { html: `<img src="app-asset:assets/hero.png" />` },
      { kind: "candidate", workspaceId: "11111111-1111-4111-8111-111111111111", ref: "working" },
    );

    expect(seenUrls).toEqual([
      "/api/application-assets/app-a?use=main",
      `/api/application-assets/app-a/${DIGEST_A}/assets/hero.png?use=main`,
      "/api/application-assets/preview/app/app-a/assets/hero.png?ref=working",
      "/api/application-assets/preview/workspace/11111111-1111-4111-8111-111111111111/assets/hero.png?ref=working",
    ]);

    reg.dispose();
    appPrev.dispose();
    wsPrev.dispose();
    expect(revokedUrls).toHaveLength(3);
  });

  it("revokes already-created blob URLs when another asset fetch fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: string | URL) => {
      if (String(input).includes("good.png")) {
        return new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), { status: 200 });
      }
      return Response.json({ error: { message: "Forbidden" } }, { status: 403 });
    }));

    await expect(resolvePanelAssets(
      { html: `<img src="app-asset:assets/good.png" /><img src="app-asset:assets/bad.png" />` },
      { kind: "app-candidate", appId: "app-a", ref: "working" },
    )).rejects.toThrow();

    expect(createdUrls).toHaveLength(1);
    expect(revokedUrls).toEqual(createdUrls);
  });

  it("loads assets from a panel's owning application when mounted in a different hosting entry (such as home)", async () => {
    const seenUrls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string | URL) => {
      const url = String(input);
      seenUrls.push(url);
      if (url === "/api/application-assets/home?use=home") {
        return Response.json({
          applicationId: "app-owner",
          assets: { "assets/4a/1-1-1.png": { digest: DIGEST_A, mime: "image/png", size: 4 } },
        });
      }
      return new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), { status: 200 });
    }));

    // Bundled manifest with explicit assetApplicationId.
    const bundled = await resolvePanelAssets(
      { html: `<img src="app-asset:assets/4a/1-1-1.png" />` },
      {
        kind: "registered",
        applicationId: "home",
        useId: "home",
        assetApplicationId: "app-owner",
        manifest: { "assets/4a/1-1-1.png": { digest: DIGEST_A, mime: "image/png", size: 4 } },
      },
    );
    expect(bundled.html).not.toContain("app-asset:");
    bundled.dispose();

    // On-demand manifest lookup resolves the owning applicationId from the manifest response.
    const onDemand = await resolvePanelAssets(
      { html: `<img src="app-asset:assets/4a/1-1-1.png" />` },
      {
        kind: "registered",
        applicationId: "home",
        useId: "home",
      },
    );
    expect(onDemand.html).not.toContain("app-asset:");
    onDemand.dispose();

    expect(seenUrls).toEqual([
      `/api/application-assets/app-owner/${DIGEST_A}/assets/4a/1-1-1.png?use=home&entryApp=home`,
      "/api/application-assets/home?use=home",
      `/api/application-assets/app-owner/${DIGEST_A}/assets/4a/1-1-1.png?use=home&entryApp=home`,
    ]);
  });
});

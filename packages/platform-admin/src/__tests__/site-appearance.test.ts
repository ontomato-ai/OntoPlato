import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  applySiteTabAppearance,
  fetchSiteTabAppearance,
  getDefaultSiteTabAppearance,
  loadAndApplySiteTabAppearance,
  resetSiteTabAppearanceStateForTest,
  useSiteBrand,
} from "../site-appearance";
import { convertFaviconFileToDataUrl } from "../site-appearance/favicon";

describe("site tab appearance", () => {
  beforeEach(() => {
    resetSiteTabAppearanceStateForTest();
    document.head.innerHTML = '<link rel="icon" type="image/svg+xml" href="./ontoplato-mark.svg" />';
    document.title = "OntoPlato";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    resetSiteTabAppearanceStateForTest();
  });

  it("applies the configured title and icon and restores the exact edition defaults for empty values", () => {
    expect(getDefaultSiteTabAppearance()).toEqual({ title: "OntoPlato", favicon: "./ontoplato-mark.svg" });
    const customIcon = "data:image/png;base64,iVBORw0KGgo=";

    applySiteTabAppearance({ title: "企业门户", favicon: customIcon });
    expect(document.title).toBe("企业门户");
    let icons = document.head.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]');
    expect(icons).toHaveLength(1);
    expect(icons[0].type).toBe("image/png");
    expect(icons[0].getAttribute("href")).toBe(customIcon);

    applySiteTabAppearance({ title: "", favicon: "" });
    expect(document.title).toBe("OntoPlato");
    icons = document.head.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]');
    expect(icons).toHaveLength(1);
    expect(icons[0].type).toBe("image/svg+xml");
    expect(icons[0].getAttribute("href")).toBe("./ontoplato-mark.svg");
  });

  it("reads the public data-query endpoint without credentials and parses the data envelope", async () => {
    const fetchMock = vi.fn(async () => Response.json({ success: true, data: { title: "门户", favicon: "" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(fetchSiteTabAppearance("/wenshu/api")).resolves.toEqual({ title: "门户", favicon: "" });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/wenshu/api/data-query/platform/site-appearance");
    expect(init.credentials).toBe("omit");
    expect(init.cache).toBe("no-store");
  });

  it("keeps the static defaults when the startup read fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("bad gateway", { status: 502 })));

    await loadAndApplySiteTabAppearance("/wenshu/api");

    expect(document.title).toBe("OntoPlato");
    expect(document.head.querySelector<HTMLLinkElement>('link[rel~="icon"]')?.getAttribute("href")).toBe("./ontoplato-mark.svg");
  });

  it("derives the shared platform brand reactively from the global appearance", () => {
    const brand = useSiteBrand();
    expect(brand.value).toEqual({ name: "OntoPlato", logo: "./ontoplato-mark.svg" });

    applySiteTabAppearance({ title: " 化脉·本体智能平台 ", favicon: "data:image/png;base64,ZmF2aWNvbg==" });
    expect(brand.value).toEqual({
      name: "化脉·本体智能平台",
      logo: "data:image/png;base64,ZmF2aWNvbg==",
    });

    applySiteTabAppearance({ title: "", favicon: "" });
    expect(brand.value).toEqual({ name: "OntoPlato", logo: "./ontoplato-mark.svg" });
  });

  it("rejects unsupported, oversized and non-square icons and rasterizes a square bitmap to 128x128 PNG", async () => {
    await expect(convertFaviconFileToDataUrl(new File(["text"], "note.txt", { type: "text/plain" })))
      .rejects.toThrow("superAdmin.faviconInvalid");
    await expect(convertFaviconFileToDataUrl(new File([new Uint8Array(1024 * 1024 + 1)], "huge.png", { type: "image/png" })))
      .rejects.toThrow("superAdmin.faviconInvalid");

    const close = vi.fn();
    vi.stubGlobal("createImageBitmap", vi.fn().mockResolvedValueOnce({ width: 120, height: 80, close }));
    await expect(convertFaviconFileToDataUrl(new File(["img"], "rect.png", { type: "image/png" })))
      .rejects.toThrow("superAdmin.faviconInvalid");
    expect(close).toHaveBeenCalledTimes(1);

    const drawImage = vi.fn();
    const createElement = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation(((tag: string) => tag === "canvas"
      ? { width: 0, height: 0, getContext: () => ({ drawImage }), toDataURL: () => "data:image/png;base64,ZmF2aWNvbg==" } as unknown as HTMLCanvasElement
      : createElement(tag)) as typeof document.createElement);
    vi.stubGlobal("createImageBitmap", vi.fn().mockResolvedValueOnce({ width: 256, height: 256, close }));

    await expect(convertFaviconFileToDataUrl(new File(["img"], "square.png", { type: "image/png" })))
      .resolves.toBe("data:image/png;base64,ZmF2aWNvbg==");
    expect(drawImage).toHaveBeenCalledWith(expect.anything(), 0, 0, 128, 128);
  });
});

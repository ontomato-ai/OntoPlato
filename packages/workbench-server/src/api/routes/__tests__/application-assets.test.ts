import express from "express";
import type { Server } from "node:http";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { APPLICATION_ASSETS_API_PATH } from "@ontomato/contracts/application-assets";
import { errorHandler } from "../../middleware/error-handler";
import { HttpError } from "../../../utils/errors";
import { sha256Hex } from "../../../services/application-assets/validate";

const mocks = vi.hoisted(() => ({
  admitEntryViaJava: vi.fn(),
  listManifest: vi.fn(),
  findByDigestAndPath: vi.fn(),
  findResourceOwners: vi.fn(),
  findCurrentProduct: vi.fn(),
  homePanelId: vi.fn(),
  readApplicationPreviewAsset: vi.fn(),
  readWorkspaceCandidateAsset: vi.fn(),
  authenticated: true,
}));

vi.mock("../../../services/product-panels/java-panel-reads", () => ({
  admitEntryViaJava: mocks.admitEntryViaJava,
}));
vi.mock("../../../services/application-assets/store", () => ({
  applicationAssetsStore: {
    listManifest: mocks.listManifest,
    findByDigestAndPath: mocks.findByDigestAndPath,
  },
}));
vi.mock("../../../services/app-builder/project-store", () => ({
  appBuilderProjectStore: {
    findResourceOwners: mocks.findResourceOwners,
  },
}));
vi.mock("../../../services/platform-home/store", () => ({
  platformHomeStore: {
    homePanelId: mocks.homePanelId,
  },
}));
vi.mock("../../../infrastructure/product-current", async original => ({
  ...await original<typeof import("../../../infrastructure/product-current")>(),
  findCurrentProduct: mocks.findCurrentProduct,
}));
vi.mock("../../../services/app-builder/preview-service", () => ({
  readApplicationPreviewAsset: mocks.readApplicationPreviewAsset,
}));
vi.mock("../../../services/workspaces/panel-candidate", () => ({
  readWorkspaceCandidateAsset: mocks.readWorkspaceCandidateAsset,
}));

const { applicationAssetsRouter } = await import("../application-assets");

const PNG_BYTES = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x01, 0x02, 0x03, 0x04]);
const PNG_DIGEST = sha256Hex(PNG_BYTES);

let server: Server;
let base: string;

beforeAll(async () => {
  const app = express();
  app.use((req, res, next) => {
    if (!mocks.authenticated) {
      res.status(401).json({ success: false, error: { code: "UNAUTHORIZED", message: "Authentication required" } });
      return;
    }
    Object.assign(req, { userId: "alice", domainId: "domain-a", token: "tok-1", locale: "en" });
    next();
  });
  app.use(APPLICATION_ASSETS_API_PATH, applicationAssetsRouter);
  app.use(errorHandler);
  server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
});

afterAll(async () => {
  server.closeAllConnections();
  await new Promise<void>(resolve => server.close(() => resolve()));
});

beforeEach(() => {
  vi.clearAllMocks();
  mocks.authenticated = true;
  mocks.findResourceOwners.mockResolvedValue(new Map());
  mocks.findCurrentProduct.mockResolvedValue(undefined);
  mocks.homePanelId.mockResolvedValue(null);
});

describe("application-assets routes", () => {
  it("serves formal asset manifest and bytes when Java entry admission allows, with nosniff and no-store", async () => {
    mocks.admitEntryViaJava.mockResolvedValue({
      viewer: { userId: "alice", domainId: "domain-a" },
      status: "ready",
    });
    mocks.listManifest.mockResolvedValue({
      "assets/hero.png": { digest: PNG_DIGEST, mime: "image/png", size: PNG_BYTES.byteLength },
    });
    mocks.findByDigestAndPath.mockResolvedValue({
      path: "assets/hero.png",
      digest: PNG_DIGEST,
      mime: "image/png",
      size: PNG_BYTES.byteLength,
      bytes: PNG_BYTES,
    });

    const manifestRes = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/app-demo?use=main`);
    expect(manifestRes.status).toBe(200);
    expect(manifestRes.headers.get("cache-control")).toBe("no-store");
    expect(await manifestRes.json()).toEqual({
      applicationId: "app-demo",
      assets: {
        "assets/hero.png": { digest: PNG_DIGEST, mime: "image/png", size: PNG_BYTES.byteLength },
      },
    });
    expect(mocks.admitEntryViaJava).toHaveBeenCalledWith(
      { applicationId: "app-demo", useId: "main" },
      expect.objectContaining({ token: "tok-1" }),
    );

    const bytesRes = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/app-demo/${PNG_DIGEST}/assets/hero.png?use=main`);
    expect(bytesRes.status).toBe(200);
    expect(bytesRes.headers.get("content-type")).toContain("image/png");
    expect(bytesRes.headers.get("x-content-type-options")).toBe("nosniff");
    expect(bytesRes.headers.get("cache-control")).toBe("no-store");
    const received = Buffer.from(await bytesRes.arrayBuffer());
    expect(received.equals(PNG_BYTES)).toBe(true);
  });

  it("refuses forbidden, cross-app/missing-use, stale digest, and unauthenticated formal asset requests", async () => {
    mocks.admitEntryViaJava.mockResolvedValueOnce({
      viewer: { userId: "alice", domainId: "domain-a" },
      status: "forbidden",
      code: "ENTRY_FORBIDDEN",
      reason: "Denied",
    });
    const forbidden = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/app-demo/${PNG_DIGEST}/assets/hero.png?use=main`);
    expect(forbidden.status).toBe(403);
    expect(mocks.findByDigestAndPath).not.toHaveBeenCalled();

    mocks.admitEntryViaJava.mockResolvedValueOnce({
      viewer: { userId: "alice", domainId: "domain-a" },
      status: "empty",
      code: "PANEL_ENTRY_NOT_FOUND",
      reason: "Not found",
    });
    const wrongUse = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/app-other/${PNG_DIGEST}/assets/hero.png?use=main`);
    expect(wrongUse.status).toBe(404);

    mocks.admitEntryViaJava.mockResolvedValueOnce({
      viewer: { userId: "alice", domainId: "domain-a" },
      status: "ready",
    });
    mocks.findByDigestAndPath.mockResolvedValueOnce(null);
    const staleDigest = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/app-demo/${"0".repeat(64)}/assets/hero.png?use=main`);
    expect(staleDigest.status).toBe(404);

    mocks.authenticated = false;
    const unauth = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/app-demo/${PNG_DIGEST}/assets/hero.png?use=main`);
    expect(unauth.status).toBe(401);
  });

  it("serves preview asset bytes through builder and workspace candidate authorization only", async () => {
    mocks.readApplicationPreviewAsset.mockResolvedValueOnce({
      bytes: PNG_BYTES,
      mime: "image/png",
      size: PNG_BYTES.byteLength,
    });
    const appPreview = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/preview/app/app-demo/assets/hero.png?ref=working`);
    expect(appPreview.status).toBe(200);
    expect(appPreview.headers.get("x-content-type-options")).toBe("nosniff");
    expect(appPreview.headers.get("cache-control")).toBe("no-store");
    expect(Buffer.from(await appPreview.arrayBuffer()).equals(PNG_BYTES)).toBe(true);
    expect(mocks.admitEntryViaJava).not.toHaveBeenCalled();

    mocks.readApplicationPreviewAsset.mockRejectedValueOnce(new HttpError(403, "Forbidden", "FORBIDDEN"));
    const deniedPreview = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/preview/app/app-demo/assets/hero.png?ref=working`);
    expect(deniedPreview.status).toBe(403);

    const wsId = "11111111-1111-4111-8111-111111111111";
    mocks.readWorkspaceCandidateAsset.mockResolvedValueOnce({
      bytes: PNG_BYTES,
      mime: "image/png",
      size: PNG_BYTES.byteLength,
    });
    const wsPreview = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/preview/workspace/${wsId}/assets/hero.png?ref=working`);
    expect(wsPreview.status).toBe(200);
    expect(Buffer.from(await wsPreview.arrayBuffer()).equals(PNG_BYTES)).toBe(true);
  });

  it("serves assets for the user's actual personal home panel scoped to referenced paths and rejects spoofing", async () => {
    const SECRET_DIGEST = "b".repeat(64);
    mocks.admitEntryViaJava.mockResolvedValue({
      viewer: { userId: "alice", domainId: "domain-a" },
      status: "ready",
    });
    mocks.homePanelId.mockResolvedValue("panel-media");
    mocks.findResourceOwners.mockResolvedValue(new Map([["panel-media", "app-owner"]]));
    mocks.findCurrentProduct.mockResolvedValue({
      id: "panel-media",
      domainId: "domain-a",
      ownerId: "alice",
      definition: {
        name: "Media panel",
        description: "",
        visibility: "domain",
        content: { html: `<div id="app"><img src="app-asset:assets/hero.png" /></div>` },
        manifest: { state: {}, members: {} },
      },
      revision: 1,
      createdAt: new Date("2026-12-15T00:00:00Z"),
      updatedAt: new Date("2026-12-15T00:00:00Z"),
    });
    mocks.listManifest.mockImplementation(async (_domainId: string, appId: string) =>
      appId === "app-owner"
        ? {
            "assets/hero.png": { digest: PNG_DIGEST, mime: "image/png", size: PNG_BYTES.byteLength },
            "assets/secret.png": { digest: SECRET_DIGEST, mime: "image/png", size: PNG_BYTES.byteLength },
          }
        : {});
    mocks.findByDigestAndPath.mockResolvedValue({
      path: "assets/hero.png",
      digest: PNG_DIGEST,
      mime: "image/png",
      size: PNG_BYTES.byteLength,
      bytes: PNG_BYTES,
    });

    // Manifest lookup on /home resolves the user's saved homePanelId from platformHomeStore and scopes to referenced paths only.
    const resolvedManifestRes = await fetch(`${base}${APPLICATION_ASSETS_API_PATH}/home?use=home`);
    expect(resolvedManifestRes.status).toBe(200);
    expect(await resolvedManifestRes.json()).toEqual({
      applicationId: "app-owner",
      assets: {
        "assets/hero.png": { digest: PNG_DIGEST, mime: "image/png", size: PNG_BYTES.byteLength },
      },
    });
    expect(mocks.admitEntryViaJava).toHaveBeenCalledWith(
      { applicationId: "home", useId: "home", panelId: "panel-media" },
      expect.objectContaining({ token: "tok-1" }),
    );

    // Byte fetch targeting owning appId with entryApp=home succeeds for the referenced asset.
    const bytesRes = await fetch(
      `${base}${APPLICATION_ASSETS_API_PATH}/app-owner/${PNG_DIGEST}/assets/hero.png?use=home&entryApp=home`,
    );
    expect(bytesRes.status).toBe(200);
    expect(Buffer.from(await bytesRes.arrayBuffer()).equals(PNG_BYTES)).toBe(true);

    // Rejects unreferenced sibling asset in app-owner via personal home.
    const unreferencedRes = await fetch(
      `${base}${APPLICATION_ASSETS_API_PATH}/app-owner/${SECRET_DIGEST}/assets/secret.png?use=home&entryApp=home`,
    );
    expect(unreferencedRes.status).toBe(404);

    // Rejects cross-app spoofing when homePanelId is not owned by the requested appId.
    const wrongOwnerRes = await fetch(
      `${base}${APPLICATION_ASSETS_API_PATH}/app-other/${PNG_DIGEST}/assets/hero.png?use=home&entryApp=home`,
    );
    expect(wrongOwnerRes.status).toBe(404);

    // Rejects cross-app request when entryApp is not home and no memberPath is supplied.
    const nonHomeEntryAppRes = await fetch(
      `${base}${APPLICATION_ASSETS_API_PATH}/app-owner/${PNG_DIGEST}/assets/hero.png?use=main&entryApp=app-other`,
    );
    expect(nonHomeEntryAppRes.status).toBe(404);

    // Rejects when Java forbids PANEL:USE on the user's saved homePanelId.
    mocks.admitEntryViaJava.mockResolvedValueOnce({
      viewer: { userId: "alice", domainId: "domain-a" },
      status: "forbidden",
      code: "OBJECT_FORBIDDEN",
      reason: "The panel cannot be used",
    });
    const forbiddenRes = await fetch(
      `${base}${APPLICATION_ASSETS_API_PATH}/app-owner/${PNG_DIGEST}/assets/hero.png?use=home&entryApp=home`,
    );
    expect(forbiddenRes.status).toBe(403);

    // Rejects when the user no longer has a custom home panel saved.
    mocks.homePanelId.mockResolvedValueOnce(null);
    const clearedHomeRes = await fetch(
      `${base}${APPLICATION_ASSETS_API_PATH}/app-owner/${PNG_DIGEST}/assets/hero.png?use=home&entryApp=home`,
    );
    expect(clearedHomeRes.status).toBe(404);
  });
});

import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import AdmZip from "adm-zip";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { panelFormDescriptionSchema, panelRecordListSchema, panelRecordSchema } from "@ontomato/contracts/panel-projection";
import { overrideContentPaths } from "../../../content/layout";
import { en } from "../../../i18n/locales/en";
import { ar } from "../../../i18n/locales/ar";
import { de } from "../../../i18n/locales/de";
import { fr } from "../../../i18n/locales/fr";
import { it as italian } from "../../../i18n/locales/it";
import { ja } from "../../../i18n/locales/ja";
import { zhCN } from "../../../i18n/locales/zh-CN";
import { zhTW } from "../../../i18n/locales/zh-TW";
import {
  applyMarketFromSource, browseMarketCatalog, computeMarketCatalogPlan, downloadMarketBundle,
  prepareMarketCatalogPlanForm, prepareMarketSourceForm, readMarketCatalogEntry, readMarketCatalogVersions,
  readMarketSourceState,
} from "../catalog";
import {
  createMarketPackage, MARKET_PACKAGE_BYTE_LIMIT,
  projectMarketIndexEntry, type MarketIndex, type MarketKind, type MarketSource,
} from "../manifest";
import { marketCatalogEntryRecord, marketCatalogRows, marketCatalogVersionRows, marketSourceStatusRecord } from "../panel-rows";
import { fetchMarketIndex, marketSourcesAvailability } from "../sources";
import * as installationStore from "../installation-store";
import { marketInstaller } from "../use-cases";

const PUBLIC_ORIGIN = "https://public.example.com";
const PRIVATE_ORIGIN = "https://private.example.com";
const CDN_ORIGIN = "https://cdn.example.com";
const SECRET_TOKEN = "example-deploy-token-not-real";

const domainScope = { kind: "domain" as const, domainId: "tenant-a" };
const readerCreds = { token: "reader-jwt", locale: "en" };
const caller = { userId: "admin-1", credentials: readerCreds };

function buildArtifact(options: {
  id: string;
  kind: MarketKind;
  version: string;
  source: MarketSource;
  platformRange?: string;
  inputs?: unknown[];
  provides?: string[];
  payload?: ReadonlyMap<string, Uint8Array>;
}) {
  const payload = options.payload ?? new Map<string, Uint8Array>([
    ["ontoplato-package.json", Buffer.from(JSON.stringify({ id: options.id, version: options.version }))],
  ]);
  const bytes = createMarketPackage(payload, {
    id: options.id,
    kind: options.kind,
    version: options.version,
    platformRange: options.platformRange ?? "^5.0.0",
    title: `Title ${options.id}`,
    description: `Description ${options.id}`,
    provides: options.provides ?? ["main"],
    inputs: options.inputs ?? [],
    maintainer: { name: "Example Maintainer", contact: "https://example.com/maintainer" },
  }, options.source);
  const entry = projectMarketIndexEntry(
    {
      id: options.id,
      kind: options.kind,
      version: options.version,
      platformRange: options.platformRange ?? "^5.0.0",
      title: `Title ${options.id}`,
      description: `Description ${options.id}`,
      provides: options.provides ?? ["main"],
      inputs: (options.inputs ?? []) as never,
      maintainer: { name: "Example Maintainer", contact: "https://example.com/maintainer" },
      checksum: "sha256:" + "0".repeat(64),
      sourceLevel: options.source,
    },
    options.source,
    bytes,
  );
  return { bytes, entry };
}

function makeEnv(options: { includePrivate?: boolean; tokenFile?: string; publicDisabled?: boolean } = {}): NodeJS.ProcessEnv {
  return {
    ONTOPLATO_MARKET_PUBLIC_INDEX_URL: options.publicDisabled ? "" : `${PUBLIC_ORIGIN}/market-index/index.json`,
    ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL: options.publicDisabled ? "" : `${PUBLIC_ORIGIN}/releases/download/`,
    ...(options.includePrivate && {
      ONTOPLATO_MARKET_PRIVATE_INDEX_URL: `${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/market-index/1.0.0/index.json`,
      ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL: `${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/`,
      ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE: options.tokenFile,
    }),
  };
}

let tempDir: string;
let tokenFile: string;

beforeEach(() => {
  tempDir = mkdtempSync(join(tmpdir(), "ontoplato-market-1b-d-"));
  tokenFile = join(tempDir, "deploy.token");
  writeFileSync(tokenFile, `${SECRET_TOKEN}\n`);
  writeFileSync(join(tempDir, "build-info.json"), JSON.stringify({ version: "5.0.0", sources: [] }));
  overrideContentPaths({ runtimeRoot: tempDir });
  vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
    canRead: true, canChange: true, scope: domainScope, installations: [],
  });
});

afterEach(() => {
  overrideContentPaths(null);
  vi.restoreAllMocks();
  rmSync(tempDir, { recursive: true, force: true });
});

function mockFetch(impl: typeof fetch): typeof fetch {
  return vi.fn<Parameters<typeof fetch>, ReturnType<typeof fetch>>(impl) as unknown as typeof fetch;
}

function binaryResponse(bytes: Buffer, status = 200): Response {
  return new Response(new Uint8Array(bytes), { status });
}

describe("market source configuration, token isolation, and status differentiation", () => {
  it("omits private source when unconfigured and never sends DEPLOY-TOKEN across origins on redirect", async () => {
    expect(marketSourcesAvailability(makeEnv({ includePrivate: false }))).toEqual({
      publicConfigured: true, privateConfigured: false,
    });
    const publicOnlyFetch = mockFetch(async () =>
      new Response(JSON.stringify({ source: "public", entries: [] }), { status: 200 }),
    );
    const publicOnlyEnv = makeEnv({ includePrivate: false });
    expect(await readMarketSourceState(readerCreds, "public", { env: publicOnlyEnv, fetch: publicOnlyFetch }))
      .toEqual({ source: "public", configured: true, status: "empty", entryCount: 0 });
    expect(await readMarketSourceState(readerCreds, "private", { env: publicOnlyEnv, fetch: publicOnlyFetch }))
      .toEqual({ source: "private", configured: false, status: "unavailable", entryCount: 0 });

    const app = buildArtifact({ id: "corp:application:private-app", kind: "application", version: "1.0.0", source: "private" });
    const artifactPath = app.entry.versions[0]!.artifact.path;
    const privateIndex: MarketIndex = { source: "private", entries: [app.entry] };
    const seenHeaders: Array<{ url: string; token: string | null }> = [];
    const fetchMock = mockFetch(async (input, init) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      seenHeaders.push({ url, token: headers.get("DEPLOY-TOKEN") });
      if (url.endsWith("/index.json")) {
        return new Response(JSON.stringify(privateIndex), { status: 200 });
      }
      if (url.startsWith(`${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/market-`)) {
        return new Response(null, { status: 302, headers: { Location: `${CDN_ORIGIN}/signed/package.zip` } });
      }
      if (url === `${CDN_ORIGIN}/signed/package.zip`) {
        return binaryResponse(app.bytes);
      }
      return new Response("not found", { status: 404 });
    });

    const env = makeEnv({ includePrivate: true, tokenFile, publicDisabled: true });
    const privateDeps = { env, fetch: fetchMock };
    const bundle = await downloadMarketBundle(readerCreds, {
      source: "private", id: "corp:application:private-app", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, privateDeps);

    expect(seenHeaders).toEqual([
      { url: `${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/market-index/1.0.0/index.json`, token: SECRET_TOKEN },
      { url: `${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/${artifactPath}`, token: SECRET_TOKEN },
      { url: `${CDN_ORIGIN}/signed/package.zip`, token: null },
    ]);
    const outerZip = new AdmZip(bundle.bytes);
    const names = outerZip.getEntries().map(entry => entry.entryName);
    expect(names).toEqual(["01-corp-application-private-app-1.0.0.zip"]);

    // None of the service outputs, panel payloads, or outer ZIP may expose upstream URLs, artifact paths, or tokens.
    const statusState = await readMarketSourceState(readerCreds, "private", privateDeps);
    const browse = await browseMarketCatalog(readerCreds, { source: "private" }, privateDeps);
    const entryDetail = await readMarketCatalogEntry(readerCreds, { source: "private", id: "corp:application:private-app" }, privateDeps);
    const versions = await readMarketCatalogVersions(readerCreds, { source: "private", id: "corp:application:private-app" }, privateDeps);
    const plan = await computeMarketCatalogPlan(readerCreds, {
      source: "private", id: "corp:application:private-app", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, privateDeps);
    const planForm = await prepareMarketCatalogPlanForm(readerCreds, { source: "private", id: "corp:application:private-app" }, {}, privateDeps);
    const serializedPayloads = [
      JSON.stringify(statusState),
      JSON.stringify(marketSourceStatusRecord(statusState, "en")),
      JSON.stringify(browse),
      JSON.stringify(marketCatalogRows(browse.items, browse.canChange, "en")),
      JSON.stringify(entryDetail),
      JSON.stringify(marketCatalogEntryRecord(entryDetail, "en")),
      JSON.stringify(versions),
      JSON.stringify(marketCatalogVersionRows(versions, "en")),
      JSON.stringify(plan),
      JSON.stringify(planForm),
      bundle.bytes.toString("latin1"),
    ];
    for (const payload of serializedPayloads) {
      expect(payload).not.toContain(SECRET_TOKEN);
      expect(payload).not.toContain(PRIVATE_ORIGIN);
      expect(payload).not.toContain(CDN_ORIGIN);
      expect(payload).not.toContain(artifactPath);
    }
  });

  it("distinguishes available, valid empty catalog, timeout, auth rejection, invalid format, and invalid config without leaking URLs or tokens", async () => {
    const env = makeEnv({ includePrivate: true, tokenFile });
    const valid = buildArtifact({ id: "pub:application:demo", kind: "application", version: "1.0.0", source: "public" });

    const okResult = await fetchMarketIndex("public", "en", {
      env, fetch: mockFetch(async () => new Response(JSON.stringify({ source: "public", entries: [valid.entry] }), { status: 200 })),
    });
    expect(okResult).toMatchObject({ ok: true, status: "available" });

    const emptyResult = await fetchMarketIndex("public", "en", {
      env, fetch: mockFetch(async () => new Response(JSON.stringify({ source: "public", entries: [] }), { status: 200 })),
    });
    expect(emptyResult).toMatchObject({ ok: true, status: "empty" });

    const timeoutErr = Object.assign(new Error("The operation was aborted due to timeout"), { name: "TimeoutError" });
    const timeoutResult = await fetchMarketIndex("private", "en", {
      env, fetch: mockFetch(async () => { throw timeoutErr; }),
    });
    expect(timeoutResult).toMatchObject({ ok: false, configured: true, status: "unavailable", reasonCode: "timeout" });

    const authResult = await fetchMarketIndex("private", "en", {
      env, fetch: mockFetch(async () => new Response("Unauthorized", { status: 401 })),
    });
    expect(authResult).toMatchObject({ ok: false, configured: true, status: "unavailable", reasonCode: "auth_rejected" });

    const badFormatResult = await fetchMarketIndex("public", "en", {
      env, fetch: mockFetch(async () => new Response(JSON.stringify({ source: "private", entries: [] }), { status: 200 })),
    });
    expect(badFormatResult).toMatchObject({ ok: false, configured: true, status: "unavailable", reasonCode: "invalid_format" });

    const badConfigResult = await fetchMarketIndex("private", "en", {
      env: makeEnv({ includePrivate: true, tokenFile: join(tempDir, "missing.token") }),
      fetch: mockFetch(async () => new Response("", { status: 500 })),
    });
    expect(badConfigResult).toMatchObject({ ok: false, configured: true, status: "unavailable", reasonCode: "invalid_config" });

    for (const failure of [timeoutResult, authResult, badFormatResult, badConfigResult]) {
      if (!failure.ok && failure.configured) {
        expect(failure.reason).not.toContain(PRIVATE_ORIGIN);
        expect(failure.reason).not.toContain(PUBLIC_ORIGIN);
        expect(failure.reason).not.toContain(SECRET_TOKEN);
        expect(failure.reason).not.toContain(tempDir);
        const banner = panelRecordSchema.parse(marketSourceStatusRecord({
          source: failure.source, configured: true, status: "unavailable", entryCount: 0,
          reasonCode: failure.reasonCode, reason: failure.reason,
        }, "en"));
        expect(banner.fields.message).toBe(failure.reason);
      }
    }
  });
});

describe("catalog browsing, builtin hiding, exact-coordinate install, and offline bundle limits", () => {
  it("hides a built-in market ID on the version that includes it and exposes it on an older version", async () => {
    const app = buildArtifact({ id: "example:application:sample", kind: "application", version: "1.0.0", source: "public" });
    const skill = buildArtifact({ id: "example:skill:helper", kind: "skill", version: "1.0.0", source: "public" });
    const index: MarketIndex = { source: "public", entries: [app.entry, skill.entry] };
    const deps = {
      env: makeEnv({ includePrivate: false }),
      fetch: mockFetch(async () => new Response(JSON.stringify(index), { status: 200 })),
    };

    // Older platform release: market-builtins.json does not include example:application:sample.
    writeFileSync(join(tempDir, "market-builtins.json"), JSON.stringify({ builtins: [] }));
    const oldBrowse = await browseMarketCatalog(readerCreds, { source: "public" }, deps);
    expect(oldBrowse.items.map(item => item.id)).toEqual(["example:application:sample", "example:skill:helper"]);
    await expect(readMarketCatalogEntry(readerCreds, { source: "public", id: "example:application:sample" }, deps))
      .resolves.toMatchObject({ entry: { id: "example:application:sample" } });

    // Newer platform release: market-builtins.json declares example:application:sample as built-in.
    writeFileSync(join(tempDir, "market-builtins.json"), JSON.stringify({
      builtins: [{
        id: "example:application:sample",
        kind: "application",
        builtinId: "sample",
        handoff: "Use the built-in Sample application; existing entries continue at /applications/sample.",
      }],
    }));
    const newBrowse = await browseMarketCatalog(readerCreds, { source: "public" }, deps);
    expect(newBrowse.items.map(item => item.id)).toEqual(["example:skill:helper"]);
    await expect(readMarketCatalogEntry(readerCreds, { source: "public", id: "example:application:sample" }, deps))
      .rejects.toMatchObject({ status: 404, code: "MARKET_ENTRY_NOT_FOUND" });
    await expect(applyMarketFromSource(caller, {
      operation: "install",
      source: "public",
      artifact: { id: "example:application:sample", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:application:sample", version: "1.0.0" }],
    }, deps)).rejects.toMatchObject({ status: 409, code: "MARKET_BUILTIN_INCLUDED" });
  });

  it("hides archived versions by default and expands them only on explicit version selection", async () => {
    const v1 = buildArtifact({ id: "example:application:demo", kind: "application", version: "1.0.0", source: "public" });
    const v2 = buildArtifact({ id: "example:application:demo", kind: "application", version: "2.0.0", source: "public" });
    const mergedEntry = {
      ...v2.entry,
      versions: [{ ...v2.entry.versions[0]!, archived: true }, v1.entry.versions[0]!],
    };
    const index: MarketIndex = { source: "public", entries: [mergedEntry] };
    const deps = {
      env: makeEnv({ includePrivate: false }),
      fetch: mockFetch(async () => new Response(JSON.stringify(index), { status: 200 })),
    };

    const defaultVersions = await readMarketCatalogVersions(readerCreds, { source: "public", id: "example:application:demo" }, deps);
    expect(defaultVersions.versions.map(item => item.version)).toEqual(["1.0.0"]);
    expect(panelRecordListSchema.parse(marketCatalogVersionRows(defaultVersions, "en"))).toHaveLength(1);

    const allVersions = await readMarketCatalogVersions(readerCreds, {
      source: "public", id: "example:application:demo", includeArchived: true,
    }, deps);
    expect(allVersions.versions.map(item => ({ version: item.version, archived: item.archived }))).toEqual([
      { version: "2.0.0", archived: true },
      { version: "1.0.0", archived: false },
    ]);

    const detail = await readMarketCatalogEntry(readerCreds, { source: "public", id: "example:application:demo" }, deps);
    expect(panelRecordSchema.parse(marketCatalogEntryRecord(detail, "en")).outputs).toMatchObject({
      version: "1.0.0", hasArchivedVersions: true, archived: false, installSupported: true,
    });
  });

  it("fetches exact coordinates, re-verifies artifacts, passes acquisition=source to MarketInstaller, and rejects tampered bytes", async () => {
    const app = buildArtifact({ id: "example:application:demo", kind: "application", version: "1.0.0", source: "public" });
    const index: MarketIndex = { source: "public", entries: [app.entry] };
    const applySpy = vi.spyOn(marketInstaller, "apply").mockResolvedValue({ completed: [] });

    const goodFetch = mockFetch(async input => {
      const url = String(input);
      if (url.endsWith("/index.json")) return new Response(JSON.stringify(index), { status: 200 });
      if (url.endsWith(app.entry.versions[0]!.artifact.path)) return binaryResponse(app.bytes);
      return new Response("missing", { status: 404 });
    });

    await applyMarketFromSource(caller, {
      operation: "install",
      source: "public",
      artifact: { id: "example:application:demo", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:application:demo", version: "1.0.0" }],
    }, { env: makeEnv({ includePrivate: false }), fetch: goodFetch });

    expect(applySpy).toHaveBeenCalledWith(
      expect.objectContaining({ userId: "admin-1", scope: domainScope }),
      { operation: "install", artifact: { id: "example:application:demo", version: "1.0.0" }, choices: undefined },
      [expect.objectContaining({ manifest: expect.objectContaining({ id: "example:application:demo", version: "1.0.0" }) })],
      "source",
    );

    const tamperedFetch = mockFetch(async input => {
      const url = String(input);
      if (url.endsWith("/index.json")) return new Response(JSON.stringify(index), { status: 200 });
      return binaryResponse(Buffer.from("corrupted-zip"));
    });
    await expect(applyMarketFromSource(caller, {
      operation: "install",
      source: "public",
      artifact: { id: "example:application:demo", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:application:demo", version: "1.0.0" }],
    }, { env: makeEnv({ includePrivate: false }), fetch: tamperedFetch })).rejects.toMatchObject({
      status: 502, code: "MARKET_ARTIFACT_INVALID",
    });

    // Shifted snapshot where the chosen coordinate is no longer in the index.
    const emptyFetch = mockFetch(async () => new Response(JSON.stringify({ source: "public", entries: [] }), { status: 200 }));
    await expect(applyMarketFromSource(caller, {
      operation: "install",
      source: "public",
      artifact: { id: "example:application:demo", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:application:demo", version: "1.0.0" }],
    }, { env: makeEnv({ includePrivate: false }), fetch: emptyFetch })).rejects.toMatchObject({
      status: 409, code: "MARKET_SOURCE_SNAPSHOT_CHANGED",
    });
  });

  it("enforces offline bundle boundaries (max 16 files and 256 MiB total) and reports cross-scope prerequisites", async () => {
    const depInputs = Array.from({ length: 16 }, (_, index) => ({
      type: "package", key: `dep-${index}`, title: `Dep ${index}`, required: true,
      id: `example:skill:dep-${index}`, versionRange: "^1.0.0",
      scopes: index === 0 ? ["deployment"] : ["domain"],
      uses: ["main"], usePoints: ["run"],
    }));
    const root = buildArtifact({
      id: "example:application:large", kind: "application", version: "1.0.0", source: "public", inputs: depInputs,
    });
    const deps = Array.from({ length: 16 }, (_, index) =>
      buildArtifact({ id: `example:skill:dep-${index}`, kind: "skill", version: "1.0.0", source: "public" }));
    const index: MarketIndex = { source: "public", entries: [root.entry, ...deps.map(item => item.entry)] };
    const fetchMock = mockFetch(async () => new Response(JSON.stringify(index), { status: 200 }));

    const plan = await computeMarketCatalogPlan(readerCreds, {
      source: "public", id: "example:application:large", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: false }), fetch: fetchMock });
    expect(plan.steps).toHaveLength(17);
    expect(plan.tooManyFiles).toBe(true);
    expect(plan.crossScopeSteps).toEqual([{ id: "example:skill:dep-0", version: "1.0.0", scope: "deployment" }]);

    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:application:large", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: false }), fetch: fetchMock })).rejects.toMatchObject({
      status: 409, code: "MARKET_BUNDLE_TOO_MANY_FILES",
      message: expect.stringContaining("17"),
    });

    // Exceeding 256 MiB via Content-Length is rejected at the response boundary with the total limit.
    const single = buildArtifact({ id: "example:application:big", kind: "application", version: "1.0.0", source: "public" });
    const bigIndex: MarketIndex = { source: "public", entries: [single.entry] };
    const oversizedFetch = mockFetch(async input => {
      if (String(input).endsWith("/index.json")) return new Response(JSON.stringify(bigIndex), { status: 200 });
      return new Response(new Uint8Array(0), {
        status: 200, headers: { "Content-Length": String(MARKET_PACKAGE_BYTE_LIMIT + 1) },
      });
    });
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:application:big", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: false }), fetch: oversizedFetch })).rejects.toMatchObject({
      status: 413, code: "MARKET_BUNDLE_TOO_LARGE", details: { maxBytes: MARKET_PACKAGE_BYTE_LIMIT },
    });

    // Cumulative remaining budget is enforced at the response boundary on the second artifact and reports total maxBytes.
    const dep = buildArtifact({ id: "example:skill:dep", kind: "skill", version: "1.0.0", source: "public" });
    const appWithDep = buildArtifact({
      id: "example:application:with-dep", kind: "application", version: "1.0.0", source: "public",
      inputs: [{
        type: "package", key: "dep", title: "Dep", required: true,
        id: "example:skill:dep", versionRange: "^1.0.0", scopes: ["domain"], uses: ["main"], usePoints: ["run"],
      }],
    });
    const pairIndex: MarketIndex = { source: "public", entries: [appWithDep.entry, dep.entry] };
    const pairFetch = mockFetch(async input => {
      const url = String(input);
      if (url.endsWith("/index.json")) return new Response(JSON.stringify(pairIndex), { status: 200 });
      if (url.endsWith(dep.entry.versions[0]!.artifact.path)) return binaryResponse(dep.bytes);
      // Remaining budget is strictly less than MARKET_PACKAGE_BYTE_LIMIT; declare a response equal to MARKET_PACKAGE_BYTE_LIMIT.
      return new Response(new Uint8Array(0), {
        status: 200, headers: { "Content-Length": String(MARKET_PACKAGE_BYTE_LIMIT) },
      });
    });
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:application:with-dep", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: false }), fetch: pairFetch })).rejects.toMatchObject({
      status: 413, code: "MARKET_BUNDLE_TOO_LARGE", details: { maxBytes: MARKET_PACKAGE_BYTE_LIMIT },
    });
  });

  it("requires explicit target platform version when build metadata is invalid and refuses missing explicit versions", async () => {
    const app = buildArtifact({ id: "example:application:demo", kind: "application", version: "1.0.0", source: "public" });
    const index: MarketIndex = { source: "public", entries: [app.entry] };
    const deps = {
      env: makeEnv({ includePrivate: false }),
      fetch: mockFetch(async () => new Response(JSON.stringify(index), { status: 200 })),
    };

    // Invalid build version must not fall back to 5.0.0.
    writeFileSync(join(tempDir, "build-info.json"), JSON.stringify({ version: "unversioned", sources: [] }));
    const missingBuildForm = panelFormDescriptionSchema.parse(
      await prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:application:demo" }, {}, deps),
    );
    expect(missingBuildForm.values.platformVersion).toBe("");
    expect(missingBuildForm.errors).toContainEqual(expect.objectContaining({ field: "/platformVersion" }));

    // Providing an explicit target platform version succeeds.
    const explicitPlatformForm = panelFormDescriptionSchema.parse(
      await prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:application:demo" }, { platformVersion: "5.1.0" }, deps),
    );
    expect(explicitPlatformForm.values.platformVersion).toBe("5.1.0");
    expect(explicitPlatformForm.errors).toEqual([]);

    // Explicit missing version rejects instead of falling back to the default release.
    writeFileSync(join(tempDir, "build-info.json"), JSON.stringify({ version: "5.0.0", sources: [] }));
    await expect(readMarketCatalogEntry(readerCreds, { source: "public", id: "example:application:demo", version: "9.9.9" }, deps))
      .rejects.toMatchObject({ status: 404, code: "MARKET_VERSION_NOT_FOUND" });
    await expect(prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:application:demo" }, { version: "9.9.9" }, deps))
      .rejects.toMatchObject({ status: 404, code: "MARKET_VERSION_NOT_FOUND" });
    await expect(prepareMarketSourceForm(caller, { source: "public", id: "example:application:demo", version: "9.9.9" }, {}, deps))
      .rejects.toMatchObject({ status: 404, code: "MARKET_VERSION_NOT_FOUND" });
    await expect(prepareMarketSourceForm(caller, { source: "public", id: "example:application:demo" }, { version: "9.9.9" }, deps))
      .rejects.toMatchObject({ status: 404, code: "MARKET_VERSION_NOT_FOUND" });
  });

  it("enforces market.read / market.change and owner capability boundaries", async () => {
    const skill = buildArtifact({ id: "example:skill:only-bundle", kind: "skill", version: "1.0.0", source: "public" });
    const index: MarketIndex = { source: "public", entries: [skill.entry] };
    const fetchMock = mockFetch(async input => {
      if (String(input).endsWith("/index.json")) return new Response(JSON.stringify(index), { status: 200 });
      return binaryResponse(skill.bytes);
    });
    const deps = { env: makeEnv({ includePrivate: false }), fetch: fetchMock };

    // Read-only reader can browse, plan, and download bundle, but cannot install.
    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: false, scope: domainScope, installations: [],
    });
    const catalog = await browseMarketCatalog(readerCreds, { source: "public" }, deps);
    expect(catalog.items[0]).toMatchObject({ id: "example:skill:only-bundle", installSupported: false });
    const rows = panelRecordListSchema.parse(marketCatalogRows(catalog.items, catalog.canChange, "en"));
    expect(rows[0]!.fields.installSupported).toBe(false);
    const planForm = panelFormDescriptionSchema.parse(
      await prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:skill:only-bundle" }, {}, deps),
    );
    expect(planForm.save.operation).toBe("market.downloadBundle");
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:skill:only-bundle", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, deps)).resolves.toMatchObject({ mime: "application/zip" });
    await expect(applyMarketFromSource(caller, {
      operation: "install", source: "public",
      artifact: { id: "example:skill:only-bundle", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:skill:only-bundle", version: "1.0.0" }],
    }, deps)).rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });

    // Even with market.change, non-application kinds without an owner cannot be installed.
    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: true, scope: domainScope, installations: [],
    });
    await expect(applyMarketFromSource(caller, {
      operation: "install", source: "public",
      artifact: { id: "example:skill:only-bundle", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:skill:only-bundle", version: "1.0.0" }],
    }, deps)).rejects.toMatchObject({ status: 422, code: "MARKET_OWNER_UNAVAILABLE" });

    // Without market.read, browse and download are refused.
    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: false, canChange: true, scope: domainScope, installations: null,
    });
    await expect(browseMarketCatalog(readerCreds, { source: "public" }, deps))
      .rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:skill:only-bundle", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, deps)).rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });

    // Panel operation availability exposes owner-unavailable refusal on non-application rows.
    const { marketPanelOperations } = await import("../panel-capability");
    const applySource = marketPanelOperations.find(op => op.handlerRef === "market.applySource")!;
    expect(applySource.availability?.refuse({
      shared: undefined,
      facts: applySource.availability.row!(rows[0]!),
      target: null,
      params: {},
      locale: "en",
    })).toBeDefined();
    expect(applySource.availability?.refuse({
      shared: undefined,
      facts: { change: true, installSupported: false, kind: "skill", installUnavailableReason: "No market owner supports skill" },
      target: null,
      params: {},
      locale: "en",
    })).toEqual({ reason: "No market owner supports skill" });
  });

  it("keeps every panels.market.* locale key in sync across all 8 locales", () => {
    const marketEntries = (messages: Record<string, unknown>) => Object.entries(messages)
      .filter((entry): entry is [string, string] => typeof entry[1] === "string" && entry[0].startsWith("panels.market."));
    const placeholders = (value: string) => value.match(/\{\w+\}/g)?.sort() ?? [];
    const expected = marketEntries(en);
    for (const [locale, messages] of Object.entries({ "zh-CN": zhCN, "zh-TW": zhTW, ja, ar, fr, de, it: italian })) {
      for (const [key, enValue] of expected) {
        const localized = (messages as Record<string, unknown>)[key];
        expect(typeof localized, `${locale}:${key}`).toBe("string");
        expect(String(localized).trim(), `${locale}:${key}`).not.toBe("");
        expect(placeholders(String(localized)), `${locale}:${key}`).toEqual(placeholders(enValue));
      }
    }
  });
});

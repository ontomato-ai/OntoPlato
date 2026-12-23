import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import AdmZip from "adm-zip";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  panelFormDescriptionSchema, panelRecordListSchema, panelRecordQuerySchema, panelRecordSchema,
} from "@ontomato/contracts/panel-projection";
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
  MARKET_DOMAIN_PANEL_UPLOAD_MAX_BYTES,
  preflightMarketSource, prepareMarketCatalogPlanForm, prepareMarketSourceForm, prepareMarketUpgradeForm,
  readMarketCatalogEntry, readMarketCatalogVersions, setMarketBundleByteLimitForTest,
} from "../catalog";
import { applicationMarketOwner } from "../../app-builder/market-owner";
import {
  createMarketPackage, MARKET_PACKAGE_BYTE_LIMIT,
  projectMarketIndexEntry, type MarketIndex, type MarketKind, type MarketSource,
} from "../manifest";
import {
  marketCatalogEntryRecord, marketCatalogQueryResult, marketCatalogVersionRows,
} from "../panel-rows";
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
  title?: string;
  inputs?: unknown[];
  provides?: string[];
  payload?: ReadonlyMap<string, Uint8Array>;
}) {
  const payload = options.payload ?? new Map<string, Uint8Array>([
    ["ontoplato-package.json", Buffer.from(JSON.stringify({ id: options.id, version: options.version }))],
  ]);
  const title = options.title ?? `Title ${options.id}`;
  const bytes = createMarketPackage(payload, {
    id: options.id,
    kind: options.kind,
    version: options.version,
    platformRange: options.platformRange ?? "^5.0.0",
    title,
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
      title,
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
  tempDir = mkdtempSync(join(tmpdir(), "ontoplato-market-s2-"));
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

describe("unified catalog browsing, source isolation, and one-line source errors", () => {
  it("merges configured public and private catalogs, surfaces installed status, and never leaks tokens or URLs", async () => {
    expect(marketSourcesAvailability(makeEnv({ includePrivate: false }))).toEqual({
      publicConfigured: true, privateConfigured: false,
    });

    const pubApp = buildArtifact({ id: "pub:application:alpha", kind: "application", version: "1.0.0", source: "public", title: "Alpha App" });
    const privApp = buildArtifact({ id: "corp:application:private-app", kind: "application", version: "1.0.0", source: "private", title: "Beta Private App" });
    const artifactPath = privApp.entry.versions[0]!.artifact.path;
    const publicIndex: MarketIndex = { source: "public", entries: [pubApp.entry] };
    const privateIndex: MarketIndex = { source: "private", entries: [privApp.entry] };

    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true,
      canChange: true,
      scope: domainScope,
      installations: [{
        instanceId: "00000000-0000-4000-8000-000000000011",
        id: "pub:application:alpha",
        title: "Alpha App",
        version: "1.0.0",
        platformRange: "^5.0.0",
        checksum: "sha256:" + "1".repeat(64),
        sourceLevel: "public",
        acquisition: "source",
        scope: domainScope,
        inputs: {},
        products: [{ kind: "APPLICATION", id: "app-alpha", version: "1.0.0", ownership: "installed" }],
        grants: [],
      }],
    });

    const seenHeaders: Array<{ url: string; token: string | null }> = [];
    const fetchMock = mockFetch(async (input, init) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      seenHeaders.push({ url, token: headers.get("DEPLOY-TOKEN") });
      if (url === `${PUBLIC_ORIGIN}/market-index/index.json`) {
        return new Response(JSON.stringify(publicIndex), { status: 200 });
      }
      if (url.endsWith("/index.json")) {
        return new Response(JSON.stringify(privateIndex), { status: 200 });
      }
      if (url.startsWith(`${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/market-`)) {
        return new Response(null, { status: 302, headers: { Location: `${CDN_ORIGIN}/signed/package.zip` } });
      }
      if (url === `${CDN_ORIGIN}/signed/package.zip`) {
        return binaryResponse(privApp.bytes);
      }
      return new Response("not found", { status: 404 });
    });

    const env = makeEnv({ includePrivate: true, tokenFile });
    const deps = { env, fetch: fetchMock };

    const merged = await browseMarketCatalog(readerCreds, {}, deps);
    expect(merged.diagnostics).toEqual([]);
    expect(merged.items.map(item => ({ source: item.source, id: item.id, installedCount: item.installedCount, installedVersion: item.installedVersion }))).toEqual([
      { source: "public", id: "pub:application:alpha", installedCount: 1, installedVersion: "1.0.0" },
      { source: "private", id: "corp:application:private-app", installedCount: 0, installedVersion: undefined },
    ]);

    const queryResult = panelRecordQuerySchema.parse(
      marketCatalogQueryResult(merged.items, merged.canChange, merged.diagnostics, "en"),
    );
    expect(queryResult.total).toBe(2);
    expect(queryResult.rows[0]?.fields.installed).toBe(true);
    expect(queryResult.rows[0]?.fields.installedSummary).toBe("Installed: 1.0.0");

    // Filtering by source still works; unconfigured private returns empty cleanly without error.
    const privateOnly = await browseMarketCatalog(readerCreds, { source: "private" }, deps);
    expect(privateOnly.items.map(item => item.id)).toEqual(["corp:application:private-app"]);
    const unconfiguredPrivate = await browseMarketCatalog(readerCreds, { source: "private" }, {
      env: makeEnv({ includePrivate: false }),
      fetch: fetchMock,
    });
    expect(unconfiguredPrivate.items).toEqual([]);
    expect(unconfiguredPrivate.diagnostics).toEqual([]);

    // Downloading a private bundle never forwards DEPLOY-TOKEN across origins.
    seenHeaders.length = 0;
    const bundle = await downloadMarketBundle(readerCreds, {
      source: "private", id: "corp:application:private-app", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: true, tokenFile, publicDisabled: true }), fetch: fetchMock });
    expect(seenHeaders).toEqual([
      { url: `${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/market-index/1.0.0/index.json`, token: SECRET_TOKEN },
      { url: `${PRIVATE_ORIGIN}/api/v4/projects/1/packages/generic/${artifactPath}`, token: SECRET_TOKEN },
      { url: `${CDN_ORIGIN}/signed/package.zip`, token: null },
    ]);
    expect(new AdmZip(bundle.bytes).getEntries().map(entry => entry.entryName)).toEqual([
      "01-corp-application-private-app-1.0.0.zip",
    ]);

    // None of the payloads expose upstream URLs, artifact paths, or tokens.
    const entryDetail = await readMarketCatalogEntry(readerCreds, { source: "private", id: "corp:application:private-app" }, deps);
    const versions = await readMarketCatalogVersions(readerCreds, { source: "private", id: "corp:application:private-app" }, deps);
    const plan = await computeMarketCatalogPlan(readerCreds, {
      source: "private", id: "corp:application:private-app", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, deps);
    const planForm = await prepareMarketCatalogPlanForm(readerCreds, { source: "private", id: "corp:application:private-app" }, {}, deps);
    for (const payload of [
      JSON.stringify(queryResult),
      JSON.stringify(entryDetail),
      JSON.stringify(marketCatalogEntryRecord(entryDetail, "en")),
      JSON.stringify(versions),
      JSON.stringify(marketCatalogVersionRows(versions, "en")),
      JSON.stringify(plan),
      JSON.stringify(planForm),
      bundle.bytes.toString("latin1"),
    ]) {
      expect(payload).not.toContain(SECRET_TOKEN);
      expect(payload).not.toContain(PRIVATE_ORIGIN);
      expect(payload).not.toContain(CDN_ORIGIN);
      expect(payload).not.toContain(artifactPath);
    }
  });

  it("shows readable items alongside one-line source errors when one source fails without leaking secrets", async () => {
    const pubApp = buildArtifact({ id: "pub:application:demo", kind: "application", version: "1.0.0", source: "public" });
    const env = makeEnv({ includePrivate: true, tokenFile });
    const timeoutErr = Object.assign(new Error("The operation was aborted due to timeout"), { name: "TimeoutError" });

    const partial = await browseMarketCatalog(readerCreds, {}, {
      env,
      fetch: mockFetch(async input => {
        if (String(input).startsWith(PUBLIC_ORIGIN)) {
          return new Response(JSON.stringify({ source: "public", entries: [pubApp.entry] }), { status: 200 });
        }
        throw timeoutErr;
      }),
    });
    expect(partial.items.map(item => item.id)).toEqual(["pub:application:demo"]);
    expect(partial.diagnostics).toEqual(["Private source: Timed out while reading the market source."]);

    const queryResult = panelRecordQuerySchema.parse(
      marketCatalogQueryResult(partial.items, partial.canChange, partial.diagnostics, "en"),
    );
    expect(queryResult.diagnostics).toEqual(["Private source: Timed out while reading the market source."]);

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

    for (const failure of [authResult, badFormatResult, badConfigResult]) {
      if (!failure.ok && failure.configured) {
        expect(failure.reason).not.toContain(PRIVATE_ORIGIN);
        expect(failure.reason).not.toContain(PUBLIC_ORIGIN);
        expect(failure.reason).not.toContain(SECRET_TOKEN);
        expect(failure.reason).not.toContain(tempDir);
      }
    }
  });
});

describe("catalog details, archived lookup, direct upgrade, and data cleanup", () => {
  it("hides a built-in market ID on the version that includes it and exposes it on an older version", async () => {
    const app = buildArtifact({ id: "example:application:sample", kind: "application", version: "1.0.0", source: "public" });
    const skill = buildArtifact({ id: "example:skill:helper", kind: "skill", version: "1.0.0", source: "public" });
    const index: MarketIndex = { source: "public", entries: [app.entry, skill.entry] };
    const deps = {
      env: makeEnv({ includePrivate: false }),
      fetch: mockFetch(async () => new Response(JSON.stringify(index), { status: 200 })),
    };

    writeFileSync(join(tempDir, "market-builtins.json"), JSON.stringify({ builtins: [] }));
    const oldBrowse = await browseMarketCatalog(readerCreds, {}, deps);
    expect(oldBrowse.items.map(item => item.id).sort()).toEqual(["example:application:sample", "example:skill:helper"]);
    await expect(readMarketCatalogEntry(readerCreds, { source: "public", id: "example:application:sample" }, deps))
      .resolves.toMatchObject({ entry: { id: "example:application:sample" } });

    writeFileSync(join(tempDir, "market-builtins.json"), JSON.stringify({
      builtins: [{
        id: "example:application:sample",
        kind: "application",
        builtinId: "sample",
        handoff: "Use the built-in Sample application; existing entries continue at /applications/sample.",
      }],
    }));
    const newBrowse = await browseMarketCatalog(readerCreds, {}, deps);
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

  it("hides archived-only entries by default, reveals them on exact ID search, and separates recommended vs other versions", async () => {
    const v1 = buildArtifact({ id: "example:application:demo", kind: "application", version: "1.0.0", source: "public" });
    const v2 = buildArtifact({ id: "example:application:demo", kind: "application", version: "2.0.0", source: "public" });
    const archivedOnly = buildArtifact({ id: "example:application:retired", kind: "application", version: "0.9.0", source: "public" });
    const demoEntry = {
      ...v2.entry,
      versions: [{ ...v2.entry.versions[0]!, archived: true }, v1.entry.versions[0]!],
    };
    const retiredEntry = {
      ...archivedOnly.entry,
      versions: [{ ...archivedOnly.entry.versions[0]!, archived: true }],
    };
    const index: MarketIndex = { source: "public", entries: [demoEntry, retiredEntry] };
    const deps = {
      env: makeEnv({ includePrivate: false }),
      fetch: mockFetch(async () => new Response(JSON.stringify(index), { status: 200 })),
    };

    const defaultBrowse = await browseMarketCatalog(readerCreds, {}, deps);
    expect(defaultBrowse.items.map(item => item.id)).toEqual(["example:application:demo"]);

    // Exact package ID search surfaces archived-only entries without a global archived toggle.
    const exactBrowse = await browseMarketCatalog(readerCreds, { search: "example:application:retired" }, deps);
    expect(exactBrowse.items.map(item => ({ id: item.id, archived: item.archived }))).toEqual([
      { id: "example:application:retired", archived: true },
    ]);

    // catalogVersions returns all versions with recommended vs other grouping.
    const allVersions = await readMarketCatalogVersions(readerCreds, { source: "public", id: "example:application:demo" }, deps);
    expect(allVersions.versions.map(item => ({ version: item.version, archived: item.archived, recommended: item.recommended }))).toEqual([
      { version: "2.0.0", archived: true, recommended: false },
      { version: "1.0.0", archived: false, recommended: true },
    ]);
    const versionRows = panelRecordListSchema.parse(marketCatalogVersionRows(allVersions, "en"));
    expect(versionRows.map(row => ({ version: row.fields.version, group: row.fields.group, status: row.fields.status }))).toEqual([
      { version: "2.0.0", group: "other", status: "archived" },
      { version: "1.0.0", group: "recommended", status: "recommended" },
    ]);

    const detail = await readMarketCatalogEntry(readerCreds, { source: "public", id: "example:application:demo" }, deps);
    expect(panelRecordSchema.parse(marketCatalogEntryRecord(detail, "en")).outputs).toMatchObject({
      version: "1.0.0", hasArchivedVersions: true, archived: false, hasOtherVersions: true, installed: false, installedCount: 0,
    });
  });

  it("rejects explicitly requested non-existent versions and requires explicit target platform when build version is unreadable", async () => {
    const app = buildArtifact({ id: "example:application:demo", kind: "application", version: "1.0.0", source: "public" });
    const index: MarketIndex = { source: "public", entries: [app.entry] };
    const deps = {
      env: makeEnv({ includePrivate: false }),
      fetch: mockFetch(async input => {
        if (String(input).endsWith("/index.json")) return new Response(JSON.stringify(index), { status: 200 });
        return binaryResponse(app.bytes);
      }),
    };

    // Missing explicit version fails directly instead of falling back to default version.
    await expect(prepareMarketCatalogPlanForm(readerCreds, {
      source: "public", id: "example:application:demo", version: "9.9.9",
    }, { version: "1.0.0" }, deps)).rejects.toMatchObject({ status: 404, code: "MARKET_VERSION_NOT_FOUND" });
    await expect(prepareMarketSourceForm(caller, {
      source: "public", id: "example:application:demo", version: "9.9.9",
    }, { version: "1.0.0" }, deps)).rejects.toMatchObject({ status: 404, code: "MARKET_VERSION_NOT_FOUND" });

    // Offline plan form omits showArchived, includeOptional, scope dropdown, pins, and duplicate visible version picker.
    const validPlanForm = panelFormDescriptionSchema.parse(
      await prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:application:demo" }, {}, deps),
    );
    expect(validPlanForm.fields.filter(field => field.control.kind !== "hidden").map(field => field.path)).toEqual([
      "/platformVersion",
    ]);
    expect(validPlanForm.values).toEqual({
      source: "public", id: "example:application:demo", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    });

    // Unreadable build version requires explicit target platform version instead of falling back to 5.0.0.
    writeFileSync(join(tempDir, "build-info.json"), JSON.stringify({ version: "dev", sources: [] }));
    const missingBuildForm = panelFormDescriptionSchema.parse(
      await prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:application:demo" }, {}, deps),
    );
    expect(missingBuildForm.values.platformVersion).toBe("");
    expect(missingBuildForm.errors).toEqual([
      expect.objectContaining({ field: "/platformVersion", code: "required" }),
    ]);

    // Supplying an explicit platform version computes the plan normally.
    const explicitPlatformForm = panelFormDescriptionSchema.parse(
      await prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:application:demo" }, {
        platformVersion: "5.0.0",
      }, deps),
    );
    expect(explicitPlatformForm.errors).toEqual([]);
    expect(explicitPlatformForm.sections?.some(section => section.key === "step:example:application:demo")).toBe(true);
  });

  it("prepares direct instance upgrades by market ID across configured sources without cross-page upgrade mode", async () => {
    const v1 = buildArtifact({ id: "corp:application:demo", kind: "application", version: "1.0.0", source: "private" });
    const v2 = buildArtifact({ id: "corp:application:demo", kind: "application", version: "2.0.0", source: "public", platformRange: "^5.0.0" });
    const v3 = buildArtifact({ id: "corp:application:demo", kind: "application", version: "3.0.0", source: "public", platformRange: "^6.0.0" });
    const instanceId = "00000000-0000-4000-8000-000000000022";
    const installation = {
      instanceId,
      id: "corp:application:demo",
      title: "Demo App",
      version: "1.0.0",
      platformRange: "^5.0.0",
      checksum: "sha256:" + "2".repeat(64),
      sourceLevel: "private" as const,
      acquisition: "file" as const, // Originally installed from file; upgrade still finds candidates by market ID.
      scope: domainScope,
      inputs: {
        record: { id: "invoice", scope: domainScope, inputType: "OBJECT_TYPE" },
      },
      products: [{ kind: "APPLICATION", id: "app-demo", version: "1.0.0", ownership: "installed" as const }],
      grants: [],
    };
    vi.spyOn(installationStore.javaMarketInstallations, "get").mockResolvedValue(installation);
    vi.spyOn(marketInstaller, "preflight").mockResolvedValue([{
      artifact: { id: "corp:application:demo", version: "2.0.0" },
      title: "Demo App",
      description: "Description corp:application:demo",
      scope: domainScope,
      issues: [],
      impacts: [],
      inputs: [{
        key: "record",
        title: "Record type",
        type: "site",
        required: true,
        usePoints: ["table"],
        candidates: [{ label: "Invoices", target: { id: "invoice", scope: domainScope } }],
        selected: { id: "invoice", scope: domainScope },
      }],
    }]);

    const publicIndex: MarketIndex = {
      source: "public",
      entries: [{ ...v3.entry, versions: [v3.entry.versions[0]!, v2.entry.versions[0]!] }],
    };
    const privateIndex: MarketIndex = { source: "private", entries: [v1.entry] };
    const deps = {
      env: makeEnv({ includePrivate: true, tokenFile }),
      fetch: mockFetch(async input => {
        const url = String(input);
        if (url === `${PUBLIC_ORIGIN}/market-index/index.json`) return new Response(JSON.stringify(publicIndex), { status: 200 });
        if (url.endsWith("/index.json")) return new Response(JSON.stringify(privateIndex), { status: 200 });
        if (url.endsWith(v2.entry.versions[0]!.artifact.path)) return binaryResponse(v2.bytes);
        return new Response("missing", { status: 404 });
      }),
    };

    const form = panelFormDescriptionSchema.parse(await prepareMarketUpgradeForm(caller, instanceId, {}, deps));
    expect(form.save.operation).toBe("market.applySource");
    expect(form.values).toMatchObject({
      source: "public",
      id: "corp:application:demo",
      version: "2.0.0",
      instanceId,
      coordinates: [{ source: "public", id: "corp:application:demo", version: "2.0.0" }],
    });
    expect(form.sections?.[0]?.hint).toContain("Current version: 1.0.0 · Recommended version: 2.0.0");
    // Incompatible 3.0.0 is disabled with platform requirement explanation; 2.0.0 is recommended.
    const versionField = form.fields.find(field => field.path === "/version")!;
    expect(versionField.control.kind === "select" ? versionField.control.options : []).toEqual([
      expect.objectContaining({ value: "3.0.0", disabled: true, disabledReason: "Requires platform ^6.0.0" }),
      expect.objectContaining({ value: "2.0.0", disabled: false }),
    ]);
    // Valid reused input is collapsed; audience is omitted on upgrade.
    expect(form.fields.find(field => field.label === "Record type")?.advanced).toBe(true);
    expect(form.fields.some(field => field.path === "/audience")).toBe(false);

    // Explicitly requesting a non-existent upgrade version fails with 404 instead of falling back.
    await expect(prepareMarketUpgradeForm(caller, instanceId, { version: "9.9.9" }, deps))
      .rejects.toMatchObject({ status: 404, code: "MARKET_VERSION_NOT_FOUND" });

    // When already at latest version, explains clearly while keeping file upgrade available.
    vi.spyOn(installationStore.javaMarketInstallations, "get").mockResolvedValue({ ...installation, version: "3.0.0" });
    const latestForm = panelFormDescriptionSchema.parse(await prepareMarketUpgradeForm(caller, instanceId, {}, deps));
    expect(latestForm.sections?.[0]?.hint).toContain("Already at the latest available version (3.0.0)");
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

  it("enforces offline bundle boundaries (max 16 files, scope-specific 256/512 MiB ceilings, and outer ZIP overhead) and reports cross-scope prerequisites", async () => {
    const depInputs = Array.from({ length: 16 }, (_, index) => ({
      type: "package", key: `dep-${index}`, title: `Dep ${index}`, required: true,
      id: index === 0 ? "example:component-package:dep-0" : `example:skill:dep-${index}`, versionRange: "^1.0.0",
      scopes: index === 0 ? ["deployment"] : ["domain"],
      uses: ["main"], usePoints: ["run"],
    }));
    const root = buildArtifact({
      id: "example:application:large", kind: "application", version: "1.0.0", source: "public", inputs: depInputs,
    });
    const deps = Array.from({ length: 16 }, (_, index) =>
      buildArtifact({
        id: index === 0 ? "example:component-package:dep-0" : `example:skill:dep-${index}`,
        kind: index === 0 ? "component-package" : "skill",
        version: "1.0.0",
        source: "public",
      }));
    const index: MarketIndex = { source: "public", entries: [root.entry, ...deps.map(item => item.entry)] };
    const fetchMock = mockFetch(async () => new Response(JSON.stringify(index), { status: 200 }));

    const plan = await computeMarketCatalogPlan(readerCreds, {
      source: "public", id: "example:application:large", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: false }), fetch: fetchMock });
    expect(plan.steps).toHaveLength(17);
    expect(plan.tooManyFiles).toBe(true);
    expect(plan.maxBytes).toBe(MARKET_DOMAIN_PANEL_UPLOAD_MAX_BYTES);
    expect(plan.crossScopeSteps).toEqual([{ id: "example:component-package:dep-0", version: "1.0.0", scope: "deployment" }]);

    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:application:large", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: false }), fetch: fetchMock })).rejects.toMatchObject({
      status: 409, code: "MARKET_BUNDLE_TOO_MANY_FILES",
      message: expect.stringContaining("17"),
    });

    // Domain scope caps offline bundles at 256 MiB (matching the Application gallery panel upload ceiling).
    const depOne = buildArtifact({ id: "example:skill:dep-one", kind: "skill", version: "1.0.0", source: "public" });
    const appWithDep = buildArtifact({
      id: "example:application:big", kind: "application", version: "1.0.0", source: "public",
      inputs: [{
        type: "package", key: "dep", title: "Dep", required: true,
        id: "example:skill:dep-one", versionRange: "^1.0.0", scopes: ["domain"], uses: ["main"], usePoints: ["run"],
      }],
    });
    const bigIndex: MarketIndex = { source: "public", entries: [appWithDep.entry, depOne.entry] };
    const oversizedDomainFetch = mockFetch(async input => {
      const url = String(input);
      if (url.endsWith("/index.json")) return new Response(JSON.stringify(bigIndex), { status: 200 });
      if (url.endsWith(depOne.entry.versions[0]!.artifact.path)) return binaryResponse(depOne.bytes);
      return new Response(new Uint8Array(0), {
        status: 200, headers: { "Content-Length": String(MARKET_DOMAIN_PANEL_UPLOAD_MAX_BYTES) },
      });
    });
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:application:big", version: "1.0.0", platformVersion: "5.0.0", scope: "domain",
    }, { env: makeEnv({ includePrivate: false }), fetch: oversizedDomainFetch })).rejects.toMatchObject({
      status: 413,
      code: "MARKET_BUNDLE_TOO_LARGE",
      message: expect.stringContaining("256 MiB"),
      details: { maxBytes: MARKET_DOMAIN_PANEL_UPLOAD_MAX_BYTES },
    });

    // Deployment scope allows up to 512 MiB and rejects bundles exceeding 512 MiB.
    const engine = buildArtifact({
      id: "example:execution-engine-adapter:large-engine", kind: "execution-engine-adapter", version: "1.0.0", source: "public",
    });
    const deployIndex: MarketIndex = { source: "public", entries: [engine.entry] };
    const deployPlanFetch = mockFetch(async input => {
      const url = String(input);
      if (url.endsWith("/index.json")) return new Response(JSON.stringify(deployIndex), { status: 200 });
      return new Response(new Uint8Array(0), {
        status: 200, headers: { "Content-Length": String(MARKET_PACKAGE_BYTE_LIMIT + 1) },
      });
    });
    const deployPlan = await computeMarketCatalogPlan(readerCreds, {
      source: "public", id: "example:execution-engine-adapter:large-engine", version: "1.0.0", platformVersion: "5.0.0", scope: "deployment",
    }, { env: makeEnv({ includePrivate: false }), fetch: deployPlanFetch });
    expect(deployPlan.maxBytes).toBe(MARKET_PACKAGE_BYTE_LIMIT);
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:execution-engine-adapter:large-engine", version: "1.0.0", platformVersion: "5.0.0", scope: "deployment",
    }, { env: makeEnv({ includePrivate: false }), fetch: deployPlanFetch })).rejects.toMatchObject({
      status: 413,
      code: "MARKET_BUNDLE_TOO_LARGE",
      message: expect.stringContaining("512 MiB"),
      details: { maxBytes: MARKET_PACKAGE_BYTE_LIMIT },
    });

    // Final outer ZIP is also checked after packing so ZIP headers cannot push a downloaded bundle past the upload limit.
    const okDeployFetch = mockFetch(async input => {
      if (String(input).endsWith("/index.json")) return new Response(JSON.stringify(deployIndex), { status: 200 });
      return binaryResponse(engine.bytes);
    });
    setMarketBundleByteLimitForTest(engine.bytes.byteLength + 10);
    try {
      await expect(downloadMarketBundle(readerCreds, {
        source: "public", id: "example:execution-engine-adapter:large-engine", version: "1.0.0", platformVersion: "5.0.0", scope: "deployment",
      }, { env: makeEnv({ includePrivate: false }), fetch: okDeployFetch })).rejects.toMatchObject({
        status: 413,
        code: "MARKET_BUNDLE_TOO_LARGE",
        details: { maxBytes: engine.bytes.byteLength + 10 },
      });
    } finally {
      setMarketBundleByteLimitForTest(undefined);
    }
  });

  it("enforces market.read / market.change and owner capability boundaries", async () => {
    const plugin = buildArtifact({
      id: "example:execution-engine-adapter:only-bundle",
      kind: "execution-engine-adapter",
      version: "1.0.0",
      source: "public",
    });
    const index: MarketIndex = { source: "public", entries: [plugin.entry] };
    const fetchMock = mockFetch(async input => {
      if (String(input).endsWith("/index.json")) return new Response(JSON.stringify(index), { status: 200 });
      return binaryResponse(plugin.bytes);
    });
    const deps = { env: makeEnv({ includePrivate: false }), fetch: fetchMock };

    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: false, scope: domainScope, installations: [],
    });
    const catalog = await browseMarketCatalog(readerCreds, {}, deps);
    expect(catalog.items[0]).toMatchObject({ id: "example:execution-engine-adapter:only-bundle", installSupported: false });
    const query = panelRecordQuerySchema.parse(marketCatalogQueryResult(catalog.items, catalog.canChange, catalog.diagnostics, "en"));
    expect(query.rows[0]!.fields.installSupported).toBe(false);
    const planForm = panelFormDescriptionSchema.parse(
      await prepareMarketCatalogPlanForm(readerCreds, { source: "public", id: "example:execution-engine-adapter:only-bundle" }, {}, deps),
    );
    expect(planForm.save.operation).toBe("market.downloadBundle");
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:execution-engine-adapter:only-bundle", version: "1.0.0", platformVersion: "5.0.0", scope: "deployment",
    }, deps)).resolves.toMatchObject({ mime: "application/zip" });
    await expect(applyMarketFromSource(caller, {
      operation: "install", source: "public",
      artifact: { id: "example:execution-engine-adapter:only-bundle", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:execution-engine-adapter:only-bundle", version: "1.0.0" }],
    }, deps)).rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });

    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: true, scope: domainScope, installations: [],
    });
    await expect(applyMarketFromSource(caller, {
      operation: "install", source: "public",
      artifact: { id: "example:execution-engine-adapter:only-bundle", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:execution-engine-adapter:only-bundle", version: "1.0.0" }],
    }, deps)).rejects.toMatchObject({ status: 422, code: "MARKET_SCOPE_UNSUPPORTED" });

    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: true, scope: { kind: "deployment" }, installations: [],
    });
    vi.spyOn(installationStore.javaMarketInstallations, "list").mockResolvedValue({
      scope: { kind: "deployment" }, installations: [],
    });
    const deploymentCatalog = await browseMarketCatalog(readerCreds, {}, deps);
    expect(deploymentCatalog.items[0]).toMatchObject({
      id: "example:execution-engine-adapter:only-bundle",
      installSupported: true,
    });
    await expect(applyMarketFromSource(caller, {
      operation: "install", source: "public",
      artifact: { id: "example:execution-engine-adapter:only-bundle", version: "1.0.0" },
      coordinates: [{ source: "public", id: "example:execution-engine-adapter:only-bundle", version: "1.0.0" }],
    }, deps)).rejects.toMatchObject({ status: 400, code: "MARKET_PACKAGE_INVALID" });

    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: false, canChange: true, scope: domainScope, installations: null,
    });
    await expect(browseMarketCatalog(readerCreds, {}, deps))
      .rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });
    await expect(downloadMarketBundle(readerCreds, {
      source: "public", id: "example:execution-engine-adapter:only-bundle", version: "1.0.0", platformVersion: "5.0.0", scope: "deployment",
    }, deps)).rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });

    const { marketPanelOperations } = await import("../panel-capability");
    const applySource = marketPanelOperations.find(op => op.handlerRef === "market.applySource")!;
    expect(applySource.availability?.refuse({
      shared: undefined,
      facts: applySource.availability.row!(query.rows[0]!),
      target: null,
      params: {},
      locale: "en",
    })).toBeDefined();
    expect(applySource.availability?.refuse({
      shared: undefined,
      facts: { change: true, installSupported: false, kind: "execution-engine-adapter", installUnavailableReason: "No market owner supports execution-engine-adapter" },
      target: null,
      params: {},
      locale: "en",
    })).toEqual({ reason: "No market owner supports execution-engine-adapter" });
  });

  it("registers the declared market reads matching the platform read contracts", async () => {
    const { MARKET } = await import("@ontomato/contracts/market");
    const { productCatalogueTypes } = await import("@ontomato/contracts/read-owners/products");
    const { marketDataReads } = await import("../panel-capability");
    const declared = Object.keys(productCatalogueTypes[MARKET]!.reads ?? {}).sort();
    const registered = marketDataReads.filter(read => read.typeId === MARKET).map(read => read.method!).sort();
    expect(registered).toEqual(declared);
    expect(declared).toEqual([
      "access",
      "catalog",
      "catalogEntry",
      "catalogPlan",
      "catalogVersions",
      "inventory",
      "prepare",
      "prepareSource",
      "prepareUpgrade",
      "uninstallPreflight",
    ]);
    const prepareSourceDecl = productCatalogueTypes[MARKET]!.reads!.prepareSource;
    expect(prepareSourceDecl.parameterMode).toBe("fixed");
    if (prepareSourceDecl.parameterMode === "fixed") {
      expect(prepareSourceDecl.params).not.toHaveProperty("instanceId");
    }
    const catalogDecl = productCatalogueTypes[MARKET]!.reads!.catalog;
    expect(catalogDecl.parameterMode).toBe("fixed");
    if (catalogDecl.parameterMode === "fixed") {
      expect(catalogDecl.requiredParams).toBeUndefined();
      expect(catalogDecl.params).not.toHaveProperty("includeArchived");
      expect(catalogDecl.result.id).toBe("panelRecordQuery");
    }
  });

  it("populates localized fieldLabels on catalogEntry records for catalogSummary", async () => {
    const app = buildArtifact({ id: "example:application:crm", kind: "application", version: "1.0.0", source: "public" });
    const index: MarketIndex = { source: "public", entries: [app.entry] };
    const fetchMock = mockFetch(async () => new Response(JSON.stringify(index), { status: 200 }));
    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: true, scope: domainScope, installations: [],
    });
    const detail = await readMarketCatalogEntry(
      { ...readerCreds, locale: "zh-CN" },
      { source: "public", id: "example:application:crm" },
      { env: makeEnv({ includePrivate: false }), fetch: fetchMock },
    );
    const zhRecord = panelRecordSchema.parse(marketCatalogEntryRecord(detail, "zh-CN"));
    expect(zhRecord.fieldLabels).toEqual({
      source: "来源",
      kind: "类型",
      version: "版本",
      platformRange: "适用平台",
      compatible: "兼容性",
      installedSummary: "安装状态",
      maintainer: "维护方",
    });
    const enRecord = panelRecordSchema.parse(marketCatalogEntryRecord(detail, "en"));
    expect(enRecord.fieldLabels).toEqual({
      source: "Source",
      kind: "Kind",
      version: "Version",
      platformRange: "Platform range",
      compatible: "Compatibility",
      installedSummary: "Installation",
      maintainer: "Maintainer",
    });
  });

  it("returns created identity and affected types on market.apply so ObjectForm skips rereading consumed uploads", async () => {
    const { MARKET } = await import("@ontomato/contracts/market");
    const { APPLICATION } = await import("@ontomato/contracts/platform-object-types");
    const { marketPanelOperations } = await import("../panel-capability");
    const useCases = await import("../use-cases");
    const applyOp = marketPanelOperations.find(op => op.handlerRef === "market.apply")!;
    expect(applyOp.effect).toBe("write");
    const rootInstanceId = "11111111-1111-4111-8111-111111111111";
    const depInstanceId = "22222222-2222-4222-8222-222222222222";
    const applySpy = vi.spyOn(useCases, "applyMarket").mockResolvedValue({
      completed: [
        {
          installation: {
            instanceId: depInstanceId, id: "example:application:base", title: "Base", version: "1.0.0",
            platformRange: "^5.0.0", checksum: "sha256:" + "0".repeat(64), sourceLevel: "public", acquisition: "file",
            scope: domainScope, inputs: {}, products: [], grants: [],
          },
          restartRequired: false,
        },
        {
          installation: {
            instanceId: rootInstanceId, id: "example:application:sample", title: "Sample", version: "1.0.0",
            platformRange: "^5.0.0", checksum: "sha256:" + "1".repeat(64), sourceLevel: "public", acquisition: "file",
            scope: domainScope, inputs: {}, products: [], grants: [],
          },
          restartRequired: false,
        },
      ],
    });
    try {
      if (applyOp.effect !== "write" || applyOp.kind !== "action" || applyOp.targetInput !== undefined) {
        throw new Error("Expected untargeted write action");
      }
      const outcome = await applyOp.execute(
        { executor: { owner: { domainId: "tenant-a", userId: "admin-1" }, credentials: readerCreds } } as never,
        null,
        {
          packages: [{ bytes: Buffer.from("zip"), uploadId: "u1", filename: "a.zip", mime: "application/zip", size: 3 }],
          root: { id: "example:application:sample", version: "1.0.0" },
        },
        "intent-1",
      );
      expect(outcome).toMatchObject({
        kind: "success",
        created: { objectType: MARKET, primaryKey: rootInstanceId },
        affected: { objectTypes: [MARKET, APPLICATION] },
      });
    } finally {
      applySpy.mockRestore();
    }
  });

  it("reuses already-installed dependencies during online preflight and install even when their catalog version is archived (P1-5)", async () => {
    const comp = buildArtifact({
      id: "example:component-package:charts",
      kind: "component-package",
      version: "1.2.0",
      source: "public",
      provides: ["@example/charts:Chart"],
    });
    const archivedCompEntry = {
      ...comp.entry,
      versions: comp.entry.versions.map(release => ({ ...release, archived: true })),
    };
    const appInput = {
      key: "charts-pkg",
      title: "Charts",
      type: "package" as const,
      id: "example:component-package:charts",
      versionRange: "^1.0.0",
      scopes: ["deployment" as const, "domain" as const],
      uses: ["@example/charts:Chart"],
      required: true,
      usePoints: ["projections/chart.json#/componentId"],
    };
    const app = buildArtifact({
      id: "example:application:charts-app",
      kind: "application",
      version: "1.0.0",
      source: "public",
      inputs: [appInput],
    });
    const index: MarketIndex = { source: "public", entries: [archivedCompEntry, app.entry] };
    const fetchedUrls: string[] = [];
    const fetchMock = mockFetch(async input => {
      const url = String(input);
      fetchedUrls.push(url);
      if (url.endsWith("/index.json")) return new Response(JSON.stringify(index), { status: 200 });
      if (url.endsWith(`/${app.entry.versions[0]!.artifact.path}`)) return new Response(new Uint8Array(app.bytes), { status: 200 });
      return new Response("unexpected artifact download", { status: 404 });
    });
    const deps = { env: makeEnv({ includePrivate: false }), fetch: fetchMock };
    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: true, scope: domainScope, installations: [],
    });

    const installedTarget = {
      id: "@example/charts",
      scope: { kind: "deployment" as const },
      installationId: "99999999-9999-4999-8999-999999999999",
    };
    const candidatesSpy = vi.spyOn(applicationMarketOwner, "installedPackageCandidates").mockResolvedValue(
      new Map([["charts-pkg", [{
        target: installedTarget,
        label: "@example/charts (Deployment)",
        package: { id: "example:component-package:charts", version: "1.2.0", provides: ["@example/charts:Chart"] },
      }]]]),
    );
    const preflightSpy = vi.spyOn(marketInstaller, "preflight").mockResolvedValue([{
      artifact: { id: app.entry.id, version: "1.0.0" },
      title: app.entry.versions[0]!.title,
      description: app.entry.versions[0]!.description,
      scope: domainScope,
      inputs: [{
        key: "charts-pkg",
        title: "Charts",
        type: "package",
        required: true,
        usePoints: appInput.usePoints,
        candidates: [{ target: installedTarget, label: "@example/charts (Deployment)", version: "1.2.0" }],
        selected: installedTarget,
      }],
      issues: [],
      impacts: [],
    }]);
    const applySpy = vi.spyOn(marketInstaller, "apply").mockResolvedValue({
      completed: [{
        installation: {
          instanceId: "88888888-8888-4888-8888-888888888888",
          id: app.entry.id,
          title: app.entry.versions[0]!.title,
          version: "1.0.0",
          platformRange: "^5.0.0",
          checksum: "sha256:" + "0".repeat(64),
          sourceLevel: "public",
          acquisition: "source",
          scope: domainScope,
          inputs: {},
          products: [],
          grants: [],
        },
        restartRequired: false,
      }],
    });
    try {
      // Online preflight succeeds and downloads ONLY the application (never the archived installed dependency).
      const pre = await preflightMarketSource(caller, {
        operation: "install",
        source: "public",
        id: app.entry.id,
        version: "1.0.0",
      }, deps);
      expect(pre.coordinates).toEqual([{ source: "public", id: app.entry.id, version: "1.0.0" }]);
      expect(pre.plan[0]!.issues).toEqual([]);
      expect(candidatesSpy).toHaveBeenCalledTimes(1);
      expect(fetchedUrls.some(url => url.includes("component-package"))).toBe(false);

      // Online apply also succeeds with the exact same single-root coordinates.
      const applied = await applyMarketFromSource(caller, {
        operation: "install",
        source: "public",
        artifact: { id: app.entry.id, version: "1.0.0" },
        coordinates: pre.coordinates,
      }, deps);
      expect(applied.completed).toHaveLength(1);
      expect(applySpy).toHaveBeenCalledTimes(1);
      expect(preflightSpy).toHaveBeenCalledTimes(1);

      // Offline planning for another environment still requires expanding the full dependency graph independently.
      await expect(computeMarketCatalogPlan(readerCreds, {
        source: "public",
        id: app.entry.id,
        version: "1.0.0",
        platformVersion: "5.1.0",
        scope: "domain",
      }, deps)).rejects.toMatchObject({ status: 409, code: "MARKET_DEPENDENCY_CONFLICT" });
    } finally {
      candidatesSpy.mockRestore();
      preflightSpy.mockRestore();
      applySpy.mockRestore();
    }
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

import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ZodError } from "zod";
import { MARKET, type MarketInstallation } from "@ontomato/contracts/market";
import type { ProductPanelReadResponse } from "@ontomato/contracts/panel-host";
import { panelReadParameterSchemas, type PanelRecord, type PanelRecordQuery } from "@ontomato/contracts/panel-projection";
import { APPLICATION, platformObjectTypes, platformReadResultShapes } from "@ontomato/contracts/platform-object-types";
import { overrideContentPaths } from "../../../content/layout";
import { projectionDataReadOutcome } from "../../product-panels/data-reads";
import type { RegisteredDataReadContext } from "../../product-panels/registered-data-read";
import * as management from "../../../identity/management";
import * as appCatalogue from "../../product-panels/application-catalogue";
import * as currentPanels from "../../product-panels/current";
import * as domainComponentRead from "../../component-packages/domain-read";
import * as skillsView from "../../skills/view";
import * as firstPublication from "../../product-governance/authorization";
import * as marketExport from "../../app-builder/market-export";
import * as installationStore from "../installation-store";
import { createMarketPackage, projectMarketIndexEntry, type MarketIndex } from "../manifest";
import { marketDataReads } from "../panel-capability";
import { marketInstaller } from "../use-cases";

const PUBLIC_ORIGIN = "https://public.example.com";
const domainScope = { kind: "domain" as const, domainId: "tenant-a" };
const owner = { domainId: "tenant-a", userId: "admin-1" };
const credentials = { token: "reader-jwt", locale: "en" };

const INSTANCE_ID = "11111111-1111-4111-8111-111111111111";
const UPLOAD_ID = "22222222-2222-4222-8222-222222222222";

const sampleInstallation: MarketInstallation = {
  instanceId: INSTANCE_ID,
  id: "example:application:crm",
  title: "CRM Suite",
  version: "1.0.0",
  platformRange: "^5.0.0",
  checksum: "sha256:" + "1".repeat(64),
  sourceLevel: "public",
  acquisition: "source",
  scope: domainScope,
  inputs: {},
  products: [
    { kind: "APPLICATION", id: "app-crm", version: "1.0.0", ownership: "installed" },
    { kind: "SKILL", id: "managed-skill", version: "1.0.0", ownership: "installed" },
  ],
  grants: [],
};

function buildMarketArtifact(id: string, kind: "application" | "skill", version: string, title: string) {
  const payload = new Map<string, Uint8Array>([
    ["ontoplato-package.json", Buffer.from(JSON.stringify({ id, version }))],
  ]);
  const bytes = createMarketPackage(payload, {
    id,
    kind,
    version,
    platformRange: "^5.0.0",
    title,
    description: `Description for ${title}`,
    provides: ["main"],
    inputs: [],
    maintainer: { name: "Example Maintainer", contact: "https://example.com/maintainer" },
  }, "public");
  const entry = projectMarketIndexEntry(
    {
      id,
      kind,
      version,
      platformRange: "^5.0.0",
      title,
      description: `Description for ${title}`,
      provides: ["main"],
      inputs: [],
      maintainer: { name: "Example Maintainer", contact: "https://example.com/maintainer" },
      checksum: "sha256:" + "0".repeat(64),
      sourceLevel: "public",
    },
    "public",
    bytes,
  );
  return { bytes, entry };
}

/**
 * Execute one registered market read through the exact contract lookup and schema validation
 * used at runtime in `registered-read-plan.ts` (`projectionDataReadOutcome`).
 * Any mismatch between a read-owner implementation and `packages/contracts/src/read-owners/products.ts`
 * raises `ZodError` here, matching the runtime `PANEL_READ_OWNER_RESPONSE_INVALID` failure.
 */
async function executeValidatedMarketRead(options: {
  typeId?: string;
  method: string;
  primaryKey?: string;
  params?: Record<string, unknown>;
}): Promise<{ payload: unknown; response: ProductPanelReadResponse; resultShapeId: string }> {
  const typeId = options.typeId ?? MARKET;
  const declaration = platformObjectTypes[typeId]?.reads?.[options.method];
  expect(declaration, `Missing contract read declaration for ${typeId}.${options.method}`).toBeDefined();
  const resultShape = platformReadResultShapes.get(declaration!.result);
  expect(resultShape, `Missing resultShape for ${declaration!.result}`).toBeDefined();

  const rawParams = options.params ?? {};
  if (declaration!.parameterMode === "fixed") {
    for (const required of declaration!.requiredParams ?? []) {
      expect(Object.hasOwn(rawParams, required), `Missing required param '${required}' for ${typeId}.${options.method}`).toBe(true);
    }
    for (const [paramName, paramValue] of Object.entries(rawParams)) {
      const paramType = declaration!.params[paramName];
      expect(paramType, `Undeclared param '${paramName}' for ${typeId}.${options.method}`).toBeDefined();
      if (paramType && paramType !== "stagedFiles" && paramValue !== undefined) {
        panelReadParameterSchemas[paramType].parse(paramValue);
      }
    }
  }

  const registration = marketDataReads.find(item => item.typeId === typeId && item.method === options.method);
  expect(registration, `Missing marketDataReads registration for ${typeId}.${options.method}`).toBeDefined();

  const context: RegisteredDataReadContext = {
    owner,
    credentials,
    selection: {
      kind: "platform",
      typeId,
      method: options.method,
      ...(options.primaryKey !== undefined && { primaryKey: options.primaryKey }),
    },
    params: rawParams,
    inputs: {},
    projection: {} as RegisteredDataReadContext["projection"],
    cache: { read: (_key, load) => load() },
  };
  const plan = await registration!.plan(context);
  const payload = await plan.present([{ status: "ready" }], context);
  const response = projectionDataReadOutcome(resultShape!, payload);

  if (declaration!.outputs && response.status === "ready") {
    const record = response.value as PanelRecord;
    for (const [outputKey, outputValue] of Object.entries(record.outputs ?? {})) {
      const outputSpec = declaration!.outputs[outputKey];
      expect(outputSpec, `Undeclared output '${outputKey}' on ${typeId}.${options.method}`).toBeDefined();
      if (outputSpec?.kind === "scalar") {
        expect(typeof outputValue, `Output '${outputKey}' type mismatch on ${typeId}.${options.method}`).toBe(outputSpec.type);
      }
    }
  }

  return { payload, response, resultShapeId: resultShape!.id };
}

describe("platform:Market read-owner response contract validation", () => {
  let tempDir: string;
  let savedPublicIndexUrl: string | undefined;
  let savedPublicArtifactBaseUrl: string | undefined;
  let savedPrivateIndexUrl: string | undefined;
  let savedPrivateArtifactBaseUrl: string | undefined;
  let crmV1: ReturnType<typeof buildMarketArtifact>;
  let crmV2: ReturnType<typeof buildMarketArtifact>;
  let helperSkill: ReturnType<typeof buildMarketArtifact>;

  beforeEach(() => {
    tempDir = mkdtempSync(join(tmpdir(), "ontoplato-market-reads-contract-"));
    writeFileSync(join(tempDir, "build-info.json"), JSON.stringify({ version: "5.0.0", sources: [] }));
    overrideContentPaths({ runtimeRoot: tempDir });

    savedPublicIndexUrl = process.env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL;
    savedPublicArtifactBaseUrl = process.env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL;
    savedPrivateIndexUrl = process.env.ONTOPLATO_MARKET_PRIVATE_INDEX_URL;
    savedPrivateArtifactBaseUrl = process.env.ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL;

    process.env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL = `${PUBLIC_ORIGIN}/market-index/index.json`;
    process.env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL = `${PUBLIC_ORIGIN}/releases/download/`;
    delete process.env.ONTOPLATO_MARKET_PRIVATE_INDEX_URL;
    delete process.env.ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL;

    crmV1 = buildMarketArtifact("example:application:crm", "application", "1.0.0", "CRM Suite");
    crmV2 = buildMarketArtifact("example:application:crm", "application", "1.1.0", "CRM Suite");
    helperSkill = buildMarketArtifact("example:skill:helper", "skill", "1.0.0", "Helper Skill");

    const mergedCrmEntry = {
      ...crmV1.entry,
      versions: [crmV2.entry.versions[0]!, crmV1.entry.versions[0]!],
    };
    const index: MarketIndex = {
      source: "public",
      entries: [mergedCrmEntry, helperSkill.entry],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/market-index/index.json")) {
        return new Response(JSON.stringify(index), { status: 200 });
      }
      if (url.endsWith(`/${crmV2.entry.versions[0]!.artifact.path}`)) {
        return new Response(new Uint8Array(crmV2.bytes), { status: 200 });
      }
      if (url.endsWith(`/${crmV1.entry.versions[0]!.artifact.path}`)) {
        return new Response(new Uint8Array(crmV1.bytes), { status: 200 });
      }
      if (url.endsWith(`/${helperSkill.entry.versions[0]!.artifact.path}`)) {
        return new Response(new Uint8Array(helperSkill.bytes), { status: 200 });
      }
      return new Response("not found", { status: 404 });
    });

    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true,
      canChange: true,
      scope: domainScope,
      installations: [sampleInstallation],
    });
    vi.spyOn(installationStore.javaMarketInstallations, "list").mockResolvedValue({
      scope: domainScope,
      installations: [sampleInstallation],
    });
    vi.spyOn(installationStore.javaMarketInstallations, "get").mockResolvedValue(sampleInstallation);

    vi.spyOn(management, "assertManagement").mockResolvedValue(undefined);
    vi.spyOn(domainComponentRead, "listDomainComponentPackages").mockResolvedValue([
      {
        name: "@tenant/charts",
        version: "1.2.0",
        digest: "sha256:" + "a".repeat(64),
        components: [{ componentId: "@tenant/charts:BarChart" }],
      } as never,
    ]);
    vi.spyOn(skillsView, "readSkillView").mockResolvedValue({
      registry: {
        getSkills: () => [
          {
            skill: { name: "local-skill" },
            displayTitle: "Local Skill",
            source: { kind: "domain", revision: 3 },
          },
          {
            skill: { name: "managed-skill" },
            displayTitle: "Managed Skill",
            source: { kind: "domain", revision: 1 },
          },
        ],
        getSkillById: (id: string) => {
          if (id === "managed-skill") return { skill: { name: "managed-skill" }, displayTitle: "Managed Skill" };
          if (id === "local-skill") {
            return {
              skill: { name: "local-skill" },
              displayTitle: "Local Skill",
              source: { kind: "domain", revision: 3 },
              provide: async () => ({ files: [{ path: "SKILL.md", content: "# Local Skill\n" }] }),
            };
          }
          return undefined;
        },
      },
    } as never);
    vi.spyOn(appCatalogue, "applicationCatalogueClient").mockReturnValue({
      query: vi.fn(async () => ({
        rows: [
          {
            id: "local-app",
            source: "domain",
            canMaintain: true,
            names: { en: "Local App" },
          },
          {
            id: "app-crm",
            source: "domain",
            canMaintain: true,
            names: { en: "CRM Suite" },
          },
        ],
      })),
      record: vi.fn(async (id: string) => ({
        id,
        canMaintain: true,
        names: { en: id === "app-crm" ? "CRM Suite" : "Local App" },
        panelUses: [],
      })),
    } as never);
    vi.spyOn(currentPanels, "readCurrentPanel").mockResolvedValue(undefined as never);
    vi.spyOn(currentPanels, "readCurrentProjectionRecords").mockResolvedValue(new Map());
    vi.spyOn(firstPublication, "readFirstPublicationOptions").mockResolvedValue({
      defaultKind: "domain",
      fieldLabel: "Audience",
      fieldHelp: "Who can view this package",
      policyFieldLabel: "Policy",
      noPoliciesHelp: "No policies",
      options: [{ kind: "domain", label: "Domain", disabled: false }],
      policies: [],
    } as never);
    vi.spyOn(marketInstaller, "preflight").mockResolvedValue([
      {
        artifact: { id: "example:application:crm", version: "1.1.0" },
        title: "CRM Suite",
        description: "CRM application",
        scope: domainScope,
        inputs: [],
        issues: [],
        impacts: [],
      },
    ]);
    vi.spyOn(marketInstaller, "preflightUninstall").mockResolvedValue({
      installation: {
        ...sampleInstallation,
        grants: [{ policyId: "policy-1", targetId: "app-crm" } as never],
      },
      issues: [
        {
          code: "MARKET_UNINSTALL_BLOCKED",
          message: "Referenced by dashboard",
          reference: "dashboard-1",
          resolution: "Remove dashboard reference",
        },
      ],
      impacts: [
        {
          code: "MARKET_UNINSTALL_IMPACT",
          message: "Shared skill kept",
          reference: "shared-skill",
        },
      ],
    });
    vi.spyOn(marketExport, "previewMarketApplicationExport").mockResolvedValue({
      defaults: {
        id: "example:application:local-app",
        title: "Local App",
        version: "1.0.0",
        platformRange: "^5.0.0",
        description: "Local application",
        sourceLevel: "private",
        maintainerName: "Example Maintainer",
        maintainerContact: "https://example.com/maintainer",
      },
      slots: [],
    } as never);
  });

  afterEach(() => {
    overrideContentPaths(null);
    if (savedPublicIndexUrl === undefined) delete process.env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL;
    else process.env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL = savedPublicIndexUrl;
    if (savedPublicArtifactBaseUrl === undefined) delete process.env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL;
    else process.env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL = savedPublicArtifactBaseUrl;
    if (savedPrivateIndexUrl === undefined) delete process.env.ONTOPLATO_MARKET_PRIVATE_INDEX_URL;
    else process.env.ONTOPLATO_MARKET_PRIVATE_INDEX_URL = savedPrivateIndexUrl;
    if (savedPrivateArtifactBaseUrl === undefined) delete process.env.ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL;
    else process.env.ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL = savedPrivateArtifactBaseUrl;
    vi.restoreAllMocks();
    rmSync(tempDir, { recursive: true, force: true });
  });

  it("validates platform:Market.adoptable as panelRecordQuery for kind='all', specific kinds, and empty results", async () => {
    // Regression guard: adoptable must declare panelRecordQuery (matching marketAdoptableRows), not panelRecordList.
    expect(platformObjectTypes[MARKET]!.reads!.adoptable!.result).toBe("panelRecordQuery");

    const allResult = await executeValidatedMarketRead({ method: "adoptable", params: { kind: "all" } });
    expect(allResult.resultShapeId).toBe("panelRecordQuery");
    expect(allResult.response.status).toBe("ready");
    const allQuery = (allResult.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecordQuery;
    expect(allQuery.total).toBe(3);
    expect(allQuery.rows.map(row => row.primaryKey)).toEqual([
      "application:local-app",
      "component-package:@tenant/charts",
      "skill:local-skill",
    ]);

    // Proves the pre-fix panelRecordList shape rejects the exact adoptable payload with ZodError
    // (which runtime translates to PANEL_READ_OWNER_RESPONSE_INVALID).
    expect(() => projectionDataReadOutcome(platformReadResultShapes.get("panelRecordList")!, allResult.payload)).toThrow(ZodError);

    const omittedKind = await executeValidatedMarketRead({ method: "adoptable" });
    expect(omittedKind.response.status).toBe("ready");
    expect(((omittedKind.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecordQuery).total).toBe(3);

    const compOnly = await executeValidatedMarketRead({ method: "adoptable", params: { kind: "component-package" } });
    expect(compOnly.response.status).toBe("ready");
    const compQuery = (compOnly.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecordQuery;
    expect(compQuery.rows.map(row => row.primaryKey)).toEqual(["component-package:@tenant/charts"]);
    expect(compQuery.rows[0]!.fields).toMatchObject({
      kind: "component-package",
      assetId: "@tenant/charts",
      version: "1.2.0",
      members: ["@tenant/charts:BarChart"],
      canChange: true,
    });

    const skillOnly = await executeValidatedMarketRead({ method: "adoptable", params: { kind: "skill" } });
    expect(skillOnly.response.status).toBe("ready");
    const skillQuery = (skillOnly.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecordQuery;
    expect(skillQuery.rows.map(row => row.primaryKey)).toEqual(["skill:local-skill"]);
    expect(skillQuery.rows[0]!.fields).toMatchObject({ kind: "skill", assetId: "local-skill", revision: 3 });

    const appOnly = await executeValidatedMarketRead({ method: "adoptable", params: { kind: "application" } });
    expect(appOnly.response.status).toBe("ready");
    const appQuery = (appOnly.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecordQuery;
    expect(appQuery.rows.map(row => row.primaryKey)).toEqual(["application:local-app"]);

    // Empty adoptable list still conforms to panelRecordQuery.
    vi.spyOn(domainComponentRead, "listDomainComponentPackages").mockResolvedValueOnce([]);
    const emptyComp = await executeValidatedMarketRead({ method: "adoptable", params: { kind: "component-package" } });
    expect(emptyComp.response).toEqual({ status: "ready", value: { rows: [], total: 0 } });
  });

  it("validates every declared platform:Market read and platform:Application.marketExport through runtime read-owner schemas", async () => {
    const validatedMarketMethods: string[] = [];
    const runMarket = async (method: string, options: { primaryKey?: string; params?: Record<string, unknown> } = {}) => {
      const result = await executeValidatedMarketRead({ method, ...options });
      validatedMarketMethods.push(method);
      return result;
    };

    const access = await runMarket("access");
    expect(access.resultShapeId).toBe("panelRecord");
    expect(access.response).toMatchObject({
      status: "ready",
      value: {
        outputs: { canRead: true, canChange: true, publicConfigured: true, privateConfigured: false },
      },
    });

    const inventory = await runMarket("inventory");
    expect(inventory.resultShapeId).toBe("panelRecordList");
    expect(inventory.response.status).toBe("ready");
    expect(((inventory.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecord[])[0]?.primaryKey)
      .toBe(INSTANCE_ID);

    const catalog = await runMarket("catalog", { params: { source: "all", kind: "all", search: "CRM" } });
    expect(catalog.resultShapeId).toBe("panelRecordQuery");
    expect(catalog.response.status).toBe("ready");
    expect(((catalog.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecordQuery).total).toBe(1);

    const catalogEntry = await runMarket("catalogEntry", {
      primaryKey: "public/example:application:crm",
      params: { version: "1.1.0" },
    });
    expect(catalogEntry.resultShapeId).toBe("panelRecord");
    expect(catalogEntry.response.status).toBe("ready");

    const catalogVersions = await runMarket("catalogVersions", {
      primaryKey: "public/example:application:crm",
    });
    expect(catalogVersions.resultShapeId).toBe("panelRecordList");
    expect(catalogVersions.response.status).toBe("ready");
    expect(((catalogVersions.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecord[])
      .map(row => row.primaryKey)).toEqual(["1.1.0", "1.0.0"]);

    const catalogPlan = await runMarket("catalogPlan", {
      primaryKey: "public/example:application:crm",
      params: { version: "1.1.0", values: { platformVersion: "5.0.0", scope: "domain" } },
    });
    expect(catalogPlan.resultShapeId).toBe("panelFormDescription");
    expect(catalogPlan.response.status).toBe("ready");

    const prepare = await runMarket("prepare", {
      params: {
        packages: {
          references: [{ kind: "upload", uploadId: UPLOAD_ID }],
          files: [{ bytes: crmV1.bytes, uploadId: UPLOAD_ID, filename: "crm.zip", mime: "application/zip", size: crmV1.bytes.length }],
        },
        values: {},
      },
    });
    expect(prepare.resultShapeId).toBe("panelFormDescription");
    expect(prepare.response.status).toBe("ready");

    const prepareSource = await runMarket("prepareSource", {
      params: { source: "public", packageId: "example:application:crm", version: "1.1.0", values: {} },
    });
    expect(prepareSource.resultShapeId).toBe("panelFormDescription");
    expect(prepareSource.response.status).toBe("ready");

    const prepareUpgrade = await runMarket("prepareUpgrade", {
      params: { instanceId: INSTANCE_ID, values: {} },
    });
    expect(prepareUpgrade.resultShapeId).toBe("panelFormDescription");
    expect(prepareUpgrade.response.status).toBe("ready");

    const uninstallPreflight = await runMarket("uninstallPreflight", {
      params: { instanceId: INSTANCE_ID },
    });
    expect(uninstallPreflight.resultShapeId).toBe("panelRecordQuery");
    expect(uninstallPreflight.response.status).toBe("ready");
    expect(((uninstallPreflight.response as Extract<ProductPanelReadResponse, { status: "ready" }>).value as PanelRecordQuery).rows.length)
      .toBeGreaterThan(0);

    const adoptable = await runMarket("adoptable", { params: { kind: "all" } });
    expect(adoptable.resultShapeId).toBe("panelRecordQuery");
    expect(adoptable.response.status).toBe("ready");

    const prepareAdopt = await runMarket("prepareAdopt", {
      params: {
        kind: "skill",
        assetId: "local-skill",
        packages: {
          references: [{ kind: "upload", uploadId: UPLOAD_ID }],
          files: [{ bytes: helperSkill.bytes, uploadId: UPLOAD_ID, filename: "skill.zip", mime: "application/zip", size: helperSkill.bytes.length }],
        },
        values: {},
      },
    });
    expect(prepareAdopt.resultShapeId).toBe("panelFormDescription");
    expect(prepareAdopt.response.status).toBe("ready");

    const prepareAdoptSource = await runMarket("prepareAdoptSource", {
      params: { kind: "skill", assetId: "local-skill", values: {} },
    });
    expect(prepareAdoptSource.resultShapeId).toBe("panelFormDescription");
    expect(prepareAdoptSource.response.status).toBe("ready");

    // Also verify prepareAdoptSource when a catalog coordinate is selected and preflight runs.
    const prepareAdoptSourceSelected = await executeValidatedMarketRead({
      method: "prepareAdoptSource",
      params: {
        kind: "skill",
        assetId: "local-skill",
        values: { coordinate: { source: "public", id: "example:skill:helper", version: "1.0.0" } },
      },
    });
    expect(prepareAdoptSourceSelected.response.status).toBe("ready");

    // Also verify empty inventory resolves cleanly through panelRecordList's empty predicate.
    vi.spyOn(installationStore, "readMarketAccess").mockResolvedValueOnce({
      canRead: true,
      canChange: true,
      scope: domainScope,
      installations: [],
    });
    const emptyInventory = await executeValidatedMarketRead({ method: "inventory" });
    expect(emptyInventory.response).toEqual({ status: "empty" });

    // Guard: every read declared on platform:Market must be exercised above.
    expect([...validatedMarketMethods].sort()).toEqual(
      Object.keys(platformObjectTypes[MARKET]!.reads!).sort(),
    );

    // Also validate the sibling Application.marketExport read registered in marketDataReads.
    const appExport = await executeValidatedMarketRead({
      typeId: APPLICATION,
      method: "marketExport",
      primaryKey: "local-app",
      params: { values: {} },
    });
    expect(appExport.resultShapeId).toBe("panelFormDescription");
    expect(appExport.response.status).toBe("ready");
  });
});

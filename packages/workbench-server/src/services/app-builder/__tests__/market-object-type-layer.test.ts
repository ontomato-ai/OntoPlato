import AdmZip from "adm-zip";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { MarketInstallation } from "@ontomato/contracts/market";
import { MarketInstaller } from "../../market/installer";
import { javaMarketInstallations } from "../../market/installation-store";
import { createMarketPackage, readMarketPackage, type MarketPackage } from "../../market/manifest";
import type { OntologyModelLayer } from "../../ontology-model/model-reads";
import { createApplicationPackage } from "../application-package";
import { previewMarketApplicationExport } from "../market-export";
import { applicationInputSlots } from "../market-inputs";
import { applicationMarketOwner } from "../market-owner";
import { serializeApplicationSource, type LivePanelApplicationSnapshot } from "../source-codec";

const sdk = { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 };
const domainId = "domain-fresh";
const userId = "admin-user";
const credentials = { token: "test-token", locale: "en" };
const actor = { userId, credentials, scope: { kind: "domain" as const, domainId } };
const maintainer = { name: "Example", contact: "https://example.com/contact" };

interface MockObjectType {
  className: string;
  label: string;
  layer: Exclude<OntologyModelLayer, "all">;
}

const KNOWN_KNOWLEDGE_TYPES = new Set(["episteme_document", "episteme_version"]);

const state = vi.hoisted(() => ({
  domainObjectTypes: [] as MockObjectType[],
  optionCalls: [] as Array<OntologyModelLayer | undefined>,
  installations: new Map<string, { instanceId: string; domainId: string; facts: Omit<MarketInstallation, "instanceId" | "scope"> }>(),
  liveSnapshot: null as LivePanelApplicationSnapshot | null,
}));

function classifyLayer(className: string): Exclude<OntologyModelLayer, "all"> {
  return KNOWN_KNOWLEDGE_TYPES.has(className.replace(/^\/+/u, "")) ? "knowledge" : "business";
}

function filterByLayer(items: readonly MockObjectType[], layer?: OntologyModelLayer) {
  if (!layer || layer === "all") return items;
  return items.filter(item => item.layer === layer);
}

vi.mock("../../ontology-model/model-reads", () => ({
  createOntologyModelReadAdapter: () => ({
    objectTypeModelLayer: async (className: string) => classifyLayer(className),
    objectTypeOptions: async (params?: { modelLayer?: OntologyModelLayer }) => {
      state.optionCalls.push(params?.modelLayer);
      return {
        options: filterByLayer(state.domainObjectTypes, params?.modelLayer).map(item => ({
          primaryKey: item.className,
          value: item.className,
          label: item.label,
        })),
      };
    },
    resolveObjectTypes: async (values: readonly unknown[], params?: { modelLayer?: OntologyModelLayer }) => {
      const visible = new Map(filterByLayer(state.domainObjectTypes, params?.modelLayer).map(item => [item.className, item]));
      return {
        options: values.map(raw => {
          const name = String(raw);
          const found = visible.get(name);
          return found
            ? { primaryKey: name, value: name, label: found.label }
            : { primaryKey: name, value: name, label: name, unavailable: { reason: "This object type no longer exists." } };
        }),
      };
    },
    list: async () => [],
  }),
}));

vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: async <T>(fn: (client: unknown) => Promise<T>) => fn({}),
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({
  lockProducts: async () => {},
}));
vi.mock("../../../infrastructure/product-current", () => ({
  findCurrentProducts: async (_domainId: string, kind: "panel" | "projection", ids: readonly string[]) => {
    const map = new Map<string, { id: string; ownerId: string; status: string; revision: number; definition: Record<string, unknown> }>();
    const snap = state.liveSnapshot;
    if (!snap) return map;
    const rows = kind === "panel" ? snap.panels : snap.projections;
    for (const row of rows) {
      if (ids.includes(row.id)) {
        map.set(row.id, { id: row.id, ownerId: userId, status: "ACTIVE", revision: row.revision, definition: row.input as unknown as Record<string, unknown> });
      }
    }
    return map;
  },
}));
vi.mock("../../product-panels/current", () => ({
  publishCurrentProductChanges: async () => {},
  requireOrdinaryProjection: () => {},
  validateApplicationPanelReferences: async () => {},
  validateProjectionForSave: async () => {},
}));
vi.mock("../../product-panels/references", () => ({
  validateCurrentProductReferences: async () => {},
}));
vi.mock("../../application-assets/store", () => ({
  applicationAssetsStore: { replaceAll: async () => {}, listAll: async () => [] },
}));
vi.mock("../project-store", () => ({
  appBuilderProjectStore: {
    claimUnclaimedResources: async () => ({ panels: new Map(), projections: new Map() }),
    removeOwnedResources: async () => {},
  },
}));
vi.mock("../component-dependencies", () => ({
  verifyApplicationComponentDependencies: async () => {},
}));
vi.mock("../sdk", () => ({
  readCurrentAppSdkRelease: async () => ({ manifest: sdk }),
}));
vi.mock("../../../identity/credential-identity", () => ({
  verifyCredentialIdentity: async () => ({ id: userId, domainId, domainName: "Example Research", userName: "Ada" }),
}));
vi.mock("../../../content/build-info", () => ({
  readBuildInfo: () => ({ version: "5.1.0-dev", sources: [] }),
}));
vi.mock("../project-service", () => ({
  assertNoForeignResourceOwnership: () => {},
  deleteBuilderRecords: async () => {},
  authorizeBuilderProject: async () => ({
    published: true,
    metadata: { names: { en: "Knowledge App" } },
    live: { applicationMeta: { canMaintain: true, canEditEntries: true }, snapshot: state.liveSnapshot! },
  }),
}));
vi.mock("../../product-governance/authorization", async importOriginal => {
  const actual = await importOriginal<typeof import("../../product-governance/authorization")>();
  return { ...actual, requireObject: async () => {} };
});
vi.mock("../../../infrastructure/product-storage-client", () => ({
  postStorage: async (_op: string, path: string, body: Record<string, unknown>) => {
    const getMatch = /^\/internal\/product-storage\/market-installations\/([^/]+)\/get$/u.exec(path);
    if (getMatch) return state.installations.get(getMatch[1]!)!;
    if (path.endsWith("/market/export-dependencies")) return [];
    const marketMatch = /^\/internal\/platform\/applications\/([^/]+)\/market\/(relocate|prepare|publish)$/u.exec(path);
    if (!marketMatch) throw new Error(`Unexpected postStorage path: ${path}`);
    const [, encodedAppId, action] = marketMatch;
    const appId = decodeURIComponent(encodedAppId!);
    if (action === "relocate") {
      const source = body.source as {
        entry: { path: string; renderer: "panels" };
        panelUses: Array<Record<string, unknown>>;
        ownedPanelIds: string[];
        ownedProjectionIds: string[];
      };
      const panelIdMap = Object.fromEntries(source.ownedPanelIds.map((id, i) => [id, `${appId}-panel-${i + 1}`]));
      const projectionIdMap = Object.fromEntries(source.ownedProjectionIds.map((id, i) => [id, `${appId}-projection-${i + 1}`]));
      const root = `/applications/${appId}`;
      const pathMap: Record<string, string> = { [source.entry.path]: root };
      const pageKeyMap: Record<string, string> = {};
      const panelUses = source.panelUses.map(use => {
        const useId = String(use.id);
        const newPath = `${root}/${useId}`;
        const newPageKey = `${appId}:${useId}`;
        if (typeof use.path === "string") pathMap[use.path] = newPath;
        if (typeof use.pageKey === "string") pageKeyMap[use.pageKey] = newPageKey;
        return {
          ...use,
          path: newPath,
          pageKey: newPageKey,
          ...(typeof use.panelId === "string" && { panelId: panelIdMap[use.panelId] ?? use.panelId }),
        };
      });
      return {
        entry: { path: root, renderer: "panels" },
        panelUses,
        initialOpenEntryIds: [],
        panelIdMap,
        projectionIdMap,
        pathMap,
        pageKeyMap,
      };
    }
    if (action === "prepare") {
      return {
        references: {
          applicationId: appId,
          domainId,
          uses: [],
          delivery: { panels: [], projections: [] },
        },
      };
    }
    const { instanceId, ...artifactFacts } = body.artifact as Omit<MarketInstallation, "scope" | "products" | "grants">;
    const record = {
      instanceId,
      domainId,
      facts: {
        ...artifactFacts,
        products: [{ kind: "APPLICATION", id: appId, version: artifactFacts.version, ownership: "installed" as const }],
        grants: [],
      },
    };
    state.installations.set(record.instanceId, record);
    return record;
  },
}));

function buildObjectTypeAppPackage(options: {
  id: string;
  version?: string;
  sourceObjectType: string;
  required: boolean;
}): { pkg: MarketPackage; inputKey: string; snapshot: LivePanelApplicationSnapshot } {
  const snapshot: LivePanelApplicationSnapshot = {
    kind: "panel",
    appId: "app-source",
    assets: [],
    application: {
      declaration: { names: { en: "Directory" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/directory", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [{ id: "main", pageKey: "main", path: "/directory/main", panelId: "dir-panel", names: { en: "Main" } }],
    },
    panels: [{
      id: "dir-panel",
      revision: 1,
      input: {
        name: "Directory",
        description: "",
        visibility: "domain",
        manifest: {
          components: {},
          state: {},
          members: { records: { target: { projectionId: "dir-list" } } },
        },
        content: { html: '<Projection slot="records" />' },
      },
    }],
    projections: [{
      id: "dir-list",
      revision: 1,
      input: {
        name: "Records",
        description: "",
        visibility: "domain",
        componentId: "@ontomato/sdk:ObjectList",
        inputs: {},
        outputs: {},
        config: {},
        data: {
          rows: {
            source: { type: { kind: "ObjectType", id: options.sourceObjectType } },
            read: "query",
            params: {},
          },
        },
        operations: {},
      },
    }],
  };
  const files = serializeApplicationSource(snapshot);
  const appZip = createApplicationPackage("Directory", files, sdk);
  const payload = new Map(new AdmZip(appZip).getEntries().map(entry => [entry.entryName, entry.getData()]));
  const [slot] = applicationInputSlots({ files, source: { ...snapshot, kind: "panel-app", assets: [] } });
  const input = options.required
    ? slot!
    : { ...slot!, required: false, disableWhenMissing: slot!.usePoints };
  const bytes = createMarketPackage(payload, {
    id: options.id,
    kind: "application",
    version: options.version ?? "1.0.0",
    platformRange: "^5.0.0",
    title: "Directory",
    description: "Directory application",
    provides: ["dir-panel", "dir-list"],
    inputs: [input],
    maintainer,
  }, "public");
  return { pkg: readMarketPackage(bytes), inputKey: input.key, snapshot };
}

function makeInstaller() {
  return new MarketInstaller(
    new Map([["application", applicationMarketOwner]]),
    javaMarketInstallations,
    () => "5.1.0",
  );
}

beforeEach(() => {
  state.domainObjectTypes = [];
  state.optionCalls = [];
  state.installations.clear();
  state.liveSnapshot = null;
});

describe("market application OBJECT_TYPE modelLayer filtering", () => {
  it("returns no candidates for a business OBJECT_TYPE in a knowledge-only domain and rejects manual or upgraded episteme mappings", async () => {
    state.domainObjectTypes = [
      { className: "episteme_document", label: "Document (episteme_document)", layer: "knowledge" },
      { className: "episteme_version", label: "Version (episteme_version)", layer: "knowledge" },
    ];
    const { pkg, inputKey } = buildObjectTypeAppPackage({
      id: "example:application:people",
      sourceObjectType: "person",
      required: true,
    });
    const installer = makeInstaller();

    // Fresh domain with only built-in knowledge types has zero eligible business candidates.
    const plan = await installer.preflight(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version } },
      [pkg],
    );
    expect(plan[0]!.inputs[0]!.candidates).toEqual([]);
    expect(plan[0]!.issues).toContainEqual(expect.objectContaining({ input: inputKey, code: "MARKET_INPUT_REQUIRED" }));

    // Submitting without a business object type is blocked.
    await expect(installer.apply(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version } },
      [pkg],
      "file",
    )).rejects.toMatchObject({ status: 409, code: "MARKET_PREFLIGHT_BLOCKED" });

    // Hand-picking an episteme knowledge class for a business OBJECT_TYPE input is refused.
    const manualChoice = {
      [pkg.manifest.id]: {
        inputs: { [inputKey]: { id: "episteme_document", scope: actor.scope } },
      },
    };
    const manualPlan = await installer.preflight(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version }, choices: manualChoice },
      [pkg],
    );
    expect(manualPlan[0]!.inputs[0]!.selected).toBeUndefined();
    expect(manualPlan[0]!.issues).toContainEqual(expect.objectContaining({ input: inputKey, code: "MARKET_INPUT_UNAVAILABLE" }));
    await expect(installer.apply(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version }, choices: manualChoice },
      [pkg],
      "file",
    )).rejects.toMatchObject({ status: 409, code: "MARKET_PREFLIGHT_BLOCKED" });

    // Upgrading an older installation that previously mapped the business input to a knowledge type is also refused.
    const instanceId = "11111111-1111-4111-8111-111111111111";
    state.installations.set(instanceId, {
      instanceId,
      domainId,
      facts: {
        id: pkg.manifest.id,
        title: "Directory",
        version: "1.0.0",
        platformRange: "^5.0.0",
        checksum: "sha256:" + "0".repeat(64),
        sourceLevel: "public",
        acquisition: "file",
        inputs: {
          [inputKey]: { id: "episteme_document", scope: actor.scope, inputType: "OBJECT_TYPE" },
        },
        products: [{ kind: "APPLICATION", id: "app-old", version: "1.0.0", ownership: "installed" }],
        grants: [],
      },
    });
    const { pkg: pkgV2 } = buildObjectTypeAppPackage({
      id: "example:application:people",
      version: "1.1.0",
      sourceObjectType: "person",
      required: true,
    });
    const upgradePlan = await installer.preflight(
      actor,
      { operation: "upgrade", instanceId, artifact: { id: pkgV2.manifest.id, version: "1.1.0" } },
      [pkgV2],
    );
    expect(upgradePlan[0]!.inputs[0]!.selected).toBeUndefined();
    expect(upgradePlan[0]!.issues).toContainEqual(expect.objectContaining({ input: inputKey, code: "MARKET_INPUT_UNAVAILABLE" }));
  });

  it("still disables optional business OBJECT_TYPE inputs when a knowledge-only domain has no business candidates", async () => {
    state.domainObjectTypes = [
      { className: "episteme_document", label: "Document (episteme_document)", layer: "knowledge" },
    ];
    const { pkg } = buildObjectTypeAppPackage({
      id: "example:application:optional-people",
      sourceObjectType: "person",
      required: false,
    });
    const installer = makeInstaller();

    const plan = await installer.preflight(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version } },
      [pkg],
    );
    expect(plan[0]!.inputs[0]!.candidates).toEqual([]);
    expect(plan[0]!.issues).toEqual([]);

    const result = await installer.apply(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version } },
      [pkg],
      "file",
    );
    expect(result.completed).toHaveLength(1);
  });

  it("offers only business-layer classes (including custom business classes with an episteme_ prefix) for business OBJECT_TYPE inputs", async () => {
    state.domainObjectTypes = [
      { className: "employee", label: "Employee (employee)", layer: "business" },
      { className: "episteme_customer", label: "Custom Episteme Customer", layer: "business" },
      { className: "episteme_document", label: "Document (episteme_document)", layer: "knowledge" },
    ];
    const { pkg } = buildObjectTypeAppPackage({
      id: "example:application:staff",
      sourceObjectType: "person",
      required: true,
    });
    const plan = await makeInstaller().preflight(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version } },
      [pkg],
    );
    expect(plan[0]!.inputs[0]!.candidates.map(c => c.target.id)).toEqual(["employee", "episteme_customer"]);
  });

  it("restricts explicit knowledge-type references to the same available knowledge class and treats missing targets as unavailable", async () => {
    const { pkg, inputKey } = buildObjectTypeAppPackage({
      id: "example:application:knowledge-docs",
      sourceObjectType: "episteme_document",
      required: true,
    });
    const installer = makeInstaller();

    // Target domain has the matching knowledge class plus other knowledge and business classes.
    state.domainObjectTypes = [
      { className: "employee", label: "Employee", layer: "business" },
      { className: "episteme_document", label: "Document (episteme_document)", layer: "knowledge" },
      { className: "episteme_version", label: "Version (episteme_version)", layer: "knowledge" },
    ];
    const availablePlan = await installer.preflight(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version } },
      [pkg],
    );
    expect(availablePlan[0]!.inputs[0]!.candidates).toEqual([
      { target: { id: "episteme_document", scope: actor.scope }, label: "Document (episteme_document)" },
    ]);

    // Mapping to a business class or a different knowledge class is rejected.
    for (const wrongId of ["employee", "episteme_version"]) {
      const wrongPlan = await installer.preflight(
        actor,
        {
          operation: "install",
          artifact: { id: pkg.manifest.id, version: pkg.manifest.version },
          choices: { [pkg.manifest.id]: { inputs: { [inputKey]: { id: wrongId, scope: actor.scope } } } },
        },
        [pkg],
      );
      expect(wrongPlan[0]!.issues).toContainEqual(expect.objectContaining({ input: inputKey, code: "MARKET_INPUT_UNAVAILABLE" }));
    }

    // Mapping to the same knowledge class succeeds.
    const okResult = await installer.apply(
      actor,
      {
        operation: "install",
        artifact: { id: pkg.manifest.id, version: pkg.manifest.version },
        choices: { [pkg.manifest.id]: { inputs: { [inputKey]: { id: "episteme_document", scope: actor.scope } } } },
      },
      [pkg],
      "file",
    );
    expect(okResult.completed).toHaveLength(1);

    // When the target domain lacks episteme_document, do NOT offer business or other knowledge classes; report missing.
    state.domainObjectTypes = [
      { className: "employee", label: "Employee", layer: "business" },
      { className: "episteme_version", label: "Version (episteme_version)", layer: "knowledge" },
    ];
    const missingPlan = await installer.preflight(
      actor,
      { operation: "install", artifact: { id: pkg.manifest.id, version: pkg.manifest.version } },
      [pkg],
    );
    expect(missingPlan[0]!.inputs[0]!.candidates).toEqual([
      {
        target: { id: "episteme_document", scope: actor.scope },
        label: "episteme_document",
        unavailable: "This object type no longer exists.",
      },
    ]);
    expect(missingPlan[0]!.issues).toContainEqual(expect.objectContaining({ input: inputKey, code: "MARKET_INPUT_REQUIRED" }));
    await expect(installer.apply(
      actor,
      {
        operation: "install",
        artifact: { id: pkg.manifest.id, version: pkg.manifest.version },
        choices: { [pkg.manifest.id]: { inputs: { [inputKey]: { id: "episteme_document", scope: actor.scope } } } },
      },
      [pkg],
      "file",
    )).rejects.toMatchObject({ status: 409, code: "MARKET_PREFLIGHT_BLOCKED" });
  });

  it("keeps knowledge object type labels on export without filtering out the knowledge layer", async () => {
    state.domainObjectTypes = [
      { className: "episteme_document", label: "Document (episteme_document)", layer: "knowledge" },
    ];
    const { snapshot } = buildObjectTypeAppPackage({
      id: "example:application:knowledge-docs",
      sourceObjectType: "episteme_document",
      required: true,
    });
    state.liveSnapshot = snapshot;

    const preview = await previewMarketApplicationExport({ userId, domainId }, credentials, "app-source");
    expect(state.optionCalls).toEqual([undefined]);
    expect(preview.slots).toContainEqual(expect.objectContaining({
      inputType: "OBJECT_TYPE",
      title: "Document (episteme_document)",
      constraints: { sourceId: "episteme_document" },
    }));
  });
});

import { beforeEach, describe, expect, it, vi } from "vitest";
import type { MarketInstallation } from "@ontomato/contracts/market";
import { AGENT_DEFINITION } from "@ontomato/contracts/platform-object-types";
import { createMarketPackage, readMarketPackage } from "../../market/manifest";
import { MarketInstaller } from "../../market/installer";
import { javaMarketInstallations } from "../../market/installation-store";
import { importMarketSkillArchive, skillMarketOwner, validateSkillManifest } from "../market-owner";

const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  postStorage: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  evictCache: vi.fn(),
  readSkillView: vi.fn(),
  readObjectRanges: vi.fn(),
  agentDefinitionSummaries: vi.fn(),
}));

vi.mock("../../../identity/management", () => ({
  assertManagement: mocks.assertManagement,
}));
vi.mock("../../../infrastructure/product-storage-client", () => ({
  postStorage: mocks.postStorage,
  readStoredProductUsedBy: mocks.readStoredProductUsedBy,
  evictProductStorageCacheEntry: mocks.evictCache,
  parseProductStorageConflict: () => undefined,
}));
vi.mock("../view", () => ({
  readSkillView: mocks.readSkillView,
}));
vi.mock("../../product-governance/authorization", () => ({
  readObjectRanges: mocks.readObjectRanges,
}));
vi.mock("../../assistant/store", () => ({
  assistantStore: {
    agentDefinitionSummaries: mocks.agentDefinitionSummaries,
  },
}));

const maintainer = { name: "Example", contact: "https://example.com" };
const emptyUsedBy = {
  applications: [], frames: [], panels: [], projections: [], objectDetails: [], components: [], agents: [],
  hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
};

function makeSkillZip(
  version = "1.0.0",
  skillName = "invoice-check",
  heading = "Invoice Check",
  nestedPrefix = "",
  marketId = "example:skill:invoice-check",
) {
  const files = new Map<string, Uint8Array>([
    ["SKILL.md", Buffer.from(`---\nname: ${skillName}\ndescription: Checks invoices\n---\n\n# ${heading}\n\nVerify totals.\n`)],
  ]);
  return createMarketPackage(files, {
    id: marketId,
    kind: "skill",
    version,
    platformRange: "^5.0.0",
    title: heading,
    description: "Checks invoices",
    provides: [skillName],
    inputs: [],
    maintainer,
  }, "public", nestedPrefix);
}

describe("skillMarketOwner", () => {
  let installations: Array<{ instanceId: string; domainId: string; facts: Omit<MarketInstallation, "instanceId" | "scope"> }>;
  let storedSkills: Map<string, { revision: number; heading: string }>;

  beforeEach(() => {
    vi.clearAllMocks();
    installations = [];
    storedSkills = new Map();
    mocks.assertManagement.mockResolvedValue(undefined);
    mocks.readStoredProductUsedBy.mockResolvedValue(emptyUsedBy);
    mocks.readObjectRanges.mockResolvedValue({
      VIEW: { all: true, objectIds: [], authorId: null },
      EDIT: { all: true, objectIds: [], authorId: null },
    });
    mocks.agentDefinitionSummaries.mockResolvedValue([
      { id: "agent-fin", kind: "analysis", name: "Finance Assistant", enabled: true, editable: true },
    ]);
    mocks.readSkillView.mockImplementation(async () => ({
      registry: {
        getSkillById: (id: string) => {
          const entry = storedSkills.get(id);
          if (!entry) return undefined;
          return {
            skill: { namespace: { kind: "domain", domainId: "domain-a" }, name: id },
            manifest: { name: id, description: "Checks invoices" },
            displayTitle: entry.heading,
            config: { selectionScope: "all" },
            source: { kind: "domain", revision: entry.revision },
          };
        },
        hasRegisteredName: (id: string) => storedSkills.has(id),
      },
    }));
    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string, body: unknown) => {
      if (endpoint === "/internal/product-storage/market-installations/list") {
        return { domainId: "domain-a", installations };
      }
      const getMatch = /^\/internal\/product-storage\/market-installations\/([^/]+)\/get$/u.exec(endpoint);
      if (getMatch) {
        return installations.find(item => item.instanceId === getMatch[1]);
      }
      if (endpoint === "/internal/product-storage/skills/market/save") {
        const req = body as { domainId: string; id: string; name: string; expectedRevision: number; artifact: Record<string, unknown> };
        const revision = req.expectedRevision + 1;
        storedSkills.set(req.id, { revision, heading: req.name });
        const record = {
          instanceId: String(req.artifact.instanceId),
          domainId: req.domainId,
          facts: {
            id: String(req.artifact.id),
            title: String(req.artifact.title),
            version: String(req.artifact.version),
            platformRange: String(req.artifact.platformRange),
            checksum: String(req.artifact.checksum),
            sourceLevel: req.artifact.sourceLevel as "public" | "private",
            acquisition: req.artifact.acquisition as "file" | "source",
            inputs: {},
            products: [{ kind: "SKILL", id: req.id, version: String(revision), ownership: "installed" as const, sourceId: req.id }],
            grants: [],
          },
        };
        installations = [...installations.filter(item => item.instanceId !== record.instanceId), record];
        return {
          record: {
            domainId: req.domainId,
            kind: "SKILL",
            id: req.id,
            ownerId: "user-1",
            name: req.name,
            status: "ACTIVE",
            revision,
            storageVersion: "1",
            createdAt: "2026-01-01T00:00:00Z",
            updatedAt: "2026-01-01T00:00:00Z",
          },
          created: revision === 1,
          installation: record,
        };
      }
      if (endpoint === "/internal/product-storage/skills/market/delete") {
        const req = body as { instanceId: string; id: string };
        storedSkills.delete(req.id);
        installations = installations.filter(item => item.instanceId !== req.instanceId);
        return { deleted: [{ kind: "SKILL", id: req.id, revision: 1 }], retainedProjectionIdsWithoutEdit: [] };
      }
      throw new Error(`Unexpected postStorage call: ${endpoint}`);
    });
  });

  it("validates skill manifest provides and rejects inputs", () => {
    expect(() => validateSkillManifest("invoice-check", { provides: ["invoice-check"], inputs: [] })).not.toThrow();
    expect(() => validateSkillManifest("invoice-check", { provides: ["other-skill"], inputs: [] })).toThrow(/does not match skill/u);
  });

  it("refuses deployment scope for skills", async () => {
    const installer = new MarketInstaller(new Map([["skill", skillMarketOwner]]), javaMarketInstallations, () => "5.1.0");
    const pack = readMarketPackage(makeSkillZip());
    await expect(installer.preflight(
      { userId: "superAdmin", credentials: { token: "t", locale: "en" }, scope: { kind: "deployment" } },
      { operation: "install", artifact: { id: pack.manifest.id, version: "1.0.0" } },
      [pack],
    )).rejects.toMatchObject({ status: 422, code: "MARKET_SCOPE_UNSUPPORTED" });
  });

  it("installs a skill with selectable-agent guidance, blocks in-use uninstall, and uninstalls cleanly", async () => {
    const installer = new MarketInstaller(new Map([["skill", skillMarketOwner]]), javaMarketInstallations, () => "5.1.0");
    const actor = { userId: "admin", credentials: { token: "t", locale: "zh-CN" }, scope: { kind: "domain" as const, domainId: "domain-a" } };

    // Supports single top-level directory layout with sibling ontoplato-market.json.
    const pack = readMarketPackage(makeSkillZip("1.0.0", "invoice-check", "发票核验", "invoice-check/"));
    const applied = await installer.apply(
      actor,
      { operation: "install", artifact: { id: pack.manifest.id, version: "1.0.0" } },
      [pack],
      "file",
    );
    const receipt = applied.completed[0]!;
    expect(receipt.installation.products).toEqual([
      { kind: "SKILL", id: "invoice-check", version: "1", ownership: "installed", sourceId: "invoice-check" },
    ]);
    expect(receipt.guidance).toEqual({
      settingsPath: "智能体设置 → 技能",
      message: expect.stringContaining("智能体设置 → 技能"),
      targets: [{ className: AGENT_DEFINITION, primaryKey: "agent-fin", label: "Finance Assistant", editable: true }],
    });
    expect(mocks.evictCache).toHaveBeenCalledWith("domain-a", "SKILL", "invoice-check");

    // In-use agent blocks uninstall and points directly to AGENT_DEFINITION.
    mocks.readStoredProductUsedBy.mockResolvedValue({
      ...emptyUsedBy,
      agents: [{ domainId: "domain-a", id: "agent-fin", name: "Finance Assistant" }],
    });
    const preflight = await installer.preflightUninstall(actor, receipt.installation.instanceId);
    expect(preflight.issues).toEqual([expect.objectContaining({
      code: "OBJECT_IN_USE",
      entry: { className: AGENT_DEFINITION, primaryKey: "agent-fin" },
      resolution: expect.stringContaining("智能体设置 → 技能"),
    })]);
    await expect(installer.uninstall(actor, receipt.installation.instanceId)).rejects.toMatchObject({
      status: 409,
      code: "MARKET_PREFLIGHT_BLOCKED",
    });

    // After agent removes the skill, uninstall succeeds cleanly.
    mocks.readStoredProductUsedBy.mockResolvedValue(emptyUsedBy);
    const removed = await installer.uninstall(actor, receipt.installation.instanceId);
    expect(removed).toEqual({ instanceId: receipt.installation.instanceId, restartRequired: false });
    expect(installations).toEqual([]);
  });

  it("converges manual ZIP import with ontoplato-market.json through MarketInstaller while keeping overwrite checks", async () => {
    const installer = new MarketInstaller(new Map([["skill", skillMarketOwner]]), javaMarketInstallations, () => "5.1.0");
    const zipBytes = makeSkillZip("1.0.0", "invoice-check", "Invoice Check");
    const imported = await importMarketSkillArchive(
      installer, "domain-a", "admin", zipBytes, { token: "t", locale: "en" }, false,
    );
    expect(imported.skill.id).toBe("invoice-check");
    expect(imported.installation.id).toBe("example:skill:invoice-check");
    expect(imported.guidance?.settingsPath).toBe("Agent Settings → Skills");

    // Repeat upload without overwrite is refused with SKILL_EXISTS.
    await expect(importMarketSkillArchive(
      installer, "domain-a", "admin", zipBytes, { token: "t", locale: "en" }, false,
    )).rejects.toMatchObject({ status: 409, code: "SKILL_EXISTS" });

    // Repeat upload with overwrite=true replaces via MarketInstaller and keeps single instanceId.
    const zip2 = makeSkillZip("1.1.0", "invoice-check", "Invoice Check v2");
    const updated = await importMarketSkillArchive(
      installer, "domain-a", "admin", zip2, { token: "t", locale: "en" }, true,
    );
    expect(updated.installation.instanceId).toBe(imported.installation.instanceId);
    expect(updated.installation.version).toBe("1.1.0");
  });
});

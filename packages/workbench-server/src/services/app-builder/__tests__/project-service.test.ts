import { randomUUID } from "node:crypto";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { PREVIEW_WRITE_FORBIDDEN } from "@ontomato/contracts/execution-context";
import type { WorkspaceFile } from "@ontomato/contracts/workspaces";
import {
  APPLICATION_ASSET_MAX_FILE_BYTES,
  APPLICATION_ASSET_MAX_TOTAL_BYTES,
} from "@ontomato/contracts/application-assets";
import {
  APPLICATION, APPLICATION_CREATE_DRAFT, APPLICATION_DELETE_DRAFT, APPLICATION_PUBLISH_BUILDER_SOURCE,
  APPLICATION_RESTORE_SOURCE_COMMIT, APPLICATION_ROLLBACK_BUILDER_RELEASE, APPLICATION_SYNC_BUILDER_SOURCE,
  APPLICATION_UPDATE_BUILDER_META, APPLICATION_UPLOAD_BUILDER_ASSET,
} from "@ontomato/contracts/platform-object-types";
import { panelRecordListSchema, panelRecordSchema } from "@ontomato/contracts/panel-projection";
import { isApplicationPanelUse, type ProductPanelInput, type ProductProjectionInput } from "@ontomato/contracts/product-panels";
import { RuntimeClient } from "../../../infrastructure/agent-runtime/client";
import { findCurrentProduct, findCurrentProducts, type CurrentProductRow } from "../../../infrastructure/product-current";
import { BackendResponseError, backendDelete, backendGet, backendPost, backendPut } from "../../../utils/backend-client";
import type { ObjectDecisionRequest } from "../../product-governance/authorization";
import { HttpError } from "../../../utils/errors";
import { assistantService } from "../../assistant/service";
import { readOwnedSessionDirectoryRecord } from "../../assistant/session-directory";
import { saveCurrentPanel, saveCurrentProjection, validateApplicationPanelReferences, validateProjectionForSave } from "../../product-panels/current";
import { validateCurrentProductReferences } from "../../product-panels/references";
import { clearProductStorageCache } from "../../../infrastructure/product-storage-client";
import { notifyProductDefinitionChanged } from "../../product-panels/definition-stream";
import type { applicationCatalogueClient } from "../../product-panels/application-catalogue";
import { panelServerOperation, registeredPanelOperation, type PanelOperationHost } from "../../product-panels/server-operations";
import * as componentPackagesStore from "../../component-packages/store";
import { ApplicationBuilderReadAdapter, applicationBuilderPanelDataReadRegistrations } from "../application-panel-reads";
import { appBuilderProjectStore, type AppBuilderProjectRow, type AppBuilderReleaseRow, type OwnedResourceKind } from "../project-store";
import { applicationAssetsStore, type ApplicationAssetRecord } from "../../application-assets/store";
import { readApplicationPreviewDescriptor, resolveApplicationPreviewMember } from "../preview-service";
import {
  authorizeBuilderProject, createDraftProject, deleteApplicationBuilderDraft,
  ensureMaterializedWorkspace, getBuilderProject, publishApplicationBuilderSource, publishApplicationSourceFiles,
  readBuilderSourceFiles, readOtherActiveRunCount, restoreApplicationSourceCommit, rollbackApplicationBuilderRelease,
  syncApplicationBuilderSource, updateDraftProjectMeta, type BuilderProjectDetail,
} from "../project-service";
import { decodeFileText, parseApplicationSource, serializeApplicationSource, type ApplicationSourceManifest } from "../source-codec";

vi.mock("../sdk", async original => ({
  ...(await original<typeof import("../sdk")>()),
  readCurrentAppSdkComponents: async () => ({
    version: "1.0.0",
    digest: "d".repeat(64),
    catalogue: {
      version: "1.0.0",
      components: [
        {
          componentId: "ObjectSummary",
          module: "@ontomato/sdk/base",
          exportName: "ObjectSummary",
          role: "presentation" as const,
          meaning: "Summary",
          data: {},
          ports: { props: [], events: [], slots: [] },
        },
        {
          componentId: "ObjectList",
          module: "@ontomato/sdk/base",
          exportName: "ObjectList",
          role: "control" as const,
          meaning: "List",
          data: { rows: { results: ["panelRecordQuery", "panelRecordList"], required: false } },
          ports: { props: [], events: [], slots: [] },
        },
      ],
    },
  }),
}));
vi.mock("../../skills/registry-manager", () => ({ skillRegistryManager: {} }));
vi.mock("../../../infrastructure/postgres", async original => ({
  ...await original<typeof import("../../../infrastructure/postgres")>(),
  getPostgresPool: () => ({ connect: async () => transactionClient(), query: async () => ({ rows: [] }) }),
}));
vi.mock("../access", () => ({ assertAppBuilderAccess: async () => {} }));
vi.mock("../../../utils/backend-client", async importOriginal => ({
  ...await importOriginal<typeof import("../../../utils/backend-client")>(),
  backendGet: vi.fn(), backendPost: vi.fn(), backendPut: vi.fn(), backendDelete: vi.fn(),
}));
vi.mock("../../../infrastructure/product-current", async importOriginal => ({
  ...await importOriginal<typeof import("../../../infrastructure/product-current")>(),
  findCurrentProduct: vi.fn(), findCurrentProducts: vi.fn(),
}));
vi.mock("../../product-panels/current", async importOriginal => ({
  ...await importOriginal<typeof import("../../product-panels/current")>(),
  saveCurrentPanel: vi.fn(), saveCurrentProjection: vi.fn(), validateApplicationPanelReferences: vi.fn(),
  validateProjectionForSave: vi.fn(),
}));
vi.mock("../../product-panels/references", async importOriginal => ({
  ...await importOriginal<typeof import("../../product-panels/references")>(),
  validateCurrentProductReferences: vi.fn(),
}));
vi.mock("../../product-panels/definition-stream", () => ({ notifyProductDefinitionChanged: vi.fn() }));
vi.mock("../../assistant/service", () => ({ assistantService: { deleteWorkspaceSessions: vi.fn() } }));
vi.mock("../../assistant/session-directory", () => ({ readOwnedSessionDirectoryRecord: vi.fn() }));


type OpeningAccess = Awaited<ReturnType<ReturnType<typeof applicationCatalogueClient>["publishSource"]>>;

const owner = { domainId: "school", userId: "alice" };
const other = { ...owner, userId: "bob" };
const credentials = { locale: "en", token: "alice" };
const partner = { ...credentials, token: "bob" };
const applicationEditParams = { objectKind: "APPLICATION", objectKindLabel: "Application", verb: "EDIT", verbLabel: "Edit" };
const outsider = { ...credentials, token: "visitor" };
const date = new Date("2026-11-25T00:00:00Z");
const panelId = "shared-panel";
const projectionId = "shared-projection";
const panelPath = `panels/${panelId}/panel.html`;
const originalPanel: ProductPanelInput = {
  name: "Inventory", description: "Panel description", visibility: "domain",
  manifest: { components: {}, state: {}, members: { summary: { target: { projectionId } } } },
  content: {
    html: "<section>Base</section>\n", module: "export default () => {};",
    recipes: "# Inventory", style: ".item { display: block; }",
    messages: { en: { "panel.name": "Inventory" }, "zh-CN": { "panel.name": "库存" } },
  },
  theme: { dark: { "--color-text-primary": "#eee" } },
};
const projection: ProductProjectionInput = {
  name: "Summary", description: "Records", visibility: "domain", componentId: "@ontomato/sdk:ObjectSummary",
  inputs: {}, outputs: {}, config: {}, data: {}, operations: {},
};
function application(appId: string): ApplicationSourceManifest {
  return {
    declaration: {
      names: { en: "Inventory", "zh-CN": "库存" },
      descriptions: { en: "Track supplies", "zh-CN": "跟踪物料" },
      icon: "builder",
      groups: [{ key: "main", names: { en: "Main" }, sort: 0 }],
    },
    entry: { path: `/applications/${appId}`, renderer: "panels" },
    initialOpenEntryIds: [], allowStandalone: false,
    framePanelId: "builtin-product-platform-frame",
    theme: { light: { "--color-text-primary": "#223344" }, dark: { "--color-text-primary": "#eee" } },
    panelUses: [{
      id: "main", pageKey: "inventory", path: `/applications/${appId}/main`, panelId,
      groupKey: "main", pageComposer: "none",
      inputs: { account: { literal: "school" } }, defaultAgent: { kind: "preset", agentKind: "app-builder" },
      icon: "builder", names: { en: "Inventory", "zh-CN": "库存" },
      descriptions: { en: "Stock", "zh-CN": "存货" },
    }],
    delivery: { panels: [panelId], projections: [projectionId], agents: [], skills: [], packages: [] },
  };
}
const apps = new Map<string, ApplicationSourceManifest>();
const managedApps = new Set<string>();
const projects = new Map<string, AppBuilderProjectRow>();
const current = { panel: new Map<string, CurrentProductRow>(), projection: new Map<string, CurrentProductRow>() };
const workspaces = new Map<string, {
  slot: string; name: string; commits: Map<string, WorkspaceFile[]>; head: string; working: WorkspaceFile[]; activeRunCount: number;
}>();
const appAssets = new Map<string, ApplicationAssetRecord[]>();
const releases: AppBuilderReleaseRow[] = [];
const timeline: string[] = [];
let activeClient: ReturnType<typeof transactionClient> | undefined;

function snapshot<K, V>(map: Map<K, V>) {
  const entries = [...map];
  return () => {
    map.clear();
    for (const [key, value] of entries) map.set(key, value);
  };
}

function transactionClient() {
  const client = {
    async query(sql: string) {
      if (sql === "BEGIN") {
        activeClient = client;
        rollbacks = [snapshot(current.panel), snapshot(current.projection), snapshot(appAssets)];
      }
      if (sql === "ROLLBACK") for (const restore of rollbacks) restore();
      return { rows: [] };
    },
    release() { activeClient = undefined; },
  };
  let rollbacks: (() => void)[] = [];
  return client;
}

afterEach(() => { vi.unstubAllEnvs(); });
let commitSequence = 0;
const nextCommit = () => (++commitSequence).toString(16).padStart(40, "0");
const answer = (body: unknown) => ({ text: JSON.stringify(body), status: 200, statusText: "OK", headers: new Headers() });

function setResource(kind: OwnedResourceKind, id: string, definition: Record<string, unknown>, ownerAppId?: string | null) {
  const prev = current[kind].get(id);
  current[kind].set(id, {
    id, definition, domainId: owner.domainId, ownerId: owner.userId,
    ownerAppId: ownerAppId !== undefined ? ownerAppId : (prev?.ownerAppId ?? null),
    revision: (prev?.revision ?? 0) + 1, createdAt: date, updatedAt: date,
  });
}

const request = vi.fn(async function (
  this: RuntimeClient, resource: string, method?: string, input?: unknown,
) {
  const body = input as { name?: string; commit?: string; runId?: string; files?: WorkspaceFile[]; file?: WorkspaceFile; baseline?: WorkspaceFile[] } | undefined;
  const url = new URL(resource, "http://runtime.test");
  if (url.pathname === "/v1/workspaces/states") {
    const { workspaces: targets } = input as { workspaces: Array<{ id: string; owner: string }> };
    return { states: targets.map(({ id, owner }) => {
      const workspace = workspaces.get(id);
      if (!workspace || workspace.slot !== owner) throw new HttpError(404, "Workspace not found", "NOT_FOUND");
      return { id, activeRunCount: workspace.activeRunCount, updatedAt: date.toISOString() };
    }) };
  }
  const [, , , existingId, action] = url.pathname.split("/");
  const id = existingId ?? randomUUID();
  if (!existingId && method === "POST") {
    const head = nextCommit();
    workspaces.set(id, { slot: this.workspaceOwnerId!, name: body!.name!, head, commits: new Map([[head, []]]), working: [], activeRunCount: 0 });
  }
  const ws = workspaces.get(id);
  if (!ws || ws.slot !== this.workspaceOwnerId) throw new HttpError(404, "Workspace not found", "NOT_FOUND");
  if (method === "DELETE") {
    if (ws.activeRunCount > 0) throw new HttpError(409, "Workspace has an active run", "WORKSPACE_BUSY");
    timeline.push("workspace");
    workspaces.delete(id);
    return { sessionIds: [] };
  }
  if (action === "uncommitted") {
    const committed = new Map((ws.commits.get(ws.head) ?? []).map(f => [f.path, `${f.encoding}:${f.content}`]));
    const working = new Map(ws.working.map(f => [f.path, `${f.encoding}:${f.content}`]));
    const changed = new Set<string>();
    for (const [filePath, val] of working) {
      if (committed.get(filePath) !== val) changed.add(filePath);
    }
    for (const filePath of committed.keys()) {
      if (!working.has(filePath)) changed.add(filePath);
    }
    return { files: [...changed].sort((a, b) => a.localeCompare(b)) };
  }
  if (action === "restore") {
    if (ws.activeRunCount > 0) throw new HttpError(409, "Workspace has an active run", "WORKSPACE_BUSY");
    const targetFiles = ws.commits.get(body!.commit!);
    if (!targetFiles) throw new HttpError(404, "Commit not found", "NOT_FOUND");
    ws.head = nextCommit();
    ws.working = targetFiles.map(f => ({ ...f }));
    ws.commits.set(ws.head, ws.working);
    return { commit: ws.head };
  }
  if (action === "files" && method === "POST") {
    if (ws.activeRunCount > 0) throw new HttpError(409, "Workspace has an active run", "WORKSPACE_BUSY");
    const uploaded = body!.file!;
    const byteSize = (file: WorkspaceFile) =>
      file.encoding === "base64" ? Buffer.from(file.content, "base64").byteLength : Buffer.byteLength(file.content);
    const size = byteSize(uploaded);
    const nextWorking = [...ws.working.filter(f => f.path !== uploaded.path), uploaded];
    const total = nextWorking.reduce((sum, file) => sum + byteSize(file), 0);
    if (size > APPLICATION_ASSET_MAX_FILE_BYTES || total > APPLICATION_ASSET_MAX_TOTAL_BYTES) {
      throw new HttpError(413, "Workspace size limit exceeded", "SOURCE_TOO_LARGE");
    }
    ws.working = nextWorking;
    ws.head = nextCommit();
    ws.commits.set(ws.head, [...ws.working]);
    return { commit: ws.head, path: uploaded.path, size };
  }
  if (action === "import") {
    if (ws.activeRunCount > 0) throw new HttpError(409, "Workspace has an active run", "WORKSPACE_BUSY");
    let baselineCommit: string | undefined;
    if (body!.baseline) {
      baselineCommit = nextCommit();
      ws.commits.set(baselineCommit, body!.baseline);
    }
    ws.head = nextCommit();
    ws.working = body!.files!;
    ws.commits.set(ws.head, ws.working);
    return { commit: ws.head, baselineCommit };
  }
  const ref = body?.commit ?? url.searchParams.get("commit");
  const files = ref ? ws.commits.get(ref) : ws.working;
  if (!files) throw new Error("Unexpected commit");
  if (action === "export") return { commit: ref, files };
  if (action === "tree") return {
    files: files.map(file => ({
      path: file.path,
      size: file.encoding === "base64" ? Buffer.from(file.content, "base64").byteLength : Buffer.byteLength(file.content),
    })),
  };
  return { id, name: ws.name, headCommit: ws.head, activeRunCount: ws.activeRunCount, createdAt: date.toISOString(), updatedAt: date.toISOString() };
});

beforeEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  clearProductStorageCache();
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service");
  for (const map of [apps, projects, current.panel, current.projection, workspaces, appAssets]) map.clear();
  timeline.length = 0;
  releases.length = 0;
  commitSequence = 0;
  setResource("panel", panelId, originalPanel);
  setResource("projection", projectionId, projection);
  current.panel.set("builtin-product-platform-frame", {
    id: "builtin-product-platform-frame",
    definition: {
      name: "Platform application frame", description: "Application frame", visibility: "platform",
      manifest: { components: {}, state: {}, members: {} },
      content: { html: "<div id=\"app\"></div>", messages: { en: { "panel.name": "Platform application frame" } } },
    },
    domainId: null, ownerId: null, revision: 1, createdAt: date, updatedAt: date,
  });
  vi.spyOn(appBuilderProjectStore, "findByAppId").mockImplementation(async (_domain, id) => projects.get(id) ?? null);
  vi.spyOn(appBuilderProjectStore, "findByAppIdForUpdate").mockImplementation(async (_domain, id) => projects.get(id) ?? null);
  vi.spyOn(appBuilderProjectStore, "listByAppIds").mockImplementation(async (_domain, ids) =>
    new Map([...projects].filter(([id]) => ids.includes(id))));
  vi.spyOn(appBuilderProjectStore, "listDraftsForAuthor").mockImplementation(async (_domain, userId) =>
    [...projects.values()].filter(row => (row.createdBy === userId || row.coauthorIds.includes(userId)) && row.draftMeta !== null));
  vi.spyOn(appBuilderProjectStore, "insertProject").mockImplementation(async row => {
    const project: AppBuilderProjectRow = {
      coauthorIds: [],
      lastSyncedCommit: null,
      lastSyncedFingerprint: null,
      ...row,
      createdAt: date.toISOString(),
      updatedAt: date.toISOString(),
    };
    projects.set(row.appId, project);
    return project;
  });
  vi.spyOn(appBuilderProjectStore, "markSynced").mockImplementation(async (_domain, id, fingerprint, commit, clearDraft) => {
    const project = projects.get(id)!;
    project.lastSyncedCommit = commit;
    project.lastSyncedFingerprint = fingerprint;
    if (clearDraft) project.draftMeta = null;
    return project;
  });
  vi.spyOn(appBuilderProjectStore, "deleteProject").mockImplementation(async (_domain, id) => {
    timeline.push("project");
    projects.delete(id);
  });
  vi.spyOn(appBuilderProjectStore, "recordRelease").mockImplementation(async input => {
    const release = { id: randomUUID(), createdAt: date.toISOString(), ...input };
    releases.push(release);
    return release;
  });
  vi.spyOn(appBuilderProjectStore, "listReleases").mockImplementation(async (_domain, id) => releases.filter(r => r.appId === id));
  vi.spyOn(applicationAssetsStore, "listAll").mockImplementation(async (_domain, id) => [...(appAssets.get(id) ?? [])]);
  vi.spyOn(applicationAssetsStore, "listManifest").mockImplementation(async (_domain, id) => {
    const manifest: Record<string, { digest: string; mime: ApplicationAssetRecord["mime"]; size: number }> = {};
    for (const item of appAssets.get(id) ?? []) {
      manifest[item.path] = { digest: item.digest, mime: item.mime, size: item.size };
    }
    return manifest;
  });
  vi.spyOn(applicationAssetsStore, "replaceAll").mockImplementation(async (_domain, id, items) => {
    appAssets.set(id, [...items]);
  });
  vi.spyOn(applicationAssetsStore, "deleteAll").mockImplementation(async (_domain, id) => {
    appAssets.delete(id);
  });
  vi.spyOn(RuntimeClient.prototype, "request").mockImplementation(request);
  vi.spyOn(RuntimeClient.prototype, "bytes").mockImplementation(async function (this: RuntimeClient, resource) {
    const url = new URL(resource, "http://runtime.test");
    const workspace = workspaces.get(url.pathname.split("/")[3])!;
    expect(workspace.slot).toBe(this.workspaceOwnerId);
    const ref = url.searchParams.get("commit");
    const file = (ref ? workspace.commits.get(ref)! : workspace.working).find(item => item.path === url.searchParams.get("path"))!;
    return Buffer.from(file.content, file.encoding);
  });
  vi.mocked(findCurrentProduct).mockImplementation(async (_domain, kind, id) => current[kind].get(id));
  vi.mocked(findCurrentProducts).mockImplementation(async (_domain, kind, ids) =>
    new Map([...current[kind]].filter(([id]) => ids.includes(id))));
  vi.mocked(saveCurrentPanel).mockImplementation(async (_owner, _credentials, id, input) => {
    setResource("panel", id, input);
    throw new Error("Unexpected panel save");
  });
  vi.mocked(saveCurrentProjection).mockRejectedValue(new Error("Unexpected projection save"));
  vi.mocked(validateProjectionForSave).mockResolvedValue(undefined);
  vi.mocked(validateCurrentProductReferences).mockResolvedValue(undefined);
  vi.mocked(assistantService.deleteWorkspaceSessions).mockImplementation(async () => { timeline.push("sessions"); });
  vi.mocked(backendGet).mockImplementation(async (_operation, raw, options) => {
    const { pathname, searchParams } = new URL(raw, "http://java.test");
    const id = pathname.split("/").at(-1)!;
    const summary = (appId: string, app: ApplicationSourceManifest) => ({
      id: appId, source: "domain", canMaintain: options?.headers?.tk !== "visitor",
      canEditEntries: app.entry.renderer === "panels" && appId !== "app-connected",
      canCopy: true,
      allowStandalone: app.allowStandalone ?? true, entryCount: app.panelUses.length, names: app.declaration.names, descriptions: app.declaration.descriptions, icon: app.declaration.icon,
    });
    if (id === "catalogue") return answer({ success: true, data: { rows: [...apps].map(([id, app]) => summary(id, app)) } });
    if (id === "applications") return answer({ success: true, data: [] });
    if (id === "panel-uses") {
      expect(searchParams.get("purpose")).toBe("management");
      const appId = pathname.split("/").at(-2)!;
      const { initialOpenEntryIds: _opening, ...app } = apps.get(appId)!;
      return answer({
        success: true,
        data: {
          applicationId: appId,
          ...app,
          entry: { ...app.entry, home: app.panelUses[0]?.path ?? app.entry.path, ...(app.panelUses[0] && { entryKey: app.panelUses[0].id }) },
        },
      });
    }
    const app = apps.get(id);
    if (!app) throw new HttpError(404, "No application", "NOT_FOUND");
    if (searchParams.get("purpose") === "builder-snapshot" && options?.headers?.tk === "visitor") {
      throw new BackendResponseError(403, JSON.stringify({
        code: "PRODUCT_FORBIDDEN", message: "Application edit permission required", params: applicationEditParams,
      }));
    }
    if (searchParams.get("purpose") === "builder-edit") {
      if (options?.headers?.tk === "visitor")
        throw new BackendResponseError(403, JSON.stringify({
          code: "FORBIDDEN", message: "Application cannot be edited in App Builder", params: applicationEditParams,
        }));
      if (app.entry.renderer !== "panels")
        throw new HttpError(403, "Application cannot be edited in App Builder", "FORBIDDEN");
      const { names, descriptions, icon } = app.declaration;
      return answer({ success: true, data: { names, descriptions, icon } });
    }
    return answer({ success: true, data: { ...summary(id, app), groups: app.declaration.groups, entry: app.entry, panelUses: app.panelUses } });
  });
  vi.mocked(backendPost).mockImplementation(async (_operation, raw, values) => {
    const url = new URL(raw, "http://java.test");
    if (url.pathname === "/authorization/objects/decide-batch") {
      const { requests } = values as { requests: unknown[] };
      return answer({ decisions: requests.map(() => ({ allowed: true })) });
    }
    if (url.pathname === "/internal/product-storage/list") {
      const { kind, domainId, ids } = values as { kind: "PANEL" | "PROJECTION" | "COMPONENT" | "OBJECT_DETAIL"; domainId?: string; ids?: string[] };
      if (kind !== "PANEL" && kind !== "PROJECTION") return answer({ items: [], total: 0 });
      const map = kind === "PANEL" ? current.panel : current.projection;
      const items = [...map.values()]
        .filter(row => (!domainId || row.domainId === domainId) && (!ids || ids.includes(row.id)))
        .map(row => ({
          domainId: row.domainId ?? owner.domainId,
          kind,
          id: row.id,
          ownerId: row.ownerId ?? owner.userId,
          ownerAppId: row.ownerAppId ?? null,
          name: typeof row.definition.name === "string" ? row.definition.name : "",
          status: "ACTIVE",
          revision: row.revision,
          storageVersion: String(row.revision),
          definition: row.definition,
          createdAt: row.createdAt.toISOString(),
          updatedAt: row.updatedAt.toISOString(),
        }));
      return answer({ items, total: items.length });
    }
    if (url.pathname === "/internal/product-storage/policy-catalog") {
      const { domainId } = values as { domainId: string };
      const toItems = (map: Map<string, CurrentProductRow>) => [...map.values()]
        .filter(row => row.domainId === domainId)
        .map(row => ({
          id: row.id,
          label: typeof row.definition.name === "string" && row.definition.name.trim() ? row.definition.name.trim() : row.id,
          ownerId: row.ownerId ?? owner.userId,
        }));
      return answer({ panels: toItems(current.panel), projections: toItems(current.projection), components: [] });
    }
    if (url.pathname === "/internal/product-storage/get") {
      const { kind, domainId, ids } = values as { kind: "PANEL" | "PROJECTION"; domainId: string; ids: string[] };
      const map = kind === "PANEL" ? current.panel : current.projection;
      const items = ids.flatMap(id => {
        const row = map.get(id);
        return row && row.domainId === domainId ? [{
          domainId: row.domainId,
          kind,
          id: row.id,
          ownerId: row.ownerId ?? owner.userId,
          ownerAppId: row.ownerAppId ?? null,
          name: typeof row.definition.name === "string" ? row.definition.name : "",
          status: "ACTIVE",
          revision: row.revision,
          storageVersion: String(row.revision),
          definition: row.definition,
          createdAt: row.createdAt.toISOString(),
          updatedAt: row.updatedAt.toISOString(),
        }] : [];
      });
      return answer({ items, unchangedIds: [] });
    }
    if (url.pathname === "/internal/product-storage/batch-upsert") {
      const { domainId, items } = values as {
        domainId: string;
        items: Array<{ kind: "PANEL" | "PROJECTION"; id: string; ownerId: string; ownerAppId?: string | null; name: string; definition: Record<string, unknown> }>;
      };
      const records = items.map(item => {
        const kind: OwnedResourceKind = item.kind === "PANEL" ? "panel" : "projection";
        setResource(kind, item.id, item.definition, item.ownerAppId ?? null);
        const saved = current[kind].get(item.id)!;
        return {
          domainId,
          kind: item.kind,
          id: item.id,
          ownerId: item.ownerId,
          ownerAppId: saved.ownerAppId ?? null,
          name: item.name,
          status: "ACTIVE",
          revision: saved.revision,
          storageVersion: String(saved.revision),
          definition: saved.definition,
          createdAt: saved.createdAt.toISOString(),
          updatedAt: saved.updatedAt.toISOString(),
        };
      });
      return answer({ records });
    }
    if (url.pathname.endsWith("/internal/product-storage/platform-component-packages/list")) {
      return answer({ releases: [] });
    }
    if (url.pathname.endsWith("/internal/product-storage/platform-component-packages/get")) {
      return answer({ release: null });
    }
    if (url.pathname.endsWith("/authorization/objects/read-ranges")) {
      const { verbs } = values as { verbs: string[] };
      return answer({
        ranges: Object.fromEntries(verbs.map(verb => [verb, { authorId: owner.userId, objectIds: [], all: true }])),
      });
    }
    if (url.pathname.endsWith("/entry-dependencies")) {
      const { candidates } = values as { candidates: Array<{ entryId: string; roots: { panelIds: string[] } }> };
      return answer({ success: true, data: { entries: candidates.map(({ entryId, roots }) => ({
        entryKey: entryId,
        dependencies: roots.panelIds.map(objectKey => ({ objectType: "PANEL", objectKey, verb: "USE" })),
      })) } });
    }
    const id = url.pathname.split("/").at(-2)!;
    if (url.pathname.endsWith("/local-write")) {
      if (!apps.has(id)) throw new HttpError(404, "Application not found", "NOT_FOUND");
      if (managedApps.has(id)) throw new HttpError(409, "Transfer to local maintenance", "MARKET_INSTALLATION_MANAGED");
      return { ...answer(null), status: 204 };
    }
    const registration = values as ApplicationSourceManifest;
    if (url.pathname.endsWith("/entry-resolution")) {
      const uses = registration.panelUses;
      const panelUses = uses.filter(isApplicationPanelUse);
      const active = panelUses.find(use => use.id === url.searchParams.get("entryId")) ?? panelUses[0];
      if (!active) throw new HttpError(404, "Application entry not found", "NOT_FOUND");
      const visible = uses.filter(use => use.inMenu !== false);
      const visibleKeys = new Set(visible.map(use => use.groupKey).filter(Boolean));
      return answer({ success: true, data: {
        applicationId: id,
        use: active,
        framePanelId: registration.framePanelId ?? "builtin-product-platform-frame",
        ...(registration.theme && { theme: registration.theme }),
        menu: {
          names: registration.declaration.names,
          groups: (registration.declaration.groups ?? []).filter(group => visibleKeys.has(group.key)),
          panelUses: visible,
          singleEntry: visible.length === 1,
        },
        uses,
      } });
    }
    const uses = registration.panelUses.filter(isApplicationPanelUse);
    const initialOpenEntries = registration.initialOpenEntryIds?.map(entry => ({
      entryId: `${id}/${entry}`, roots: { panelIds: [uses.find(use => use.id === entry)!.panelId], agentIds: [] },
    }));
    return answer({ success: true, data: { references: {
      domainId: owner.domainId, applicationId: id, framePanelId: registration.framePanelId,
      uses: uses.map(use => ({ id: use.id, panelId: use.panelId })),
      delivery: { panels: registration.delivery?.panels ?? [], projections: registration.delivery?.projections ?? [] },
      ...(initialOpenEntries?.length && { initialOpenEntries }),
    } } });
  });
  vi.mocked(backendPut).mockImplementation(async (_operation, raw, values) => {
    const id = new URL(raw, "http://java.test").pathname.split("/").at(-2)!;
    const { registration, products = [], declaredOwnedTargets = [] } = values as {
      registration: ApplicationSourceManifest & { draftOwnerUserId?: string; draftCoauthorIds?: string[] };
      products?: Array<{ kind: "PANEL" | "PROJECTION"; id: string; ownerId: string; ownerAppId?: string | null; name: string; definition: Record<string, unknown> }>;
      declaredOwnedTargets?: Array<{ kind: "PANEL" | "PROJECTION"; id: string }>;
    };
    for (const target of declaredOwnedTargets) {
      const kind: OwnedResourceKind = target.kind === "PANEL" ? "panel" : "projection";
      const existing = current[kind].get(target.id);
      if (existing) {
        if (existing.ownerAppId && existing.ownerAppId !== id) {
          throw new BackendResponseError(409, JSON.stringify({
            code: "RESOURCE_OWNED_BY_ANOTHER_APP",
            message: `${target.kind} '${target.id}' is owned by application '${existing.ownerAppId}'`,
          }));
        }
        if (!existing.ownerAppId) {
          throw new BackendResponseError(409, JSON.stringify({
            code: "RESOURCE_NOT_OWNED_BY_APP",
            message: `${target.kind} '${target.id}' is not owned by application '${id}'`,
          }));
        }
      }
    }
    for (const item of products) {
      const kind: OwnedResourceKind = item.kind === "PANEL" ? "panel" : "projection";
      setResource(kind, item.id, item.definition, item.ownerAppId ?? null);
    }
    const { draftOwnerUserId: _draftOwner, draftCoauthorIds: _draftCoauthors, ...stored } = registration;
    apps.set(id, stored);
    const data: { openingAccess: OpeningAccess } = {
      openingAccess: { granted: ["Current panel"], notGranted: ["Borrowed metric"] },
    };
    return answer({ success: true, data });
  });
  vi.mocked(validateApplicationPanelReferences).mockImplementation(async (_request, _locale, client) => {
    expect(client).toBe(activeClient);
  });
  vi.mocked(backendDelete).mockImplementation(async (_operation, raw) => {
    timeline.push("application");
    const deletedId = new URL(raw, "http://java.test").pathname.split("/").at(-1)!;
    apps.delete(deletedId);
    for (const map of [current.panel, current.projection]) {
      for (const [id, row] of map) {
        if (row.ownerAppId === deletedId) map.set(id, { ...row, ownerAppId: null });
      }
    }
    return answer(null);
  });
});

function published(id: string) {
  const app = application(id);
  apps.set(id, app);
  const p = current.panel.get(panelId);
  if (p && !p.ownerAppId) current.panel.set(panelId, { ...p, ownerAppId: id });
  const pr = current.projection.get(projectionId);
  if (pr && !pr.ownerAppId) current.projection.set(projectionId, { ...pr, ownerAppId: id });
  return app;
}
function editWorkingPanel(project: AppBuilderProjectRow, html: string) {
  const workspace = workspaces.get(project.workspaceId)!;
  workspace.working = workspace.working.map(file => file.path === panelPath ? { ...file, encoding: "utf8", content: html } : file);
}
function readWorkingPanel(project: AppBuilderProjectRow) {
  return decodeFileText(workspaces.get(project.workspaceId)!.working.find(file => file.path === panelPath)!);
}

function acceptCurrentProductSaves() {
  vi.mocked(saveCurrentPanel).mockImplementation(async (_owner, _credentials, id, input, _revision, _access, client) => {
    expect(client).toBe(activeClient);
    setResource("panel", id, input);
    return {
      ...input, id, domainId: owner.domainId, ownerId: owner.userId, revision: current.panel.get(id)!.revision,
      createdAt: date.toISOString(), updatedAt: date.toISOString(), editable: true,
    };
  });
  vi.mocked(saveCurrentProjection).mockImplementation(async (_owner, _credentials, id, request, _solePanel, client) => {
    expect(client).toBe(activeClient);
    if (!("data" in request)) throw new Error("Expected an ordinary projection");
    const { revision: _revision, ...input } = request;
    setResource("projection", id, input);
    return {
      ...input, id, domainId: owner.domainId, ownerId: owner.userId, revision: current.projection.get(id)!.revision,
      createdAt: date.toISOString(), updatedAt: date.toISOString(), editable: true,
    };
  });
}

it("rolls back a failed draft publication and allows the corrected source to be published", async () => {
  acceptCurrentProductSaves();
  const draft = await createDraftProject(owner, credentials, { name: "Inventory" });
  const manifest = application(draft.appId);
  const firstPanel = "inventory-a-list";
  const secondPanel = "inventory-b-detail";
  const newProjection = "inventory-summary";
  manifest.panelUses[0] = { ...manifest.panelUses.filter(isApplicationPanelUse)[0]!, panelId: firstPanel };
  manifest.panelUses.push({
    id: "detail", panelId: secondPanel, pageKey: "detail", path: `${manifest.entry.path}/detail`, names: { en: "Detail" },
  });
  manifest.delivery = { ...manifest.delivery!, panels: [firstPanel, secondPanel], projections: [newProjection] };
  const newPanel = {
    ...originalPanel,
    manifest: { ...originalPanel.manifest, members: { summary: { target: { projectionId: newProjection } } } },
  };
  const files = serializeApplicationSource({
    kind: "panel", appId: draft.appId, application: manifest,
    panels: [{ id: firstPanel, revision: 0, input: newPanel }, { id: secondPanel, revision: 0, input: newPanel }],
    projections: [{ id: newProjection, revision: 0, input: projection }],
  });
  const state = () => ({
    panels: [...current.panel], projections: [...current.projection], assets: [...appAssets],
    applications: [...apps], releases: [...releases],
  });
  const original = state();
  vi.mocked(validateCurrentProductReferences).mockImplementation(async (_owner, _credentials, kind, id, input) => {
    if (kind === "panel" && id === secondPanel && "content" in input && input.content.html === newPanel.content.html)
      throw new HttpError(400, "Invalid output connection", "PANEL_PORT_MISMATCH");
  });

  await expect(publishApplicationSourceFiles(owner, credentials, draft.appId, files))
    .rejects.toMatchObject({ code: "PANEL_PORT_MISMATCH" });
  expect(state()).toEqual(original);
  expect(notifyProductDefinitionChanged).not.toHaveBeenCalled();

  const corrected = files.map(file => file.path === `panels/${secondPanel}/panel.html`
    ? { ...file, content: "<section>Corrected</section>\n" }
    : file);
  vi.mocked(backendPut).mockRejectedValueOnce(new HttpError(409, "Catalogue refused publication", "CATALOGUE_CONFLICT"));
  await expect(publishApplicationSourceFiles(owner, credentials, draft.appId, corrected))
    .rejects.toMatchObject({ code: "CATALOGUE_CONFLICT" });
  expect(state()).toEqual(original);
  expect(notifyProductDefinitionChanged).not.toHaveBeenCalled();

  vi.mocked(notifyProductDefinitionChanged).mockImplementation(async () => {
    expect(activeClient).toBeUndefined();
    expect(apps.has(draft.appId)).toBe(true);
  });
  await expect(publishApplicationSourceFiles(owner, credentials, draft.appId, corrected))
    .resolves.toMatchObject({ appId: draft.appId });
  expect(current.panel.has(firstPanel)).toBe(true);
  expect(current.panel.has(secondPanel)).toBe(true);
  expect(current.projection.has(newProjection)).toBe(true);
});

it("preserves a published application's rows and assets when Java refuses the update", async () => {
  acceptCurrentProductSaves();
  const appId = "app-java-refusal";
  const manifest = published(appId);
  const changedPanel = { ...originalPanel, name: "Updated inventory" };
  const changedProjection = { ...projection, name: "Updated summary" };
  const bytes = Buffer.from("000001000100000000000000", "hex");
  const previousAsset: ApplicationAssetRecord = {
    path: "assets/old.png", bytes, size: bytes.length, digest: "a".repeat(64), mime: "image/png",
  };
  appAssets.set(appId, [previousAsset]);
  const files = [
    ...serializeApplicationSource({
      kind: "panel", appId, application: manifest,
      panels: [{ id: panelId, revision: 1, input: changedPanel }],
      projections: [{ id: projectionId, revision: 1, input: changedProjection }],
    }),
    { path: "assets/new.png", encoding: "base64" as const, content: "iVBORw0KGgo=" },
  ];
  const oldPanel = current.panel.get(panelId);
  const oldProjection = current.projection.get(projectionId);
  vi.mocked(backendPut).mockImplementationOnce(async (_operation, _raw, values) => {
    const body = values as {
      products?: Array<{ kind: string; id: string; definition: { name?: string } }>;
      declaredOwnedTargets?: Array<{ kind: string; id: string }>;
    };
    expect(current.panel.get(panelId)).toEqual(oldPanel);
    expect(current.projection.get(projectionId)).toEqual(oldProjection);
    expect(body.products?.find(p => p.kind === "PANEL" && p.id === panelId)?.definition.name).toBe(changedPanel.name);
    expect(body.products?.find(p => p.kind === "PROJECTION" && p.id === projectionId)?.definition.name).toBe(changedProjection.name);
    expect(body.declaredOwnedTargets).toEqual([
      { kind: "PANEL", id: panelId },
      { kind: "PROJECTION", id: projectionId },
    ]);
    expect(appAssets.get(appId)?.map(asset => asset.path)).toEqual(["assets/new.png"]);
    throw new HttpError(409, "Catalogue refused publication", "CATALOGUE_CONFLICT");
  });

  await expect(publishApplicationSourceFiles(owner, credentials, appId, files))
    .rejects.toMatchObject({ code: "CATALOGUE_CONFLICT" });
  expect(backendPost).not.toHaveBeenCalledWith(
    expect.anything(),
    expect.stringContaining("/internal/product-storage/batch-upsert"),
    expect.anything(),
    expect.anything(),
  );
  expect(validateApplicationPanelReferences).toHaveBeenCalledWith(
    expect.anything(),
    credentials.locale,
    expect.anything(),
    expect.objectContaining({
      panels: expect.any(Map),
      projections: expect.any(Map),
    }),
  );
  expect(current.panel.get(panelId)).toEqual(oldPanel);
  expect(current.projection.get(projectionId)).toEqual(oldProjection);
  expect(appAssets.get(appId)).toEqual([previousAsset]);
  expect(apps.get(appId)).toEqual(manifest);
  expect(releases).toEqual([]);
  expect(notifyProductDefinitionChanged).not.toHaveBeenCalled();
});

async function deletePublished(id: string, actor = { owner, credentials }) {
  const unused = async () => { throw new Error("Unexpected request"); };
  const host: PanelOperationHost = { initiator: actor, executor: actor, requestWorkbench: unused, request: unused };
  const operation = panelServerOperation("applications.delete");
  if (operation.effect !== "write" || operation.kind !== "action" || operation.targetInput === undefined) throw new Error("Expected a write operation");
  return operation.execute(host, { kind: "object", objectType: APPLICATION, primaryKey: id }, {}, randomUUID());
}

it("keeps Java ownerAppId exclusive to the owning application, never auto-claims standalone panels, and clears ownerAppId on app delete", async () => {
  setResource("panel", "standalone-panel", originalPanel, null);
  published("app-first");
  published("app-second");
  await ensureMaterializedWorkspace(owner, credentials, "app-first");
  const second = await ensureMaterializedWorkspace(owner, credentials, "app-second");
  expect(current.panel.get(panelId)?.ownerAppId).toBe("app-first");
  expect(current.projection.get(projectionId)?.ownerAppId).toBe("app-first");
  expect(current.panel.get("standalone-panel")?.ownerAppId).toBeNull();
  expect((await readBuilderSourceFiles(await authorizeBuilderProject(owner, credentials, "app-second"))).map(file => file.path)).toEqual(["application.json"]);
  expect(second.lastSyncedFingerprint).toMatchObject({ panels: {}, projections: {} });

  const changed = { ...originalPanel, content: { ...originalPanel.content, html: "<section>Live edit</section>" } };
  setResource("panel", panelId, changed);
  setResource("projection", projectionId, { ...projection, name: "Live projection edit" });
  await publishApplicationBuilderSource(owner, credentials, "app-second", { commit: second.lastSyncedCommit! });
  expect(saveCurrentPanel).not.toHaveBeenCalled();
  expect(saveCurrentProjection).not.toHaveBeenCalled();
  expect(current.panel.get(panelId)?.definition).toEqual(changed);

  expect(await deletePublished("app-first")).toMatchObject({ kind: "success" });
  expect(current.panel.get(panelId)?.ownerAppId).toBeNull();
  expect(current.projection.get(projectionId)?.ownerAppId).toBeNull();
});

async function readProjectList(
  reader: typeof owner, credentials: Parameters<typeof authorizeBuilderProject>[1], published: readonly string[] = [],
) {
  const application = applicationBuilderPanelDataReadRegistrations.find(registration => registration.method === "builderProjects")!;
  const context = { owner: reader, credentials, selection: { typeId: APPLICATION, method: "builderProjects" }, params: {} } as never;
  const facts = published.map(id => {
    const { names, descriptions, icon } = apps.get(id)!.declaration;
    return { id, names, descriptions, icon, canEditEntries: true };
  });
  const plan = await application.plan(context);
  return panelRecordListSchema.parse(await plan.present([{ status: "ready", payload: facts }], context));
}

it("lists without snapshots or source files and gates detail, publish and rollback on owned drift", async () => {
  published("app-drift");
  const project = await ensureMaterializedWorkspace(owner, credentials, "app-drift");
  const release = await publishApplicationBuilderSource(owner, credentials, "app-drift", { commit: project.lastSyncedCommit! });
  setResource("panel", panelId, { ...originalPanel, name: "Live edit" });
  vi.mocked(backendGet).mockClear();
  vi.mocked(findCurrentProducts).mockClear();
  request.mockClear();
  const list = await readProjectList(owner, credentials, ["app-drift"]);
  expect(list[0].fields).not.toHaveProperty("hasDrift");
  expect(backendGet).not.toHaveBeenCalledWith("app-builder-panel-uses", expect.anything(), expect.anything());
  expect(findCurrentProducts).not.toHaveBeenCalled();
  expect(request.mock.calls).toEqual([["/v1/workspaces/states", "POST", {
    workspaces: [{ id: project.workspaceId, owner: "app:app-drift" }],
  }]]);
  const presenter = new ApplicationBuilderReadAdapter(owner, credentials);
  const detail = panelRecordSchema.parse(presenter.presentBuilderProject(await getBuilderProject(owner, credentials, "app-drift"), 0));
  expect(detail.outputs?.hasDrift).toBe(true);
  expect(detail.fields.driftItems).toMatchObject({ kind: "json", value: [{ kind: "panel", id: panelId, status: "modified" }] });
  const files = presenter.presentSourceFiles(await readBuilderSourceFiles(await authorizeBuilderProject(owner, credentials, "app-drift")));
  const nestedHtml = files.find(file => file.primaryKey === panelPath);
  expect(nestedHtml).toMatchObject({
    primaryKey: panelPath,
    label: "panel.html",
    fields: { path: panelPath },
  });
  await expect(publishApplicationBuilderSource(owner, credentials, "app-drift", { commit: release.commit }))
    .rejects.toMatchObject({ code: "APPLICATION_SOURCE_DRIFT", status: 409 });
  await expect(rollbackApplicationBuilderRelease(owner, credentials, "app-drift", release.releaseId))
    .rejects.toMatchObject({ code: "APPLICATION_SOURCE_DRIFT", status: 409 });
});

it("publishes only committed content even while conversations are running and never commits uncommitted edits", async () => {
  published("app-run");
  const project = await ensureMaterializedWorkspace(owner, credentials, "app-run");
  const workspace = workspaces.get(project.workspaceId)!;
  const initialized = workspace.head;
  const addNote = (name: string) => {
    workspace.working = [...workspace.working, { path: `notes/${name}.md`, encoding: "utf8", content: name }];
  };
  addNote("committed-change");
  const committed = nextCommit();
  workspace.commits.set(committed, workspace.working);
  workspace.head = committed;

  // Add an uncommitted edit in the working tree: publishing must NOT commit or export it.
  addNote("uncommitted-draft");
  expect(await publishApplicationBuilderSource(owner, credentials, "app-run", {})).toMatchObject({ commit: committed });
  expect(workspace.head).toBe(committed);
  expect(workspace.commits.get(committed)!.map(file => file.path)).toContain("notes/committed-change.md");
  expect(workspace.commits.get(committed)!.map(file => file.path)).not.toContain("notes/uncommitted-draft.md");
  expect(await publishApplicationBuilderSource(owner, credentials, "app-run", { commit: initialized }))
    .toMatchObject({ commit: initialized });

  // Even when multiple conversations are actively running, publishing succeeds using committed history only.
  workspace.activeRunCount = 2;
  const whileRunning = await publishApplicationBuilderSource(owner, credentials, "app-run", {});
  expect(whileRunning.commit).toBe(committed);
  expect(workspace.head).toBe(committed);
  expect(workspace.commits.get(whileRunning.commit)!.map(file => file.path)).not.toContain("notes/uncommitted-draft.md");
  expect(projects.get("app-run")!.lastSyncedCommit).toBe(whileRunning.commit);
  expect(releases.map(item => item.commitId)).toEqual([committed, initialized, committed]);

  // Agent page_action prepareCall freezes current HEAD without committing uncommitted working-tree edits.
  const publishOp = panelServerOperation(APPLICATION_PUBLISH_BUILDER_SOURCE);
  if (publishOp.kind !== "form.save") throw new Error("Expected a form save");
  const preparedCall = await publishOp.prepareCall!(
    { initiator: { owner, credentials }, executor: { owner, credentials }, locale: "en" } as PanelOperationHost,
    { target: { kind: "draft" }, input: { values: { appId: "app-run", icon: "box" }, submittedFields: [] } },
    { agentRun: { runId: randomUUID(), sessionId: randomUUID(), toolCallId: "tc-1" } },
  );
  expect((preparedCall.input.values as Record<string, unknown>).commit).toBe(committed);
  expect(workspace.head).toBe(committed);
  expect(request.mock.calls.some(([path]) => String(path).endsWith("/commit"))).toBe(false);
});

it("freezes HEAD, publishes, and rolls back when dispatched with App Builder preview execution credentials", async () => {
  published("app-builder-preview");
  const project = await ensureMaterializedWorkspace(owner, credentials, "app-builder-preview");
  const workspace = workspaces.get(project.workspaceId)!;
  const firstCommit = workspace.head;
  const secondCommit = nextCommit();
  workspace.working = [...workspace.working, { path: "notes/v2.md", encoding: "utf8", content: "v2" }];
  workspace.commits.set(secondCommit, workspace.working);
  workspace.head = secondCommit;

  const previewCredentials = { ...credentials, executionKind: "preview" as const };
  const publishOp = panelServerOperation(APPLICATION_PUBLISH_BUILDER_SOURCE);
  if (publishOp.kind !== "form.save") throw new Error("Expected a form save");
  const preparedCall = await publishOp.prepareCall!(
    { initiator: { owner, credentials }, executor: { owner, credentials: previewCredentials }, locale: "en" } as PanelOperationHost,
    { target: { kind: "draft" }, input: { values: { appId: "app-builder-preview", icon: "box" }, submittedFields: [] } },
    { agentRun: { runId: randomUUID(), sessionId: randomUUID(), toolCallId: "tc-preview-1" } },
  );
  expect((preparedCall.input.values as Record<string, unknown>).commit).toBe(secondCommit);

  const previewAgentCredentials = { ...previewCredentials, headers: { [AGENT_EXECUTION_HEADER]: randomUUID() } };
  await expect(publishApplicationBuilderSource(owner, previewAgentCredentials, "app-builder-preview", { commit: secondCommit }))
    .rejects.toMatchObject({ status: 422, code: PREVIEW_WRITE_FORBIDDEN });

  const firstRelease = await publishApplicationBuilderSource(owner, previewCredentials, "app-builder-preview", { commit: firstCommit });
  const secondRelease = await publishApplicationBuilderSource(owner, previewCredentials, "app-builder-preview", { commit: secondCommit });
  expect(firstRelease).toMatchObject({ appId: "app-builder-preview", commit: firstCommit });
  expect(secondRelease).toMatchObject({ appId: "app-builder-preview", commit: secondCommit });

  await expect(rollbackApplicationBuilderRelease(owner, previewAgentCredentials, "app-builder-preview", firstRelease.releaseId))
    .rejects.toMatchObject({ status: 422, code: PREVIEW_WRITE_FORBIDDEN });

  const rolledBack = await rollbackApplicationBuilderRelease(owner, previewCredentials, "app-builder-preview", firstRelease.releaseId);
  expect(rolledBack).toMatchObject({ appId: "app-builder-preview", commit: firstCommit });
  expect(projects.get("app-builder-preview")!.lastSyncedCommit).toBe(firstCommit);
});

it("publishes a source tree from the CLI as a new commit of the builder project it creates from the live application", async () => {
  const manifest = published("app-cli");
  const files: WorkspaceFile[] = [
    ...serializeApplicationSource({
      kind: "panel", appId: "app-cli", application: manifest,
      panels: [{ id: panelId, revision: 1, input: originalPanel }],
      projections: [{ id: projectionId, revision: 1, input: projection }],
    }),
    { path: "README.md", encoding: "utf8", content: "Local notes" },
  ];

  const release = await publishApplicationSourceFiles(owner, credentials, "app-cli", files);
  const project = projects.get("app-cli")!;
  const workspace = workspaces.get(project.workspaceId)!;
  expect(release).toMatchObject({ appId: "app-cli", commit: workspace.head });
  expect(workspace.commits.get(release.commit)).toEqual(files);
  expect(project.lastSyncedCommit).toBe(release.commit);
  expect(backendPut).toHaveBeenCalledWith(
    "application-catalogue-publish-source", expect.stringContaining("/app-cli/source-publication"), expect.anything(), expect.anything(),
  );
});

it("keeps the panel use permission on App Builder publish without naming the denied panel", async () => {
  const hiddenPanel = "unreadable-publish-panel";
  const params = { objectKind: "PANEL", objectKindLabel: "Panel", verb: "USE", verbLabel: "Use" };
  setResource("panel", hiddenPanel, originalPanel);
  const draft = await createDraftProject(owner, credentials, { name: "Inventory" });
  const manifest = application(draft.appId);
  delete manifest.framePanelId;
  manifest.panelUses = [{ ...manifest.panelUses.filter(isApplicationPanelUse)[0]!, panelId: hiddenPanel }];
  manifest.delivery = { panels: [], projections: [], agents: [], skills: [], packages: [] };
  const workspace = workspaces.get(draft.workspaceId)!;
  workspace.commits.set(workspace.head, serializeApplicationSource({
    kind: "panel", appId: draft.appId, application: manifest, panels: [], projections: [],
  }));
  const validate = (await vi.importActual<typeof import("../../product-panels/current")>("../../product-panels/current"))
    .validateApplicationPanelReferences;
  vi.mocked(validateApplicationPanelReferences).mockImplementationOnce(validate);
  const defaultPost = vi.mocked(backendPost).getMockImplementation()!;
  vi.mocked(backendPost).mockImplementation(async (op, url, body, options) => {
    if (op !== "object-authorization-decide-batch") return defaultPost(op, url, body, options);
    const { requests } = body as { requests: ObjectDecisionRequest[] };
    return answer({ decisions: requests.map(item =>
      !("save" in item) && item.verb === "USE" && item.target.kind === "PANEL" && item.target.id === hiddenPanel
        ? { allowed: false, code: "OBJECT_FORBIDDEN", reason: `Panel ${hiddenPanel} is forbidden`, params }
        : { allowed: true }) });
  });

  const publish = panelServerOperation(APPLICATION_PUBLISH_BUILDER_SOURCE);
  if (publish.kind !== "form.save") throw new Error("Expected a publish form");
  const actor = { owner, credentials: { ...credentials, locale: "zh-CN" } };
  const receipt = await publish.execute({ initiator: actor, executor: actor, request: vi.fn(), requestWorkbench: vi.fn() },
    { kind: "draft" }, { values: { appId: draft.appId, name: "Inventory", commit: workspace.head } }, "publish-intent");
  expect(receipt).toMatchObject({
    kind: "refusal", code: "OBJECT_FORBIDDEN", message: expect.stringContaining("无权"),
    error: { code: "OBJECT_FORBIDDEN", params },
  });
  expect(JSON.stringify(receipt)).not.toContain(hiddenPanel);
  expect(apps.has(draft.appId)).toBe(false);
});

it("passes the selected entries to the application owner and returns its first opening receipt", async () => {
  const draft = await createDraftProject(owner, credentials, { name: "Inventory" });
  const draftPanelId = "inventory-open-panel";
  const draftProjId = "inventory-open-proj";
  const base = application(draft.appId);
  const manifest = {
    ...base,
    panelUses: [{ ...base.panelUses.filter(isApplicationPanelUse)[0]!, panelId: draftPanelId }],
    delivery: { ...base.delivery!, panels: [draftPanelId], projections: [draftProjId] },
    initialOpenEntryIds: ["main"],
  };
  const draftPanel = {
    ...originalPanel,
    manifest: { ...originalPanel.manifest, members: { summary: { target: { projectionId: draftProjId } } } },
  };
  const workspace = workspaces.get(draft.workspaceId)!;
  const files = serializeApplicationSource({
    kind: "panel", appId: draft.appId, application: manifest,
    panels: [{ id: draftPanelId, revision: 0, input: draftPanel }],
    projections: [{ id: draftProjId, revision: 0, input: projection }],
  });
  workspace.commits.set(workspace.head, files);
  const receipt = await publishApplicationBuilderSource(owner, credentials, draft.appId, { commit: workspace.head });

  expect(backendPut).toHaveBeenCalledWith(
    "application-catalogue-publish-source", expect.stringContaining("/source-publication?create=true"),
    expect.objectContaining({
      registration: expect.objectContaining({
        initialOpenEntryIds: ["main"],
        draftOwnerUserId: owner.userId,
        draftCoauthorIds: [],
      }),
    }),
    expect.anything(),
  );
  expect(receipt.openingAccess).toEqual({ granted: ["Current panel"], notGranted: ["Borrowed metric"] });
});

it("refuses claiming an existing standalone panel from application source and lets a draft coauthor first-publish preserving original creator", async () => {
  const draft = await createDraftProject(owner, credentials, { name: "Shared Draft" });
  const project = projects.get(draft.appId)!;
  project.coauthorIds = ["bob"];
  const coauthor = { domainId: owner.domainId, userId: "bob" };
  const coauthorCreds = { token: "bob-token", locale: "en" };

  // Coauthor sees the draft in listDraftsForAuthor and can authorize it.
  const list = await readProjectList(coauthor, coauthorCreds, []);
  expect(list.map(row => row.primaryKey)).toContain(draft.appId);

  // Attempting to claim existing standalone `shared-panel` is refused with RESOURCE_NOT_OWNED_BY_APP.
  const workspace = workspaces.get(draft.workspaceId)!;
  workspace.commits.set(workspace.head, serializeApplicationSource({
    kind: "panel", appId: draft.appId, application: { ...application(draft.appId), initialOpenEntryIds: ["main"] },
    panels: [{ id: panelId, revision: 1, input: originalPanel }],
    projections: [{ id: projectionId, revision: 1, input: projection }],
  }));
  await expect(publishApplicationBuilderSource(coauthor, coauthorCreds, draft.appId, { commit: workspace.head }))
    .rejects.toMatchObject({ status: 409, code: "RESOURCE_NOT_OWNED_BY_APP" });

  // Publishing fresh panels as coauthor passes original creator & coauthors to Java.
  const freshPanelId = "coauthor-fresh-panel";
  const freshProjId = "coauthor-fresh-proj";
  const base = application(draft.appId);
  const freshManifest = {
    ...base,
    panelUses: [{ ...base.panelUses.filter(isApplicationPanelUse)[0]!, panelId: freshPanelId }],
    delivery: { ...base.delivery!, panels: [freshPanelId], projections: [freshProjId] },
    initialOpenEntryIds: ["main"],
  };
  const freshPanel = {
    ...originalPanel,
    manifest: { ...originalPanel.manifest, members: { summary: { target: { projectionId: freshProjId } } } },
  };
  workspace.commits.set(workspace.head, serializeApplicationSource({
    kind: "panel", appId: draft.appId, application: freshManifest,
    panels: [{ id: freshPanelId, revision: 0, input: freshPanel }],
    projections: [{ id: freshProjId, revision: 0, input: projection }],
  }));
  await publishApplicationBuilderSource(coauthor, coauthorCreds, draft.appId, { commit: workspace.head });
  expect(backendPut).toHaveBeenLastCalledWith(
    "application-catalogue-publish-source",
    expect.stringContaining("/source-publication?create=true"),
    expect.objectContaining({
      registration: expect.objectContaining({
        draftOwnerUserId: owner.userId,
        draftCoauthorIds: ["bob"],
      }),
    }),
    expect.anything(),
  );
  expect(current.panel.get(freshPanelId)?.ownerAppId).toBe(draft.appId);
  expect(current.projection.get(freshProjId)?.ownerAppId).toBe(draft.appId);
});

it("publishes a derived source with identical application payload, panel, projection and fingerprint", async () => {
  const original = published("app-roundtrip");
  const context = await ensureMaterializedWorkspace(owner, credentials, "app-roundtrip");
  const baseline = context.lastSyncedFingerprint;
  const parsed = parseApplicationSource(workspaces.get(context.workspaceId)!.working);
  const { initialOpenEntryIds: _opening, ...storedApplication } = original;
  expect(parsed).toEqual({
    kind: "panel-app", application: storedApplication,
    panels: [{ id: panelId, input: originalPanel }], projections: [{ id: projectionId, input: projection }],
    assets: [],
  });
  const republished = await publishApplicationBuilderSource(owner, credentials, "app-roundtrip", { commit: context.lastSyncedCommit! });
  expect(republished).not.toHaveProperty("openingAccess");
  expect(backendPut).toHaveBeenCalledWith("application-catalogue-publish-source", expect.stringContaining("/source-publication?create=false"),
    expect.objectContaining({ registration: storedApplication }), expect.anything());
  expect(apps.get("app-roundtrip")).toEqual(storedApplication);
  expect(context.lastSyncedFingerprint).toEqual(baseline);
  expect(saveCurrentPanel).not.toHaveBeenCalled();
  expect(saveCurrentProjection).not.toHaveBeenCalled();
});

it("preserves both sides through repeated synchronization and writes explicit overlapping conflicts", async () => {
  const app = published("app-sync");
  const project = await ensureMaterializedWorkspace(owner, credentials, "app-sync");
  editWorkingPanel(project, "<section>Unpublished</section>\n");
  // Commit the unpublished edit so sync merges committed HEAD against live changes.
  const ws = workspaces.get(project.workspaceId)!;
  ws.head = nextCommit();
  ws.commits.set(ws.head, ws.working);
  app.declaration.names.en = "Renamed outside Builder";
  const merged = await syncApplicationBuilderSource(owner, credentials, "app-sync", []);
  expect(merged).toMatchObject({ hasConflicts: false, conflictFiles: [], mergedPaths: ["application.json"] });
  expect(readWorkingPanel(project)).toContain("Unpublished");
  expect(parseApplicationSource(workspaces.get(project.workspaceId)!.working)).toMatchObject({
    application: { declaration: { names: { en: "Renamed outside Builder" } } },
  });
  await syncApplicationBuilderSource(owner, credentials, "app-sync", []);
  expect(readWorkingPanel(project)).toContain("Unpublished");

  setResource("panel", panelId, { ...originalPanel, content: { ...originalPanel.content, html: "<section>Live</section>\n" } });
  const conflict = await syncApplicationBuilderSource(owner, credentials, "app-sync", []);
  expect(conflict).toMatchObject({ hasConflicts: true, conflictFiles: [panelPath] });
  expect(readWorkingPanel(project)).toMatch(/<<<<<<<[^\n]*\n<section>Unpublished<\/section>\n=======\n<section>Live<\/section>\n>>>>>>>/);
  await expect(publishApplicationBuilderSource(owner, credentials, "app-sync", { commit: conflict.commit }))
    .rejects.toMatchObject({ code: "SOURCE_MERGE_CONFLICTS" });
});

it("refuses whole-tree rewrites with localized busy reasons and lists uncommitted files before restore or sync", async () => {
  const zhCredentials = { ...credentials, locale: "zh-CN" };
  published("app-rewrite");
  const project = await ensureMaterializedWorkspace(owner, zhCredentials, "app-rewrite");
  const ws = workspaces.get(project.workspaceId)!;
  const firstCommit = ws.head;
  editWorkingPanel(project, "<section>Committed v2</section>\n");
  ws.head = nextCommit();
  ws.commits.set(ws.head, ws.working);

  const draft = await createDraftProject(owner, zhCredentials, { name: "Busy draft" });
  const draftWs = workspaces.get(draft.workspaceId)!;

  // When conversations are active, every whole-tree rewrite refuses with 409 WORKSPACE_BUSY and localized reason.
  ws.activeRunCount = 2;
  draftWs.activeRunCount = 1;

  await expect(restoreApplicationSourceCommit(owner, zhCredentials, "app-rewrite", firstCommit, []))
    .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY", message: "有对话正在修改这个应用，等它结束后再恢复。" });
  await expect(syncApplicationBuilderSource(owner, zhCredentials, "app-rewrite", []))
    .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY", message: "有对话正在修改这个应用，等它结束后再同步。" });
  await expect(publishApplicationSourceFiles(owner, zhCredentials, "app-rewrite", ws.working))
    .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY", message: "有对话正在修改这个应用，等它结束后再导入。" });
  await expect(deleteApplicationBuilderDraft(owner, zhCredentials, draft.appId))
    .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY", message: "有对话正在修改这个应用，等它结束后再删除草稿。" });

  // When idle with uncommitted working-tree changes, restore and sync inspect-impact list files that will be discarded.
  ws.activeRunCount = 0;
  ws.working = [
    ...ws.working.map(f => f.path === panelPath ? { ...f, content: "<section>Uncommitted edit</section>\n" } : f),
    { path: "notes/wip.md", encoding: "utf8", content: "draft" },
  ];

  const restoreOp = panelServerOperation(APPLICATION_RESTORE_SOURCE_COMMIT);
  const syncOp = panelServerOperation(APPLICATION_SYNC_BUILDER_SOURCE);
  if (restoreOp.effect !== "write" || syncOp.effect !== "write") throw new Error("Expected write operations");
  const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-rewrite" };

  const restoreImpactZh = await restoreOp.inspectImpact!.inspect(
    { initiator: { owner, credentials: zhCredentials }, executor: { owner, credentials: zhCredentials }, locale: "zh-CN" } as PanelOperationHost,
    [{ target, input: { commit: firstCommit } }],
  );
  expect(restoreImpactZh?.summary).toContain(panelPath);
  expect(restoreImpactZh?.summary).toContain("notes/wip.md");
  expect(restoreImpactZh?.summary).toContain("将被丢弃");

  const syncImpactEn = await syncOp.inspectImpact!.inspect(
    { initiator: { owner, credentials }, executor: { owner, credentials }, locale: "en" } as PanelOperationHost,
    [{ target, input: {} }],
  );
  expect(syncImpactEn?.summary).toContain(panelPath);
  expect(syncImpactEn?.summary).toContain("notes/wip.md");
  expect(syncImpactEn?.summary).toContain("will be discarded");

  // The confirmation keeps the files it showed; execution lists them again and compares the two sets.
  const confirmed = { discard: ["notes/wip.md", panelPath] };
  expect(restoreImpactZh?.basis).toEqual(confirmed);
  expect(syncImpactEn?.basis).toEqual(confirmed);
  type Execute = (host: PanelOperationHost, target: unknown, input: Record<string, unknown>, intentId: string, basis?: unknown) => Promise<unknown>;
  const execute = (op: object) => (op as { execute: Execute }).execute.bind(op);
  const zhHost = { initiator: { owner, credentials: zhCredentials }, executor: { owner, credentials: zhCredentials }, locale: "zh-CN" } as PanelOperationHost;

  // A file left uncommitted after the person confirmed refuses both rewrites and leaves the workspace as it was.
  ws.working = [...ws.working, { path: "notes/late.md", encoding: "utf8", content: "after confirmation" }];
  const headBefore = ws.head;
  const changed = { kind: "refusal", code: "UNCOMMITTED_CHANGED", message: "确认之后工作目录又有了新的改动，这次没有执行，请重新确认。" };
  expect(await execute(restoreOp)(zhHost, target, { commit: firstCommit }, randomUUID(), confirmed)).toEqual(changed);
  expect(await execute(syncOp)(zhHost, target, {}, randomUUID(), confirmed)).toEqual(changed);
  // A file that is no longer uncommitted changes the set too, and so does a confirmation without the files it showed.
  ws.working = ws.working.filter(f => f.path !== "notes/late.md" && f.path !== "notes/wip.md");
  expect(await execute(restoreOp)(zhHost, target, { commit: firstCommit }, randomUUID(), confirmed)).toEqual(changed);
  expect(await execute(restoreOp)(zhHost, target, { commit: firstCommit }, randomUUID(), undefined)).toEqual(changed);
  expect(ws.head).toBe(headBefore);

  // With the same files as confirmed, restore goes ahead and discards those uncommitted edits.
  ws.working = [...ws.working, { path: "notes/wip.md", encoding: "utf8", content: "draft" }];
  const refreshed = { objects: [{ objectType: APPLICATION, primaryKey: "app-rewrite" }], objectTypes: [APPLICATION] };
  expect(await execute(restoreOp)(zhHost, target, { commit: firstCommit }, randomUUID(), confirmed))
    .toEqual({ kind: "success", data: {}, affected: refreshed });
  expect(ws.head).not.toBe(headBefore);
  expect(ws.working.some(f => f.path === "notes/wip.md")).toBe(false);

  // So does sync, confirmed on the now clean working tree.
  const syncImpact = await syncOp.inspectImpact!.inspect(zhHost, [{ target, input: {} }]);
  expect(syncImpact?.basis).toEqual({ discard: [] });
  expect(await execute(syncOp)(zhHost, target, {}, randomUUID(), syncImpact?.basis)).toMatchObject({
    kind: "success", data: { commit: ws.head, hasConflicts: false, conflictFiles: [], mergedPaths: expect.any(Array) }, affected: refreshed,
  });
});

it("keeps drafts private and shares published source only with maintainers, excluding connected apps", async () => {
  const draft = await createDraftProject(owner, credentials, { name: "Private draft" });
  expect(backendPut).not.toHaveBeenCalled();
  expect(apps.has(draft.appId)).toBe(false);
  expect((await readProjectList(owner, credentials)).map(item => item.primaryKey)).toContain(draft.appId);
  expect((await readProjectList(other, partner)).map(item => item.primaryKey)).not.toContain(draft.appId);
  await expect(getBuilderProject(other, partner, draft.appId)).rejects.toHaveProperty("status", 404);
  await expect(authorizeBuilderProject(other, partner, draft.appId).then(context => readBuilderSourceFiles(context))).rejects.toHaveProperty("status", 404);
  await expect(updateDraftProjectMeta(other, partner, draft.appId, { name: "Changed" })).rejects.toHaveProperty("status", 404);

  const connected = published("app-connected");
  connected.entry.path = "/__external/app-connected";
  published("app-maintained");
  const source = await ensureMaterializedWorkspace(owner, credentials, "app-maintained");
  await expect(ensureMaterializedWorkspace(other, partner, "app-maintained")).resolves.toMatchObject({ workspaceId: source.workspaceId });
  await expect(authorizeBuilderProject(other, outsider, "app-maintained")).rejects.toMatchObject({
    status: 403, code: "PRODUCT_FORBIDDEN", params: applicationEditParams,
  });
  await expect(ensureMaterializedWorkspace(other, outsider, "app-maintained")).rejects.toMatchObject({
    status: 403, code: "FORBIDDEN", params: applicationEditParams,
  });
  await expect(syncApplicationBuilderSource(other, partner, "app-maintained", [])).resolves.toMatchObject({ hasConflicts: false });
  expect((await readProjectList(other, partner, ["app-maintained"])).map(item => item.primaryKey)).toEqual(["app-maintained"]);
});

it("routes registered metadata edits through the project's existing draft and Java permissions", async () => {
  const update = panelServerOperation(APPLICATION_UPDATE_BUILDER_META);
  if (update.kind !== "form.save") throw new Error("Expected a form save");
  const draft = await createDraftProject(owner, credentials, { name: "Private draft" });
  vi.spyOn(appBuilderProjectStore, "updateDraftMeta").mockImplementation(async (_domain, appId, actorUserId, draftMeta, coauthorIds) => {
    const project = projects.get(appId);
    if (!project?.draftMeta) return null;
    if (project.createdBy !== actorUserId && !project.coauthorIds.includes(actorUserId)) return null;
    project.draftMeta = draftMeta;
    if (coauthorIds !== undefined) project.coauthorIds = coauthorIds;
    return project;
  });
  const live = published("app-meta");
  live.declaration.names = { en: "Inventory", "zh-CN": "库存" };
  live.declaration.descriptions = { en: "Current inventory", "zh-CN": "当前库存" };
  const edit = (primaryKey: string, actor: { owner: typeof owner; credentials: typeof credentials }, values: object) =>
    update.execute(
      { initiator: actor, executor: actor, locale: actor.credentials.locale } as PanelOperationHost,
      { kind: "object", objectType: APPLICATION, primaryKey }, { values }, randomUUID(),
    );

  expect(await edit(draft.appId, { owner: other, credentials: partner }, { name: "Private edit" }))
    .toMatchObject({ kind: "refusal", code: "NOT_FOUND" });
  expect(await edit(draft.appId, { owner, credentials }, { name: "Private edit" })).toMatchObject({ kind: "success" });
  expect(projects.get(draft.appId)?.draftMeta?.names.en).toBe("Private edit");
  expect(await edit("app-meta", { owner: other, credentials: outsider }, { name: "Inventory" }))
    .toMatchObject({ kind: "refusal", code: "FORBIDDEN" });
  expect(backendPut).not.toHaveBeenCalled();

  vi.mocked(backendPut).mockResolvedValueOnce(answer({ success: true }));
  expect(await edit("app-meta", { owner: other, credentials: partner }, { name: "Inventory" })).toEqual({
    kind: "success", data: {}, affected: { objectTypes: [APPLICATION], objects: [{ objectType: APPLICATION, primaryKey: "app-meta" }] },
  });
  expect(backendPut).toHaveBeenCalledWith(
    "application-catalogue-identity", expect.stringContaining("/platform/applications/app-meta/identity"),
    { names: live.declaration.names, descriptions: live.declaration.descriptions, icon: live.declaration.icon },
    expect.objectContaining({ headers: expect.objectContaining({ tk: partner.token }) }),
  );
});

it.each(["draft", "published"] as const)("applies only the submitted metadata fields to a %s project", async kind => {
  const operation = panelServerOperation(APPLICATION_UPDATE_BUILDER_META);
  if (operation.kind !== "form.save") throw new Error("Expected a form save");
  const initial = {
    names: { en: "Current inventory", "zh-CN": "当前库存" },
    descriptions: { en: "Current description", "zh-CN": "当前说明" },
    icon: "package",
  };
  const draft = kind === "draft" ? await createDraftProject(owner, credentials, { name: "Current inventory" }) : undefined;
  const appId = draft?.appId ?? "app-meta-submitted";
  if (draft) {
    projects.get(appId)!.draftMeta = initial;
    vi.spyOn(appBuilderProjectStore, "updateDraftMeta").mockImplementation(async (_domain, id, actorUserId, metadata, coauthorIds) => {
      const project = projects.get(id);
      if (!project?.draftMeta) return null;
      if (project.createdBy !== actorUserId && !project.coauthorIds.includes(actorUserId)) return null;
      project.draftMeta = metadata;
      if (coauthorIds !== undefined) project.coauthorIds = coauthorIds;
      return project;
    });
  } else {
    const live = published(appId);
    Object.assign(live.declaration, initial);
    vi.mocked(backendPut).mockImplementation(async (_operation, _url, metadata) => {
      Object.assign(live.declaration, metadata);
      return answer({ success: true });
    });
  }
  const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: appId };
  const actor = kind === "draft" ? { owner, credentials } : { owner: other, credentials: partner };
  const host = { initiator: actor, executor: actor, locale: credentials.locale } as PanelOperationHost;
  const edit = (values: object, submittedFields?: string[]) =>
    operation.execute(host, target, { values, submittedFields }, randomUUID());
  const metadata = () => draft ? projects.get(appId)!.draftMeta : apps.get(appId)!.declaration;
  const untouched = { name: "Old inventory", description: "Old description", icon: "wallet" };
  const workspaceRenames = () => request.mock.calls.filter(([, method]) => method === "PATCH");

  expect(await edit(untouched, ["/icon"])).toMatchObject({ kind: "success" });
  expect(metadata()).toMatchObject({ names: initial.names, descriptions: initial.descriptions, icon: "wallet" });
  expect(workspaceRenames()).toEqual([]);

  request.mockClear();
  vi.mocked(backendPut).mockClear();
  if (draft) vi.mocked(appBuilderProjectStore.updateDraftMeta).mockClear();
  expect(await edit(untouched, [])).toMatchObject({ kind: "success" });
  expect(await edit({ ...untouched, name: " " }, ["/name"])).toMatchObject({
    kind: "refusal", code: "INVALID_REQUEST", errors: [{ field: "/name", code: "required" }],
  });
  expect(backendPut).not.toHaveBeenCalled();
  if (draft) expect(appBuilderProjectStore.updateDraftMeta).not.toHaveBeenCalled();
  expect(workspaceRenames()).toEqual([]);

  expect(await edit({ name: "", description: "", icon: "users" }, ["/description"])).toMatchObject({ kind: "success" });
  expect(metadata()).toMatchObject({ names: initial.names, descriptions: {}, icon: "wallet" });
  expect(metadata()!.descriptions).toEqual({});
  expect(workspaceRenames()).toEqual([]);

  expect(await edit({ name: "New inventory", description: "New description" })).toMatchObject({ kind: "success" });
  expect(metadata()).toMatchObject({
    names: { en: "New inventory", "zh-CN": "New inventory" },
    descriptions: { en: "New description", "zh-CN": "New description" },
    icon: "wallet",
  });
  if (draft) expect(workspaceRenames()).toEqual([[`/v1/workspaces/${draft.workspaceId}`, "PATCH", { name: "New inventory" }]]);
});

it("creates and deletes a draft through registered operations and removes a published workspace before its catalogue entry", async () => {
  const create = panelServerOperation(APPLICATION_CREATE_DRAFT);
  const remove = panelServerOperation(APPLICATION_DELETE_DRAFT);
  if (create.kind !== "form.save" || remove.kind !== "action" || remove.effect !== "write" || remove.batch || remove.targetInput === undefined) {
    throw new Error("Expected a form save and a single delete action");
  }
  const host = { initiator: { owner, credentials }, executor: { owner, credentials }, locale: "en" } as PanelOperationHost;
  const created = await create.execute(host, { kind: "draft" }, { values: { name: "Private draft" } }, randomUUID());
  const appId = [...projects.keys()][0]!;
  const app = { objectType: APPLICATION, primaryKey: appId };
  const draft = projects.get(appId)!;
  expect(created).toEqual({
    kind: "success", data: { id: appId }, created: app, affected: { objects: [app], objectTypes: [APPLICATION] },
  });
  const target = { kind: "object" as const, ...app };
  expect(await remove.execute(host, target, {}, randomUUID())).toEqual({
    kind: "success", data: {}, affected: { objects: [], objectTypes: [APPLICATION], removed: [app] },
  });
  expect(timeline).toEqual(["workspace", "sessions", "project"]);
  expect(projects.has(draft.appId)).toBe(false);
  expect(workspaces.has(draft.workspaceId)).toBe(false);
  timeline.length = 0;

  published("app-delete");
  const project = await ensureMaterializedWorkspace(owner, credentials, "app-delete");
  await expect(deleteApplicationBuilderDraft(owner, credentials, "app-delete"))
    .rejects.toMatchObject({ status: 409, code: "APPLICATION_PUBLISHED" });
  expect(timeline).toEqual([]);
  expect(await deletePublished("app-delete")).toMatchObject({ kind: "success" });
  expect(timeline).toEqual(["workspace", "sessions", "project", "application"]);
  expect(assistantService.deleteWorkspaceSessions).toHaveBeenLastCalledWith(owner.domainId, project.workspaceId);
  expect(projects.has("app-delete")).toBe(false);
  expect(workspaces.has(project.workspaceId)).toBe(false);
  expect(apps.has("app-delete")).toBe(false);
});

it("preserves the published application and workspace when runtime refuses deletion", async () => {
  const appId = "app-busy-delete";
  published(appId);
  const project = await ensureMaterializedWorkspace(owner, credentials, appId);
  const workspace = workspaces.get(project.workspaceId)!;
  // A run starts after any idle snapshot, or just before DELETE if there is no preflight.
  request.mockImplementationOnce(async function (this: RuntimeClient, resource, method, input) {
    if (method === "DELETE") {
      workspace.activeRunCount = 1;
      return request.call(this, resource, method, input);
    }
    const snapshot = await request.call(this, resource, method, input);
    workspace.activeRunCount = 1;
    return snapshot;
  });

  expect(await deletePublished(appId, { owner, credentials: { ...credentials, locale: "zh-CN" } }))
    .toMatchObject({ kind: "refusal", code: "WORKSPACE_BUSY", message: "有对话正在修改这个应用，等它结束后再删除应用。" });
  expect(apps.has(appId)).toBe(true);
  expect(workspaces.has(project.workspaceId)).toBe(true);
  expect(projects.has(appId)).toBe(true);
  expect(assistantService.deleteWorkspaceSessions).not.toHaveBeenCalled();
});

it("retries a failed catalogue deletion after the workspace and builder records are gone", async () => {
  const appId = "app-retry-delete";
  published(appId);
  const project = await ensureMaterializedWorkspace(owner, credentials, appId);
  const bytes = Buffer.from("image");
  appAssets.set(appId, [{ path: "assets/logo.png", bytes, size: bytes.length, digest: "a".repeat(64), mime: "image/png" }]);
  vi.mocked(backendDelete).mockRejectedValueOnce(new HttpError(503, "Catalogue unavailable"));

  await expect(deletePublished(appId)).rejects.toMatchObject({ status: 503 });
  expect(workspaces.has(project.workspaceId)).toBe(false);
  expect(projects.has(appId)).toBe(false);
  expect(appAssets.has(appId)).toBe(false);
  // The application stays listed, so the same delete entry can retry.
  expect(apps.has(appId)).toBe(true);

  timeline.length = 0;
  expect(await deletePublished(appId)).toMatchObject({ kind: "success" });
  expect(timeline).toEqual(["application"]);
  expect(apps.has(appId)).toBe(false);
});

it("keeps the catalogue entry when runtime returns NOT_FOUND but the workspace still exists", async () => {
  const appId = "app-delete-missing-session";
  published(appId);
  const project = await ensureMaterializedWorkspace(owner, credentials, appId);
  request.mockRejectedValueOnce(new HttpError(404, "Resource not found", "NOT_FOUND"));

  expect(await deletePublished(appId)).toMatchObject({ kind: "refusal", code: "NOT_FOUND" });
  expect(apps.has(appId)).toBe(true);
  expect(workspaces.has(project.workspaceId)).toBe(true);
});

it("publishes, rejects missing/invalid assets, rolls back old assets, and previews binary assets losslessly", async () => {
  acceptCurrentProductSaves();
  const pngV1 = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x01, 0xff, 0xfe]);
  const pngV2 = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x02, 0xaa, 0xbb]);
  published("app-assets");
  const project = await ensureMaterializedWorkspace(owner, credentials, "app-assets");
  const ws = workspaces.get(project.workspaceId)!;

  // Commit 1: panel references assets/hero.png and includes pngV1.
  const filesV1: WorkspaceFile[] = [
    ...ws.working.map(file => file.path === panelPath
      ? { ...file, encoding: "utf8" as const, content: `<div id="app"><img src="app-asset:assets/hero.png" /></div>\n` }
      : file),
    { path: "assets/hero.png", encoding: "base64", content: pngV1.toString("base64") },
  ];
  const commitV1 = nextCommit();
  ws.commits.set(commitV1, filesV1);
  ws.working = filesV1;
  ws.head = commitV1;

  // Working preview must preserve binary PNG bytes without UTF-8 corruption and emit applicationAssets.
  const preview = await readApplicationPreviewDescriptor(owner, credentials, "app-assets", { ref: "working" });
  expect(preview.kind).toBe("panel");
  if (preview.kind === "panel") {
    expect(preview.candidate.applicationAssets?.["assets/hero.png"]).toMatchObject({
      mime: "image/png",
      size: pngV1.byteLength,
    });
    expect(preview.frameCandidate?.app).toEqual({ id: "app-assets", ref: "working", entryId: "main", panel: "frame" });
    expect(preview.menu?.panelUses.map(entry => entry.id)).toEqual(["main"]);
    expect(preview.use).toMatchObject({ id: "main", panelId });
  }

  const releaseV1 = await publishApplicationBuilderSource(owner, credentials, "app-assets", { commit: commitV1 });
  expect(appAssets.get("app-assets")?.map(a => a.path)).toEqual(["assets/hero.png"]);
  expect(appAssets.get("app-assets")![0]!.bytes.equals(pngV1)).toBe(true);

  // Bad commit: panel references missing asset -> publish fails and leaves v1 assets intact.
  const filesMissing: WorkspaceFile[] = filesV1.map(file => file.path === panelPath
    ? { ...file, encoding: "utf8" as const, content: `<div id="app"><img src="app-asset:assets/missing.png" /></div>\n` }
    : file);
  const commitMissing = nextCommit();
  ws.commits.set(commitMissing, filesMissing);
  await expect(publishApplicationBuilderSource(owner, credentials, "app-assets", { commit: commitMissing }))
    .rejects.toMatchObject({ status: 400, code: "APPLICATION_ASSET_MISSING" });
  expect(appAssets.get("app-assets")![0]!.bytes.equals(pngV1)).toBe(true);

  // Bad commit: SVG file under assets/ -> publish fails.
  const filesSvg: WorkspaceFile[] = [
    ...filesV1,
    { path: "assets/icon.svg", encoding: "utf8", content: "<svg></svg>" },
  ];
  const commitSvg = nextCommit();
  ws.commits.set(commitSvg, filesSvg);
  await expect(publishApplicationBuilderSource(owner, credentials, "app-assets", { commit: commitSvg }))
    .rejects.toMatchObject({ status: 400, code: "UNSUPPORTED_ASSET_TYPE" });

  // Commit 2: replace assets/hero.png with pngV2 and publish.
  const filesV2: WorkspaceFile[] = filesV1.map(file => file.path === "assets/hero.png"
    ? { ...file, content: pngV2.toString("base64") }
    : file);
  const commitV2 = nextCommit();
  ws.commits.set(commitV2, filesV2);
  ws.working = filesV2;
  ws.head = commitV2;
  await publishApplicationBuilderSource(owner, credentials, "app-assets", { commit: commitV2 });
  expect(appAssets.get("app-assets")![0]!.bytes.equals(pngV2)).toBe(true);

  // Rollback to releaseV1 restores pngV1 through the exact same publish pipeline.
  const rollback = panelServerOperation(APPLICATION_ROLLBACK_BUILDER_RELEASE);
  if (rollback.kind !== "action" || rollback.effect !== "write" || rollback.batch || rollback.targetInput === undefined) {
    throw new Error("Expected a targeted write action");
  }
  const host = { initiator: { owner, credentials }, executor: { owner, credentials }, locale: "en" } as PanelOperationHost;
  const app = { objectType: APPLICATION, primaryKey: "app-assets" };
  expect(await rollback.execute(host, { kind: "object", ...app }, { releaseId: releaseV1.releaseId }, randomUUID())).toMatchObject({
    kind: "success", data: { appId: "app-assets", commit: commitV1 },
    affected: { objects: [app], objectTypes: [APPLICATION] },
  });
  expect(appAssets.get("app-assets")![0]!.bytes.equals(pngV1)).toBe(true);
});

it("fails publish before writing any current definitions when an external panel reachable only via placement state misses an asset", async () => {
  published("app-placement-assets");
  const project = await ensureMaterializedWorkspace(owner, credentials, "app-placement-assets");
  const ws = workspaces.get(project.workspaceId)!;

  setResource("panel", "ext-placement-candidate", {
    ...originalPanel,
    manifest: { components: {}, state: {}, members: {} },
    content: { html: `<div id="app"><img src="app-asset:assets/candidate-only.png" /></div>` },
  });
  setResource("panel", "ext-placement-default", {
    ...originalPanel,
    manifest: { components: {}, state: {}, members: {} },
    content: { html: `<div id="app"><img src="app-asset:assets/default-only.png" /></div>` },
  });

  const panelDescriptorPath = `panels/${panelId}/panel.json`;
  const commitWithPlacement = (state: ProductPanelInput["manifest"]["state"]) => {
    const nextFiles = ws.working.map(file => {
      if (file.path === panelPath) {
        return { ...file, encoding: "utf8" as const, content: "<section>Changed before publish</section>\n" };
      }
      if (file.path === panelDescriptorPath) {
        const descriptor = JSON.parse(decodeFileText(file));
        descriptor.manifest.state = state;
        return { ...file, encoding: "utf8" as const, content: JSON.stringify(descriptor, null, 2) };
      }
      return file;
    });
    const commit = nextCommit();
    ws.commits.set(commit, nextFiles);
    return commit;
  };

  vi.mocked(saveCurrentPanel).mockClear();
  vi.mocked(saveCurrentProjection).mockClear();

  // Reachable only through placement state candidates.panelIds
  const candidateCommit = commitWithPlacement({
    slotView: {
      type: { kind: "placement", candidates: { panelIds: ["ext-placement-candidate"] } },
      personal: false,
      deepLink: false,
      external: false,
    },
  });
  await expect(publishApplicationBuilderSource(owner, credentials, "app-placement-assets", { commit: candidateCommit }))
    .rejects.toMatchObject({ status: 400, code: "APPLICATION_ASSET_MISSING" });
  expect(saveCurrentPanel).not.toHaveBeenCalled();
  expect(saveCurrentProjection).not.toHaveBeenCalled();

  // Reachable only through placement state default target (with { rule: "usable" } candidates)
  const defaultCommit = commitWithPlacement({
    slotView: {
      type: { kind: "placement", candidates: { rule: "usable" } },
      default: { id: "default-slot", target: { panelId: "ext-placement-default" } },
      personal: false,
      deepLink: false,
      external: false,
    },
  });
  await expect(publishApplicationBuilderSource(owner, credentials, "app-placement-assets", { commit: defaultCommit }))
    .rejects.toMatchObject({ status: 400, code: "APPLICATION_ASSET_MISSING" });
  expect(saveCurrentPanel).not.toHaveBeenCalled();
  expect(saveCurrentProjection).not.toHaveBeenCalled();
});

it("registers every builder write on the application type so the action directory can describe it", () => {
  for (const handlerRef of [
    APPLICATION_CREATE_DRAFT, APPLICATION_UPDATE_BUILDER_META, APPLICATION_DELETE_DRAFT, APPLICATION_RESTORE_SOURCE_COMMIT,
    APPLICATION_SYNC_BUILDER_SOURCE, APPLICATION_PUBLISH_BUILDER_SOURCE, APPLICATION_ROLLBACK_BUILDER_RELEASE,
    APPLICATION_UPLOAD_BUILDER_ASSET,
  ]) {
    const registration = registeredPanelOperation(handlerRef)!;
    expect(registration).toMatchObject({
      targetType: APPLICATION,
      handler: { handlerRef, binding: { kind: "PlatformOperation", id: handlerRef } },
    });
    if (handlerRef !== APPLICATION_CREATE_DRAFT && handlerRef !== APPLICATION_PUBLISH_BUILDER_SOURCE) {
      const target = { kind: "object", objectType: APPLICATION, primaryKey: "a".repeat(128) };
      expect(registration.handler.targetSchema.safeParse(target).success).toBe(true);
      expect(registration.handler.targetSchema.safeParse({ ...target, primaryKey: target.primaryKey + "a" }).success).toBe(false);
    }
  }
});

it("bundles workspace projections in app preview descriptors for both unpublished drafts and modified published apps", async () => {
  // 1. Unpublished draft with its own local projection (never published to formal DB).
  const draft = await createDraftProject(owner, credentials, { name: "Draft With Local Projection" });
  const draftWs = workspaces.get(draft.workspaceId)!;
  const localProjectionId = "draft-local-projection";
  const localPanelId = "draft-local-panel";
  const draftLocalProjection: ProductProjectionInput = {
    ...projection,
    name: "Draft Local Summary",
    description: "Unpublished workspace projection",
  };
  const draftLocalPanel: ProductPanelInput = {
    ...originalPanel,
    name: "Draft Panel",
    manifest: { components: {}, state: {}, members: { summary: { target: { projectionId: localProjectionId } } } },
  };
  const draftApp = application(draft.appId);
  draftApp.panelUses = [{
    ...draftApp.panelUses[0]!,
    panelId: localPanelId,
    path: `/applications/${draft.appId}/main`,
  }];
  draftApp.delivery = { panels: [localPanelId], projections: [localProjectionId], agents: [], skills: [], packages: [] };
  draftWs.working = serializeApplicationSource({
    kind: "panel",
    appId: draft.appId,
    application: draftApp,
    panels: [{ id: localPanelId, revision: 1, input: draftLocalPanel }],
    projections: [{ id: localProjectionId, revision: 1, input: draftLocalProjection }],
    assets: [],
  });

  vi.mocked(findCurrentProduct).mockClear();
  const draftPreview = await readApplicationPreviewDescriptor(owner, credentials, draft.appId, { ref: "working" });
  expect(draftPreview.kind).toBe("panel");
  if (draftPreview.kind === "panel") {
    expect(draftPreview.candidate.projections?.[localProjectionId]).toEqual({
      projection: draftLocalProjection,
    });
  }
  expect(vi.mocked(findCurrentProduct)).not.toHaveBeenCalledWith(owner.domainId, "projection", localProjectionId, undefined);

  // 2. Published app where the workspace modifies an owned projection: preview carries the modified workspace version.
  published("app-proj-edit");
  const materialized = await ensureMaterializedWorkspace(owner, credentials, "app-proj-edit");
  const ws = workspaces.get(materialized.workspaceId)!;
  const modifiedProjection: ProductProjectionInput = {
    ...projection,
    name: "Workspace Edited Summary",
    description: "Edited in workspace only",
  };
  ws.working = ws.working.map(file => file.path === `projections/${projectionId}.json`
    ? { ...file, encoding: "utf8" as const, content: JSON.stringify(modifiedProjection, null, 2) }
    : file);

  const editedPreview = await readApplicationPreviewDescriptor(owner, credentials, "app-proj-edit", { ref: "working" });
  expect(editedPreview.kind).toBe("panel");
  if (editedPreview.kind === "panel") {
    expect(editedPreview.candidate.projections?.[projectionId]).toEqual({
      projection: modifiedProjection,
    });
  }
});

it("uses the platform default frame and Java-computed menu for candidates without an explicit frame", async () => {
  const draft = await createDraftProject(owner, credentials, { name: "Default Frame Draft" });
  const ws = workspaces.get(draft.workspaceId)!;
  ws.working = serializeApplicationSource({
    kind: "panel",
    appId: draft.appId,
    application: (() => {
      const app = application(draft.appId);
      delete app.framePanelId;
      return app;
    })(),
    panels: [{ id: panelId, revision: 1, input: originalPanel }],
    projections: [{ id: projectionId, revision: 1, input: projection }],
    assets: [],
  });

  const preview = await readApplicationPreviewDescriptor(owner, credentials, draft.appId, { ref: "working" });
  expect(preview.kind).toBe("panel");
  if (preview.kind === "panel") {
    expect(preview.framePanelId).toBe("builtin-product-platform-frame");
    expect(preview.frameCandidate?.panel).toMatchObject({ content: { html: expect.stringContaining("app") } });
    expect(preview.menu?.panelUses.map(use => use.id)).toEqual(["main"]);
    expect(preview.use?.id).toBe("main");
  }
});

it("resolves custom frame members against the frame root in application candidate previews", async () => {
  const draft = await createDraftProject(owner, credentials, { name: "Framed Draft" });
  const frameId = "academic-frame";
  const framePanel: ProductPanelInput = {
    ...originalPanel,
    name: "Academic Frame",
    manifest: { components: {}, state: {}, members: { courses: { target: { projectionId } } } },
    content: { html: "<div id=\"app\"></div>" },
  };
  const app = application(draft.appId);
  app.framePanelId = frameId;
  app.delivery = {
    panels: [panelId, frameId], projections: [projectionId], agents: [], skills: [], packages: [],
  };
  const ws = workspaces.get(draft.workspaceId)!;
  ws.working = serializeApplicationSource({
    kind: "panel",
    appId: draft.appId,
    application: app,
    panels: [
      { id: panelId, revision: 1, input: originalPanel },
      { id: frameId, revision: 1, input: framePanel },
    ],
    projections: [{ id: projectionId, revision: 1, input: projection }],
    assets: [],
  });

  const placement = await resolveApplicationPreviewMember(
    owner, credentials, draft.appId,
    { ref: "working", entryId: "main", panel: "frame" },
    [{ member: "courses" }],
  );
  expect(placement.appPreview?.rootPanelId).toBe(frameId);
  expect(placement.frameRoot).toBe(true);
  expect(placement.projection.id).toBe(projectionId);
});

it("counts the conversations running beside the viewer's own session", async () => {
  const detail = { workspaceId: "workspace-shared", activeRunCount: 2 } as BuilderProjectDetail;
  const viewer = vi.mocked(readOwnedSessionDirectoryRecord);
  viewer.mockReset();
  const record = (workspace_id: string, status: "running" | "stopped") =>
    ({ session: { workspace_id }, latestRun: { status } }) as Awaited<ReturnType<typeof readOwnedSessionDirectoryRecord>>;

  viewer.mockResolvedValueOnce(record("workspace-shared", "running"));
  await expect(readOtherActiveRunCount(owner, detail, "viewer-session")).resolves.toBe(1);
  // The viewer's turn has not started, so it is not among the counted runs.
  viewer.mockResolvedValueOnce(record("workspace-shared", "stopped"));
  await expect(readOtherActiveRunCount(owner, detail, "viewer-session")).resolves.toBe(2);
  viewer.mockResolvedValueOnce(record("workspace-elsewhere", "running"));
  await expect(readOtherActiveRunCount(owner, detail, "viewer-session")).resolves.toBe(2);
  viewer.mockRejectedValueOnce(new HttpError(404, "Conversation not found", "NOT_FOUND"));
  await expect(readOtherActiveRunCount(owner, detail, "gone-session")).resolves.toBe(2);
  await expect(readOtherActiveRunCount(owner, detail, null)).resolves.toBe(2);
  await expect(readOtherActiveRunCount(owner, { ...detail, activeRunCount: 0 }, "viewer-session")).resolves.toBe(0);
  expect(viewer).toHaveBeenCalledTimes(4);
});

it("refuses preview and publish for an invalid component reference", async () => {
  const draft = await createDraftProject(owner, credentials, { name: "Imported Draft" });
  const ws = workspaces.get(draft.workspaceId)!;
  const baseFiles = serializeApplicationSource({
    kind: "panel",
    appId: draft.appId,
    application: application(draft.appId),
    panels: [{ id: panelId, revision: 1, input: originalPanel }],
    projections: [{ id: projectionId, revision: 1, input: projection }],
    assets: [],
  }).map(file => {
    if (file.path === `projections/${projectionId}.json`) {
      const parsed = JSON.parse(decodeFileText(file));
      parsed.componentId = "invalid component id";
      return { ...file, encoding: "utf8" as const, content: JSON.stringify(parsed, null, 2) };
    }
    return file;
  });
  const commit = nextCommit();
  ws.commits.set(commit, baseFiles);
  ws.head = commit;
  ws.working = baseFiles;

  await expect(
    readApplicationPreviewDescriptor(owner, { ...credentials, locale: "zh-CN" }, draft.appId, { ref: "working" }),
  ).rejects.toThrow();

  await expect(
    publishApplicationBuilderSource(owner, { ...credentials, locale: "zh-CN" }, draft.appId, { commit }),
  ).rejects.toMatchObject({ status: 400, code: "APPLICATION_SOURCE_INVALID" });
});

it("forwards packaged manifest.components to readPanelDomainComponents in strict mode so preview carries package authorization", async () => {
  const pkgRelease: Awaited<ReturnType<typeof componentPackagesStore.listComponentPackages>>[number] = {
    name: "charts",
    version: "1.0.0",
    author: "Charts Team",
    digest: "b".repeat(64),
    artifactRoot: "/tmp/charts",
    entries: { "charts/status-pill": "status-pill.js" },
    components: [{
      componentId: "charts:StatusPill",
      role: "presentation",
      meaning: "Status pill",
      module: "charts/status-pill",
      exportName: "StatusPill",
      ports: { props: [], events: [], slots: [] },
    }],
  };
  const listSpy = vi.spyOn(componentPackagesStore, "listComponentPackages").mockResolvedValue([pkgRelease]);
  const readSpy = vi.spyOn(componentPackagesStore, "readComponentPackage").mockResolvedValue(pkgRelease);
  try {
    const draft = await createDraftProject(owner, credentials, { name: "Packaged Slot Preview" });
    const ws = workspaces.get(draft.workspaceId)!;
    const panelWithPkgSlot: ProductPanelInput = {
      ...originalPanel,
      manifest: {
        ...originalPanel.manifest,
        components: { "status-pill": "charts:StatusPill" },
      },
      content: {
        ...originalPanel.content,
        html: "<section><status-pill /></section>\n",
      },
    };
    ws.working = serializeApplicationSource({
      kind: "panel",
      appId: draft.appId,
      application: {
        ...application(draft.appId),
        delivery: { panels: [panelId], projections: [projectionId], packages: ["charts"], agents: [], skills: [] },
      },
      panels: [{ id: panelId, revision: 1, input: panelWithPkgSlot }],
      projections: [{ id: projectionId, revision: 1, input: projection }],
      assets: [],
    });

    const preview = await readApplicationPreviewDescriptor(owner, credentials, draft.appId, { ref: "working" });
    expect(preview.kind).toBe("panel");
    if (preview.kind === "panel") {
      expect(preview.candidate.domainComponents).toEqual({
        "charts:StatusPill": { componentId: "charts:StatusPill", packageRef: "charts" },
      });
    }
  } finally {
    listSpy.mockRestore();
    readSpy.mockRestore();
  }
});

it("uploads validated static assets into assets/ via APPLICATION_UPLOAD_BUILDER_ASSET and returns localized refusals", async () => {
  acceptCurrentProductSaves();
  const pngV1 = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x01, 0xff, 0xfe]);
  const pngV2 = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x02, 0xaa, 0xbb]);

  const uploadOp = panelServerOperation(APPLICATION_UPLOAD_BUILDER_ASSET);
  if (uploadOp.kind !== "action" || uploadOp.effect !== "write" || uploadOp.batch || uploadOp.targetInput !== "app") {
    throw new Error("Expected targeted uploadBuilderAsset action");
  }
  expect(uploadOp.uploads).toEqual([
    expect.objectContaining({
      input: "/file",
      maxBytes: APPLICATION_ASSET_MAX_FILE_BYTES,
      accept: expect.arrayContaining([
        { extension: ".png", mime: "image/png" },
        { extension: ".jpg", mime: "image/jpeg" },
        { extension: ".jpeg", mime: "image/jpeg" },
        { extension: ".webp", mime: "image/webp" },
        { extension: ".gif", mime: "image/gif" },
        { extension: ".webm", mime: "video/webm" },
      ]),
    }),
  ]);

  const appId = "app-direct-upload";
  published(appId);
  const zhCredentials = { ...credentials, locale: "zh-CN" };
  const zhHost = { initiator: { owner, credentials: zhCredentials }, executor: { owner, credentials: zhCredentials }, locale: "zh-CN" } as PanelOperationHost;
  const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: appId };

  // Uploading on an unmaterialized published app lazily materializes and writes assets/hero.png.
  const firstUpload = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: "hero.png", mime: "image/png", size: pngV1.byteLength, bytes: pngV1 } },
    randomUUID(),
  );
  expect(firstUpload).toMatchObject({
    kind: "success",
    data: { path: "assets/hero.png", size: pngV1.byteLength, mime: "image/png" },
    message: "已上传「assets/hero.png」。",
    affected: { objects: [{ objectType: APPLICATION, primaryKey: appId }], objectTypes: [APPLICATION] },
  });

  const project = await appBuilderProjectStore.findByAppId(owner.domainId, appId);
  const ws = workspaces.get(project!.workspaceId)!;
  expect(ws.working.find(f => f.path === "assets/hero.png")?.content).toBe(pngV1.toString("base64"));

  // Spoofed magic bytes (SVG renamed to .png) -> localized Tier-2 refusal.
  const spoofed = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: "fake.png", mime: "image/png", size: 11, bytes: Buffer.from("<svg></svg>") } },
    randomUUID(),
  );
  expect(spoofed).toMatchObject({
    kind: "refusal",
    code: "ASSET_CONTENT_MISMATCH",
    message: expect.stringContaining("内容与扩展名不匹配"),
  });

  // Unsupported extension (.svg) -> localized Tier-2 refusal.
  const unsupported = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: "icon.svg", mime: "image/svg+xml", size: 11, bytes: Buffer.from("<svg></svg>") } },
    randomUUID(),
  );
  expect(unsupported).toMatchObject({
    kind: "refusal",
    code: "UNSUPPORTED_ASSET_TYPE",
    message: expect.stringContaining("不支持的静态资源类型"),
  });

  // Single file > 8 MiB -> localized Tier-2 refusal.
  const oversized = Buffer.alloc(APPLICATION_ASSET_MAX_FILE_BYTES + 1);
  pngV1.copy(oversized);
  const tooLargeSingle = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: "huge.png", mime: "image/png", size: oversized.byteLength, bytes: oversized } },
    randomUUID(),
  );
  expect(tooLargeSingle).toMatchObject({
    kind: "refusal",
    code: "ASSET_FILE_TOO_LARGE",
    message: expect.stringContaining("8 MiB"),
  });

  // Total application source > 20 MiB -> localized Tier-2 refusal.
  const bigChunk = Buffer.alloc(APPLICATION_ASSET_MAX_FILE_BYTES);
  pngV1.copy(bigChunk);
  ws.working = [
    ...ws.working,
    { path: "assets/chunk-1.png", encoding: "base64", content: bigChunk.toString("base64") },
    { path: "assets/chunk-2.png", encoding: "base64", content: bigChunk.toString("base64") },
  ];
  const overflowChunk = Buffer.alloc(APPLICATION_ASSET_MAX_TOTAL_BYTES - 2 * APPLICATION_ASSET_MAX_FILE_BYTES + 1);
  pngV1.copy(overflowChunk);
  const tooLargeTotal = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: "overflow.png", mime: "image/png", size: overflowChunk.byteLength, bytes: overflowChunk } },
    randomUUID(),
  );
  expect(tooLargeTotal).toMatchObject({
    kind: "refusal",
    code: "SOURCE_TOTAL_TOO_LARGE",
    message: expect.stringContaining("20 MiB"),
  });

  // Busy workspace -> localized Tier-2 refusal.
  ws.working = ws.working.filter(f => !f.path.startsWith("assets/chunk-"));
  ws.activeRunCount = 1;
  const busyResult = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: "hero.png", mime: "image/png", size: pngV2.byteLength, bytes: pngV2 } },
    randomUUID(),
  );
  expect(busyResult).toMatchObject({
    kind: "refusal",
    code: "WORKSPACE_BUSY",
    message: expect.stringContaining("正在修改这个应用"),
  });

  // Idle workspace -> overwrite v2 succeeds, then publish v2 and rollback to v1 preserves asset versions.
  ws.activeRunCount = 0;
  ws.working = ws.working.map(file => file.path === panelPath
    ? { ...file, encoding: "utf8" as const, content: `<div id="app"><img src="app-asset:assets/hero.png" /></div>\n` }
    : file);
  const commitV1 = nextCommit();
  ws.commits.set(commitV1, [...ws.working]);
  ws.head = commitV1;
  const relV1 = await publishApplicationBuilderSource(owner, credentials, appId, { commit: commitV1 });
  expect(appAssets.get(appId)?.find(a => a.path === "assets/hero.png")?.bytes.equals(pngV1)).toBe(true);

  const secondUpload = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: "hero.png", mime: "image/png", size: pngV2.byteLength, bytes: pngV2 } },
    randomUUID(),
  );
  expect(secondUpload).toMatchObject({ kind: "success", data: { path: "assets/hero.png", size: pngV2.byteLength } });
  if (secondUpload.kind !== "success") throw new Error("Expected second upload to succeed");
  const commitV2 = (secondUpload.data as { commit: string }).commit;
  await publishApplicationBuilderSource(owner, credentials, appId, { commit: commitV2 });
  expect(appAssets.get(appId)?.find(a => a.path === "assets/hero.png")?.bytes.equals(pngV2)).toBe(true);

  await rollbackApplicationBuilderRelease(owner, credentials, appId, relV1.releaseId);
  expect(appAssets.get(appId)?.find(a => a.path === "assets/hero.png")?.bytes.equals(pngV1)).toBe(true);

  // Legal long filename (200 chars) succeeds without exceeding workspace commit message length limit.
  const longName = `${"a".repeat(196)}.png`;
  const longUpload = await uploadOp.execute(
    zhHost,
    target,
    { file: { name: longName, mime: "image/png", size: pngV1.byteLength, bytes: pngV1 } },
    randomUUID(),
  );
  expect(longUpload).toMatchObject({ kind: "success", data: { path: `assets/${longName}` } });
});

it("refuses managed workspace editing and CLI publication before touching the workspace", async () => {
  const appId = "app-managed";
  published(appId);
  managedApps.add(appId);

  await expect(ensureMaterializedWorkspace(owner, credentials, appId))
    .rejects.toMatchObject({ code: "MARKET_INSTALLATION_MANAGED" });
  await expect(publishApplicationSourceFiles(owner, credentials, appId, []))
    .rejects.toMatchObject({ code: "MARKET_INSTALLATION_MANAGED" });
  await expect(publishApplicationBuilderSource(owner, credentials, appId, {}))
    .rejects.toMatchObject({ code: "MARKET_INSTALLATION_MANAGED" });
  expect(projects.has(appId)).toBe(false);
});

it("enforces applications.save and atomic author/coauthor checks on draft meta updates and first publish", async () => {
  const draft = await createDraftProject(owner, credentials, { name: "Guarded Draft" });
  const project = projects.get(draft.appId)!;
  project.coauthorIds = ["bob"];
  const coauthor = { domainId: owner.domainId, userId: "bob" };
  const coauthorCreds = { token: "bob-token", locale: "en" };

  // 1. Draft coauthor without applications.save is rejected with 403.
  const defaultPost = vi.mocked(backendPost).getMockImplementation()!;
  vi.mocked(backendPost).mockImplementationOnce(async (op, raw, values, opts) => {
    const url = new URL(raw, "http://java.test");
    if (url.pathname === "/authorization/objects/decide-batch") {
      return answer({ decisions: [{ allowed: false, code: "FORBIDDEN", reason: "applications.save required" }] });
    }
    return defaultPost(op, raw, values, opts);
  });
  await expect(updateDraftProjectMeta(coauthor, coauthorCreds, draft.appId, { name: "No Save" }))
    .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

  // 2. Concurrently removed coauthor fails atomic SQL update with 403 FORBIDDEN (not 404).
  vi.spyOn(appBuilderProjectStore, "updateDraftMeta").mockImplementationOnce(async (_domain, appId, actorUserId) => {
    // Simulate concurrent removal before the UPDATE executes.
    projects.get(appId)!.coauthorIds = [];
    const latest = projects.get(appId)!;
    if (latest.createdBy !== actorUserId && !latest.coauthorIds.includes(actorUserId)) return null;
    return latest;
  });
  await expect(updateDraftProjectMeta(coauthor, coauthorCreds, draft.appId, { name: "Removed Midflight" }))
    .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

  // 3. First publish re-reads the latest draft row after export:
  //    (a) concurrently removed coauthor is rejected with 403;
  //    (b) updated coauthorIds are forwarded instead of the stale pre-export snapshot.
  project.coauthorIds = ["bob"];
  const freshPanelId = "fresh-guarded-panel";
  const freshProjId = "fresh-guarded-proj";
  const base = application(draft.appId);
  const manifest = {
    ...base,
    panelUses: [{ ...base.panelUses.filter(isApplicationPanelUse)[0]!, panelId: freshPanelId }],
    delivery: { ...base.delivery!, panels: [freshPanelId], projections: [freshProjId] },
    initialOpenEntryIds: ["main"],
  };
  const freshPanel = {
    ...originalPanel,
    manifest: { ...originalPanel.manifest, members: { summary: { target: { projectionId: freshProjId } } } },
  };
  const workspace = workspaces.get(draft.workspaceId)!;
  workspace.commits.set(workspace.head, serializeApplicationSource({
    kind: "panel", appId: draft.appId, application: manifest,
    panels: [{ id: freshPanelId, revision: 0, input: freshPanel }],
    projections: [{ id: freshProjId, revision: 0, input: projection }],
  }));

  const baseFindForUpdate = vi.mocked(appBuilderProjectStore.findByAppIdForUpdate).getMockImplementation()!;
  vi.mocked(appBuilderProjectStore.findByAppIdForUpdate).mockImplementationOnce(async (domain, id, client) => {
    const row = await baseFindForUpdate(domain, id, client);
    // Simulate bob being removed before the publish transaction acquires the FOR UPDATE row lock.
    return row ? { ...row, coauthorIds: [] } : null;
  });
  await expect(publishApplicationBuilderSource(coauthor, coauthorCreds, draft.appId, { commit: workspace.head }))
    .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

  vi.mocked(appBuilderProjectStore.findByAppIdForUpdate).mockImplementationOnce(async (domain, id, client) => {
    const row = await baseFindForUpdate(domain, id, client);
    // Simulate carol being added concurrently before the publish transaction locks the draft row.
    return row ? { ...row, coauthorIds: ["bob", "carol"] } : null;
  });
  await publishApplicationBuilderSource(coauthor, coauthorCreds, draft.appId, { commit: workspace.head });
  expect(backendPut).toHaveBeenLastCalledWith(
    "application-catalogue-publish-source",
    expect.stringContaining("/source-publication?create=true"),
    expect.objectContaining({
      registration: expect.objectContaining({
        draftOwnerUserId: owner.userId,
        draftCoauthorIds: ["bob", "carol"],
      }),
      declaredOwnedTargets: [
        { kind: "PANEL", id: freshPanelId },
        { kind: "PROJECTION", id: freshProjId },
      ],
    }),
    expect.anything(),
  );
  vi.mocked(appBuilderProjectStore.findByAppIdForUpdate).mockImplementation(baseFindForUpdate);
});

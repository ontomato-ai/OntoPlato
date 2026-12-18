import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { PREVIEW_WRITE_FORBIDDEN, PREVIEW_WRITE_MESSAGE } from "@ontomato/contracts/execution-context";
import type { initialEntryOpeningResultSchema } from "@ontomato/contracts/entry-dependencies";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { z } from "zod";
import { APPLICATION_ASSET_ROOT, type ApplicationAssetMime } from "@ontomato/contracts/application-assets";
import { domainApplicationIconSchema, recommendApplicationIcon } from "@ontomato/contracts/application-icons";
import { applicationCatalogueQueryResultSchema } from "@ontomato/contracts/application-catalogue";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import {
  applicationPanelReferencesRequestSchema, builtinProductPanelInputSchema, chartProjectionSchema, isApplicationPanelUse, isBuiltinProductId, METRIC_CHART_COMPONENT,
  productPanelInputSchema,
  type ProductPanelInput, type ProductProjectionInput,
} from "@ontomato/contracts/product-panels";
import type { ProductStorageBatchUpsertItem } from "@ontomato/contracts/java-product-storage";
import { domainProductIdSchema } from "@ontomato/contracts/product-record-id";
import {
  extractPanelReferenceEdges,
  extractProjectionReferenceEdges,
} from "@ontomato/contracts/product-reference-edges";
import {
  workspaceCommitSchema, workspaceExportSchema, workspaceSchema, workspaceSourceDiffResultSchema, workspaceStateBatchResponseSchema,
  workspaceUncommittedSchema, workspaceWriteFileResultSchema,
  type Workspace, type WorkspaceCommitPage,
  type WorkspaceFile, type WorkspaceTree,
} from "@ontomato/contracts/workspaces";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { supportedLocales, resolveLocale, tForLocale } from "../../i18n";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { transaction } from "../../infrastructure/postgres-transaction";
import { currentProductRecord, findCurrentProducts, type CurrentProductKind } from "../../infrastructure/product-current";
import { batchUpsertStoredProducts } from "../../infrastructure/product-storage-client";
import { lockProducts } from "../../infrastructure/product-write-lock";
import { createLogger } from "../../logging/logger";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import type { JavaPanelRead, JavaPanelReadResult } from "../product-panels/java-panel-reads";
import type { AssistantOwner } from "../assistant/store";
import { applicationAssetsStore, type ApplicationAssetRecord } from "../application-assets/store";
import {
  assertPanelAssetReferencesExist,
  assertValidApplicationAssetBytes,
  decodeWorkspaceFileBytes,
  type PanelAssetCheckTarget,
} from "../application-assets/validate";
import { readInitialEntryCandidates } from "../governance/policy-access";
import { readPrincipalDirectory } from "../identity/principal-directory";
import { storedPanelAuthoringDefinition } from "../product-panels/stored-panel-definition";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import {
  publishCurrentProductChanges,
  requireOrdinaryProjection,
  translateStorageWriteConflict,
  validateApplicationPanelReferences,
  validateProjectionForSave,
} from "../product-panels/current";
import { currentDefinition } from "../product-panels/access";
import { requireObject } from "../product-governance/authorization";
import { validateCurrentProductReferences } from "../product-panels/references";
import { assertAppBuilderAccess } from "./access";
import { readAdmittedLiveApplicationSnapshot, readBuilderApplicationMetadata, readLiveApplicationSnapshot, type LiveSnapshotResult } from "./live-snapshot";
import {
  appBuilderProjectStore, appWorkspaceSlot, draftApplicationMetaSchema,
  type AppBuilderProjectRow, type AppBuilderReleaseRow, type DraftApplicationMeta,
} from "./project-store";
import {
  APPLICATION_SOURCE_FILE, PANELS_SOURCE_DIR, applicationDirectPanelIds, computeLiveFingerprint,
  detectConflictMarkers, diffFingerprints, panelDirectReferences, parseApplicationSource, readStoredApplicationSource,
  serializeApplicationSource, sha256Canonical,
  type ApplicationSourceManifest, type DriftReport,
} from "./source-codec";
import { tForLocale as builderOperationText } from "../../i18n";
import { threeWayMergeFiles } from "./three-way-merge";
import {
  verifyApplicationComponentDependencies,
} from "./component-dependencies";

const PREFERRED_FILES = [APPLICATION_SOURCE_FILE];
const logger = createLogger("app-builder-publication");

type BusyReasonKey = "busyRestore" | "busySync" | "busyImport" | "busyDeleteDraft" | "busyDeleteApp" | "busyUploadAsset";

function busyError(locale: string | undefined, key: BusyReasonKey): HttpError {
  return new HttpError(409, tForLocale(locale, `panels.appBuilder.${key}`), "WORKSPACE_BUSY", undefined, { localized: true });
}

async function rethrowWorkspaceBusy<T>(
  locale: string | undefined,
  key: BusyReasonKey,
  fn: () => Promise<T>,
): Promise<T> {
  try {
    return await fn();
  } catch (error) {
    if (error instanceof HttpError && error.status === 409 && error.code === "WORKSPACE_BUSY") {
      throw busyError(locale, key);
    }
    throw error;
  }
}

/**
 * Refuses a whole-tree rewrite when the uncommitted files it would discard are no longer the set the person confirmed:
 * acting on the new set would discard changes nobody agreed to lose.
 */
async function assertConfirmedDiscard(
  runtime: RuntimeClient, workspaceId: string, locale: string | undefined, confirmed: readonly string[],
) {
  const current = workspaceUncommittedSchema.parse(await runtime.request(`/v1/workspaces/${workspaceId}/uncommitted`)).files;
  const expected = new Set(confirmed);
  if (new Set(current).size !== expected.size || current.some(file => !expected.has(file)))
    throw new HttpError(409, builderOperationText(locale, "panels.appBuilder.uncommittedChanged"), "UNCOMMITTED_CHANGED");
}

export interface BuilderProjectSummary {
  appId: string;
  name: string;
  names: Record<string, string>;
  descriptions: Record<string, string>;
  icon: string;
  published: boolean;
  workspaceId: string | null;
  busy: boolean;
  activeRunCount: number;
  updatedAt: string;
  canEditEntries: boolean;
}

export interface BuilderPreviewEntry {
  id: string;
  panelId: string;
  label: string;
  path: string;
}

export interface BuilderProjectDetail extends BuilderProjectSummary {
  sourceKind: "panel" | "empty";
  materialized: boolean;
  managed?: boolean;
  managedReason?: string;
  headCommit: string | null;
  openPath: string | null;
  managePath: string | null;
  drift: DriftReport;
  conflictFiles: string[];
  hasConflicts: boolean;
  previewEntries: BuilderPreviewEntry[];
  foreignPanelIds: string[];
  foreignProjectionIds: string[];
  currentReleaseId: string | null;
}

export interface BuilderPublishEntryChoice {
  id: string;
  label: string;
  path: string;
}

export type BuilderPublishEntryChoices =
  | {
      kind: "entries";
      commit: string;
      entries: BuilderPublishEntryChoice[];
      initialOpenEntryIds?: string[];
    }
  | { kind: "missing" }
  | { kind: "invalid"; reason: string };

/** Why the publish form cannot submit. Publishing reads committed history and is not blocked by active runs. */
export function builderPublishBlock(detail: BuilderProjectDetail) {
  if (!detail.materialized) return "notMaterialized";
  if (detail.drift.hasDrift) return "driftBlocking";
  if (detail.hasConflicts) return "conflictsBlocking";
}

export interface AuthorizedProjectContext {
  domainId: string;
  appId: string;
  published: boolean;
  project: AppBuilderProjectRow | null;
  live: LiveSnapshotResult | null;
  metadata: DraftApplicationMeta;
  runtime: RuntimeClient;
}

export function appRuntimeClient(owner: AssistantOwner, appId: string): RuntimeClient {
  return new RuntimeClient(owner.domainId, undefined, owner.userId, appWorkspaceSlot(appId));
}

function localizedNameOf(names: Record<string, string>, locale: string | undefined, fallback: string): string {
  return localizedApplicationText(names, resolveLocale(locale)) ?? fallback;
}

function defaultLocalizedMap(name: string): Record<string, string> {
  return Object.fromEntries(supportedLocales().map(locale => [locale, name]));
}

function filesAreCanonicalEqual(a: unknown, b: unknown): boolean {
  return sha256Canonical(a) === sha256Canonical(b);
}

function draftMetadata(owner: AssistantOwner, project: AppBuilderProjectRow | null) {
  if (!project?.draftMeta) return;
  if (project.createdBy !== owner.userId && !project.coauthorIds.includes(owner.userId)) {
    throw new HttpError(404, "Application project not found", "NOT_FOUND");
  }
  return project.draftMeta;
}

/**
 * Authorizes access to an application project:
 * - Published domain application: caller must satisfy Java `canMaintain === true` (excludes `builtin` & `connected`).
 * - Unpublished draft: must exist in `app_builder_projects` with `draft_meta IS NOT NULL` AND caller is `created_by` or in `coauthor_ids`.
 */
export async function authorizeBuilderProject(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  options: { skipLiveRead?: boolean; localWrite?: boolean } = {},
): Promise<AuthorizedProjectContext> {
  const project = await appBuilderProjectStore.findByAppId(owner.domainId, appId);
  const runtime = appRuntimeClient(owner, appId);

  const draft = draftMetadata(owner, project);
  if (draft) return { domainId: owner.domainId, appId, published: false, project, live: null, metadata: draft, runtime };

  if (options.localWrite) await applicationCatalogueClient(credentials).requireLocalWrite(appId);

  if (options.skipLiveRead) {
    const metadata = await readBuilderApplicationMetadata(appId, credentials);
    return { domainId: owner.domainId, appId, published: true, project, live: null, metadata, runtime };
  }

  let live: LiveSnapshotResult;
  try {
    live = await readLiveApplicationSnapshot(owner.domainId, appId, credentials, { ownedOnly: project !== null });
  } catch (error) {
    if (error instanceof HttpError && error.status === 404) {
      throw new HttpError(404, "Application project not found", "NOT_FOUND");
    }
    throw error;
  }
  const metadata = live.snapshot.application.declaration;
  return { domainId: owner.domainId, appId, published: true, project, live, metadata, runtime };
}

async function locateBuilderProject(owner: AssistantOwner, appId: string) {
  const project = await appBuilderProjectStore.findByAppId(owner.domainId, appId);
  return { project, draft: draftMetadata(owner, project) };
}

function builderProjectContext(
  owner: AssistantOwner, appId: string, project: AppBuilderProjectRow | null, draft: DraftApplicationMeta | undefined,
  metadata: DraftApplicationMeta, live: LiveSnapshotResult | null = null,
): AuthorizedProjectContext {
  return { domainId: owner.domainId, appId, project, live, published: draft === undefined, metadata, runtime: appRuntimeClient(owner, appId) };
}

/** The project row locates the owner; published authority comes from the same Java read item. */
export async function prepareBuilderProjectMetadataRead(owner: AssistantOwner, appId: string) {
  const { project, draft } = await locateBuilderProject(owner, appId);
  return {
    call: draft ? undefined : { type: APPLICATION, name: "builderProjectMetadata", parameters: { primaryKey: appId } },
    present(payload: unknown): AuthorizedProjectContext {
      return builderProjectContext(owner, appId, project, draft, draft ?? draftApplicationMetaSchema.parse(payload));
    },
  };
}

export function builderFactPayload(result: JavaPanelReadResult) {
  if (result.status === "ready") return result.payload;
  if (result.status === "forbidden") throw new HttpError(403, result.error, result.code ?? undefined);
  if (result.status === "error") throw new HttpError(502, result.error, result.code ?? undefined);
  throw new HttpError(404, "Application project not found", "NOT_FOUND");
}

export async function prepareBuilderProjectFacts(
  owner: AssistantOwner, appId: string, { live }: { live: boolean },
) {
  const { project, draft } = await locateBuilderProject(owner, appId);
  const facts: { call: NonNullable<JavaPanelRead["call"]> }[] = [];
  const catalogueIndex = draft ? undefined : facts.push({
    call: { type: APPLICATION, name: live ? "builderProjectRecord" : "builderProjectMetadata", parameters: { primaryKey: appId } },
  }) - 1;
  return {
    facts, catalogueIndex,
    async context(results: readonly JavaPanelReadResult[]) {
      if (draft) return builderProjectContext(owner, appId, project, draft, draft);
      const payload = builderFactPayload(results[catalogueIndex!]);
      if (!live) return builderProjectContext(owner, appId, project, draft, draftApplicationMetaSchema.parse(payload));
      const snapshot = await readAdmittedLiveApplicationSnapshot(owner.domainId, appId, payload, project !== null);
      return builderProjectContext(owner, appId, project, draft, snapshot.snapshot.application.declaration, snapshot);
    },
  };
}

export const builderProjectRowsSchema = z.array(applicationCatalogueQueryResultSchema.shape.rows.element.pick({
  id: true, names: true, descriptions: true, icon: true, updatedAt: true, canEditEntries: true,
}));

export async function mergeBuilderProjects(
  owner: AssistantOwner, locale: string | undefined, editableApps: z.infer<typeof builderProjectRowsSchema>, search?: string,
): Promise<BuilderProjectSummary[]> {
  const [drafts, projectMap] = await Promise.all([
    appBuilderProjectStore.listDraftsForAuthor(owner.domainId, owner.userId),
    appBuilderProjectStore.listByAppIds(owner.domainId, editableApps.map(row => row.id)),
  ]);

  const publishedIds = new Set(editableApps.map(row => row.id));
  const boundProjects = [
    ...drafts.filter(draft => !publishedIds.has(draft.appId)),
    ...editableApps.flatMap(row => {
      const bound = projectMap.get(row.id);
      return bound ? [bound] : [];
    }),
  ];

  const workspaces = boundProjects.map(bound => ({ id: bound.workspaceId, owner: appWorkspaceSlot(bound.appId) }));
  const states = workspaces.length === 0 ? [] : workspaceStateBatchResponseSchema.parse(
    await new RuntimeClient(owner.domainId, undefined, owner.userId).request("/v1/workspaces/states", "POST", { workspaces }),
  ).states;
  const workspaceStatus = new Map(states.map(state => [state.id, state]));

  const items: BuilderProjectSummary[] = [];

  for (const draft of drafts) {
    if (publishedIds.has(draft.appId) || !draft.draftMeta) continue;
    if (search && ![draft.appId, ...Object.values(draft.draftMeta.names), ...Object.values(draft.draftMeta.descriptions)]
      .some(value => value.toLowerCase().includes(search.toLowerCase()))) continue;
    const ws = workspaceStatus.get(draft.workspaceId);
    items.push({
      appId: draft.appId,
      name: localizedNameOf(draft.draftMeta.names, locale, draft.appId),
      names: draft.draftMeta.names,
      descriptions: draft.draftMeta.descriptions,
      icon: draft.draftMeta.icon,
      published: false,
      workspaceId: draft.workspaceId,
      busy: (ws?.activeRunCount ?? 0) > 0,
      activeRunCount: ws?.activeRunCount ?? 0,
      updatedAt: ws?.updatedAt ?? draft.updatedAt,
      canEditEntries: false,
    });
  }

  for (const row of editableApps) {
    const bound = projectMap.get(row.id);
    const ws = bound ? workspaceStatus.get(bound.workspaceId) : undefined;
    items.push({
      appId: row.id,
      name: localizedNameOf(row.names, locale, row.id),
      names: row.names,
      descriptions: row.descriptions,
      icon: row.icon,
      published: true,
      workspaceId: bound?.workspaceId ?? null,
      busy: (ws?.activeRunCount ?? 0) > 0,
      activeRunCount: ws?.activeRunCount ?? 0,
      updatedAt: ws?.updatedAt ?? row.updatedAt ?? bound?.updatedAt ?? new Date(0).toISOString(),
      canEditEntries: row.canEditEntries,
    });
  }

  items.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  return items;
}

async function readWorkspaceFiles(
  runtime: RuntimeClient,
  workspaceId: string,
  commit?: string,
): Promise<WorkspaceFile[]> {
  const query = commit ? `?${new URLSearchParams({ commit })}` : "";
  const tree = (await runtime.request(`/v1/workspaces/${workspaceId}/tree${query}`)) as WorkspaceTree;
  const files = await Promise.all(
    tree.files.map(async entry => {
      const params = new URLSearchParams({ path: entry.path, ...(commit && { commit }) });
      const bytes = await runtime.bytes(`/v1/workspaces/${workspaceId}/files/content?${params}`);
      return {
        path: entry.path,
        encoding: "base64" as const,
        content: bytes.toString("base64"),
      };
    }),
  );
  return files.sort((a, b) => a.path.localeCompare(b.path));
}

function previewEntriesFromManifest(manifest: ApplicationSourceManifest, locale?: string): BuilderPreviewEntry[] {
  return manifest.panelUses.filter(isApplicationPanelUse).map(use => ({
    id: use.id,
    panelId: use.panelId,
    label: localizedApplicationText(use.names, resolveLocale(locale))!,
    path: use.path,
  }));
}

/** Reads application identity and workspace status without traversing source files or live definitions. */
export async function getBuilderProjectStatus(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  options: { localWrite?: boolean } = {},
) {
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true, ...options });
  return readBuilderProjectStatus(ctx, credentials.locale);
}

export async function readBuilderProjectStatus(ctx: AuthorizedProjectContext, locale?: string) {
  const workspaceId = ctx.project?.workspaceId ?? null;
  const workspace = workspaceId === null ? null
    : workspaceSchema.parse(await ctx.runtime.request(`/v1/workspaces/${workspaceId}`));
  return {
    ...ctx.metadata,
    name: localizedNameOf(ctx.metadata.names, locale, ctx.appId),
    published: ctx.published,
    ...(!ctx.published && ctx.project ? {
      createdBy: ctx.project.createdBy,
      coauthorIds: ctx.project.coauthorIds,
    } : {}),
    materialized: workspace !== null,
    workspaceId,
    busy: (workspace?.activeRunCount ?? 0) > 0,
    activeRunCount: workspace?.activeRunCount ?? 0,
    headCommit: workspace?.headCommit ?? null,
  };
}

/** Reads a single application project with drift, source conflicts, and preview state. */
export async function getBuilderProject(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
): Promise<BuilderProjectDetail> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId);
  return readBuilderProjectDetail(owner.domainId, ctx, credentials.locale);
}

export async function readBuilderProjectDetail(
  domainId: string, ctx: AuthorizedProjectContext, locale: string | undefined,
): Promise<BuilderProjectDetail> {
  const { appId, project, live, runtime } = ctx;

  let workspace: Workspace | null = null;
  let workingFiles: WorkspaceFile[] = [];

  if (project) {
    workspace = workspaceSchema.parse(await runtime.request(`/v1/workspaces/${project.workspaceId}`));
    workingFiles = await readWorkspaceFiles(runtime, project.workspaceId);
  }

  let sourceKind: "panel" | "empty" = "empty";
  let previewEntries: BuilderPreviewEntry[] = [];
  let conflictFiles: string[] = [];

  if (project) {
    conflictFiles = detectConflictMarkers(workingFiles);
    if (conflictFiles.length > 0) {
      sourceKind = "panel";
    } else {
      try {
        const parsed = parseApplicationSource(workingFiles, locale);
        if (parsed.kind === "panel-app") {
          sourceKind = "panel";
          previewEntries = previewEntriesFromManifest(parsed.application, locale);
        }
      } catch (error) {
        if (!(error instanceof z.ZodError) && !(error instanceof HttpError && error.code === "APPLICATION_SOURCE_INVALID")) throw error;
        // Malformed intermediate files in working tree still show as panel source so user/agent can fix them.
        sourceKind = workingFiles.some(f => f.path === APPLICATION_SOURCE_FILE)
          ? "panel"
          : "empty";
      }
    }
  } else if (live) {
    sourceKind = "panel";
    previewEntries = previewEntriesFromManifest(live.snapshot.application, locale);
  }

  const drift = readBuilderProjectDrift(ctx, locale);

  const { names, descriptions, icon } = ctx.metadata;
  const releases = ctx.published && project ? await appBuilderProjectStore.listReleases(domainId, appId) : [];

  return {
    appId,
    name: localizedNameOf(names, locale, appId),
    names,
    descriptions,
    icon,
    published: ctx.published,
    workspaceId: project?.workspaceId ?? null,
    busy: (workspace?.activeRunCount ?? 0) > 0,
    activeRunCount: workspace?.activeRunCount ?? 0,
    updatedAt: workspace?.updatedAt ?? project?.updatedAt ?? new Date().toISOString(),
    canEditEntries: live?.applicationMeta.canEditEntries ?? false,
    sourceKind,
    materialized: project !== null,
    ...(live?.applicationMeta.managed && { managed: true }),
    ...(live?.applicationMeta.managedReason !== undefined && { managedReason: live.applicationMeta.managedReason }),
    headCommit: workspace?.headCommit ?? null,
    openPath: live ? (live.applicationMeta.entryHome ?? live.applicationMeta.entryPath) : null,
    managePath: live ? `/ontology/applications/detail?selected=${encodeURIComponent(appId)}&tab=permissions` : null,
    drift,
    conflictFiles,
    hasConflicts: conflictFiles.length > 0,
    previewEntries,
    foreignPanelIds: live?.foreignPanelIds ?? [],
    foreignProjectionIds: live?.foreignProjectionIds ?? [],
    currentReleaseId: releases[0]?.id ?? null,
  };
}

/**
 * Conversations running in the workspace other than the viewer's own. The owner answers it, not the page: the page
 * cannot tell whether its own turn is already counted, because a turn is counted only once it has started.
 */
export async function readOtherActiveRunCount(
  owner: AssistantOwner, detail: BuilderProjectDetail, viewerSessionId: string | null,
): Promise<number> {
  if (!viewerSessionId || !detail.workspaceId || detail.activeRunCount === 0) return detail.activeRunCount;
  const { readOwnedSessionDirectoryRecord } = await import("../assistant/session-directory");
  const viewer = await readOwnedSessionDirectoryRecord(owner, viewerSessionId).catch((error: unknown) => {
    // A session the viewer no longer has, or never had, is not one of the counted conversations.
    if (error instanceof HttpError && error.status === 404) return null;
    throw error;
  });
  const viewerRunning = viewer?.session.workspace_id === detail.workspaceId && viewer.latestRun?.status === "running";
  // The count and the viewer's status are two reads; a turn starting between them must not make the count negative.
  return Math.max(0, detail.activeRunCount - Number(viewerRunning));
}

export function readBuilderProjectDrift(ctx: AuthorizedProjectContext, locale?: string): DriftReport {
  const { appId, live, project } = ctx;
  if (!live || !project?.lastSyncedFingerprint) return { hasDrift: false, items: [] };
  return diffFingerprints(project.lastSyncedFingerprint, computeLiveFingerprint(live.snapshot), {
    applicationLabel: localizedNameOf(live.snapshot.application.declaration.names, locale, appId),
    panelLabels: live.panelLabels,
    projectionLabels: live.projectionLabels,
  });
}

export function builderRestoreBlock(
  state: Pick<BuilderProjectDetail, "materialized" | "busy" | "headCommit">, commit: unknown,
) {
  if (!state.materialized) return "notMaterialized";
  if (state.busy) return "busyRestore";
  if (commit === state.headCommit) return "currentCommit";
}

export function builderRollbackBlock(
  state: Pick<BuilderProjectDetail, "drift" | "currentReleaseId">, releaseId: unknown,
) {
  if (state.drift.hasDrift) return "driftBlocking";
  if (state.currentReleaseId && releaseId === state.currentReleaseId) return "currentRelease";
}

/**
 * Creates a brand-new unpublished draft project.
 * Writes ONLY to `app_builder_projects` + `agent-runtime` workspace — NEVER to Java `ApplicationCatalog`.
 */
export async function createDraftProject(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  input: { name: string; description?: string; icon?: string },
): Promise<{ appId: string; workspaceId: string }> {
  await assertAppBuilderAccess(credentials);
  const name = input.name.trim();
  if (!name) throw new HttpError(400, "Application name is required", "INVALID_REQUEST");
  const icon = input.icon ?? recommendApplicationIcon(name);
  domainApplicationIconSchema.parse(icon);

  const appId = `app-${randomUUID()}`;
  const runtime = appRuntimeClient(owner, appId);
  const workspace = workspaceSchema.parse(await runtime.request("/v1/workspaces", "POST", { name }));

  const draftMeta: DraftApplicationMeta = {
    names: defaultLocalizedMap(name),
    descriptions: input.description?.trim() ? defaultLocalizedMap(input.description.trim()) : {},
    icon,
  };

  await appBuilderProjectStore.insertProject({
    domainId: owner.domainId,
    appId,
    workspaceId: workspace.id,
    createdBy: owner.userId,
    draftMeta,
  });

  return { appId, workspaceId: workspace.id };
}

async function normalizeAndValidateDraftCoauthors(
  credentials: AssistantCredentials,
  creatorId: string,
  existingCoauthors: readonly string[],
  requested: readonly string[],
): Promise<string[]> {
  const existing = new Set(existingCoauthors);
  const normalized: string[] = [];
  const seen = new Set<string>();
  for (const raw of requested) {
    const id = raw.trim();
    if (!id || id === creatorId || seen.has(id)) continue;
    seen.add(id);
    normalized.push(id);
  }
  const newlyAdded = normalized.filter(id => !existing.has(id));
  if (newlyAdded.length > 0) {
    const active = await readPrincipalDirectory(credentials, {
      kind: "member",
      ids: newlyAdded,
      activeOnly: true,
    });
    const activeSet = new Set(active.options.map(option => option.id));
    for (const id of newlyAdded) {
      if (!activeSet.has(id)) {
        throw new HttpError(400, `Coauthor must be an active member of this domain: ${id}`, "INVALID_REQUEST");
      }
    }
  }
  return normalized;
}

export async function updateDraftProjectMeta(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  input: { name?: string; description?: string; icon?: string; coauthorIds?: string[] },
): Promise<AppBuilderProjectRow> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true });
  if (ctx.published || !ctx.project?.draftMeta) {
    throw new HttpError(409, "Published applications are edited via the application identity API", "APPLICATION_PUBLISHED");
  }
  const current = ctx.project.draftMeta;
  const nextName = input.name?.trim();
  if (input.icon !== undefined && input.icon !== current.icon) {
    domainApplicationIconSchema.parse(input.icon);
  }
  const nextMeta: DraftApplicationMeta = {
    names: nextName ? defaultLocalizedMap(nextName) : current.names,
    descriptions: input.description !== undefined
      ? (input.description.trim() ? defaultLocalizedMap(input.description.trim()) : {})
      : current.descriptions,
    icon: input.icon ?? current.icon,
  };
  const nextCoauthors = input.coauthorIds !== undefined
    ? await normalizeAndValidateDraftCoauthors(credentials, ctx.project.createdBy, ctx.project.coauthorIds, input.coauthorIds)
    : undefined;
  if (nextName) {
    await ctx.runtime.request(`/v1/workspaces/${ctx.project.workspaceId}`, "PATCH", { name: nextName });
  }
  const updated = await appBuilderProjectStore.updateDraftMeta(owner.domainId, appId, nextMeta, nextCoauthors);
  if (!updated) throw new HttpError(404, "Draft project not found", "NOT_FOUND");
  return updated;
}

export async function updateBuilderProjectMeta(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  input: { name?: string; description?: string; icon?: string; coauthorIds?: string[] },
): Promise<void> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true });
  if (input.name === undefined && input.description === undefined && input.icon === undefined && input.coauthorIds === undefined) return;
  if (!ctx.published) {
    await updateDraftProjectMeta(owner, credentials, appId, input);
    return;
  }
  if (input.name === undefined && input.description === undefined && input.icon === undefined) return;

  const detail = await getBuilderProjectStatus(owner, credentials, appId);
  if (input.icon && input.icon !== detail.icon) domainApplicationIconSchema.parse(input.icon);

  const name = input.name?.trim();
  const description = input.description?.trim();
  const currentDescription = detail.descriptions[credentials.locale ?? "en"] ?? Object.values(detail.descriptions)[0] ?? "";
  await applicationCatalogueClient(credentials).saveIdentity(appId, {
    names: name === undefined || name === detail.name ? detail.names : defaultLocalizedMap(name),
    descriptions: description === undefined || description === currentDescription ? detail.descriptions
      : description ? defaultLocalizedMap(description) : {},
    icon: input.icon ?? detail.icon,
  });
}

/**
 * Lazily materializes an application's git workspace on first explicit write (first chat message
 * or explicit sync). For directly-registered published panel apps, claims unclaimed resources in
 * `app_builder_owned_resources`, serializes the live definition into the initial commit, and
 * records `last_synced_fingerprint` and `last_synced_commit`.
 */
export async function ensureMaterializedWorkspace(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
): Promise<AppBuilderProjectRow> {
  const { project, runtime } = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true, localWrite: true });
  if (project) return project;

  return appBuilderProjectStore.withMaterializationLock(owner.domainId, appId, async client => {
    const existing = await appBuilderProjectStore.findByAppId(owner.domainId, appId, client);
    if (existing) return existing;

    const [{ snapshot }, assets] = await Promise.all([
      readLiveApplicationSnapshot(owner.domainId, appId, credentials, { ownedOnly: true, client }),
      applicationAssetsStore.listAll(owner.domainId, appId, client),
    ]);
    const name = localizedNameOf(snapshot.application.declaration.names, credentials.locale, appId);
    const workspace = workspaceSchema.parse(await runtime.request("/v1/workspaces", "POST", { name }));
    const { commit } = z.object({ commit: workspaceCommitSchema }).parse(
      await runtime.request(`/v1/workspaces/${workspace.id}/import`, "POST", {
        files: serializeApplicationSource({ ...snapshot, assets }),
        message: "Initialize source from current application definition",
      }),
    );
    return appBuilderProjectStore.insertProject({
      domainId: owner.domainId,
      appId,
      workspaceId: workspace.id,
      createdBy: owner.userId,
      draftMeta: null,
      lastSyncedFingerprint: computeLiveFingerprint(snapshot),
      lastSyncedCommit: commit,
    }, client);
  });
}

export async function readBuilderSourceFiles(ctx: AuthorizedProjectContext, commit?: string) {
  if (ctx.project) {
    const query = commit ? `?${new URLSearchParams({ commit })}` : "";
    const tree = (await ctx.runtime.request(`/v1/workspaces/${ctx.project.workspaceId}/tree${query}`)) as WorkspaceTree;
    return [...tree.files].sort((a, b) => {
      const pa = PREFERRED_FILES.indexOf(a.path) + 1 || PREFERRED_FILES.length + 1;
      const pb = PREFERRED_FILES.indexOf(b.path) + 1 || PREFERRED_FILES.length + 1;
      return pa - pb || a.path.localeCompare(b.path);
    });
  }
  if (ctx.live) {
    const derived = serializeApplicationSource({ ...ctx.live.snapshot, assets: [] });
    return derived.map(file => ({ path: file.path, size: decodeWorkspaceFileBytes(file).byteLength }));
  }
  return [];
}

export async function readBuilderSourceFile(ctx: AuthorizedProjectContext, filePath: string, commit?: string) {
  if (ctx.project) {
    const params = new URLSearchParams({ path: filePath, ...(commit && { commit }) });
    const bytes = await ctx.runtime.bytes(`/v1/workspaces/${ctx.project.workspaceId}/files/content?${params}`);
    return { path: filePath, bytes };
  }
  if (ctx.live) {
    const derived = serializeApplicationSource({ ...ctx.live.snapshot, assets: [] });
    const match = derived.find(file => file.path === filePath);
    if (!match) throw new HttpError(404, `File '${filePath}' not found`, "NOT_FOUND");
    return { path: filePath, bytes: decodeWorkspaceFileBytes(match) };
  }
  throw new HttpError(404, `File '${filePath}' not found`, "NOT_FOUND");
}

export async function readBuilderSourceCommits(ctx: AuthorizedProjectContext, offset: number, limit: number) {
  if (!ctx.project) return { headCommit: null, items: [], hasMore: false, busy: false };
  const [ws, page] = await Promise.all([
    ctx.runtime.request(`/v1/workspaces/${ctx.project.workspaceId}`).then(v => workspaceSchema.parse(v)),
    readBuilderCommitPage(ctx, offset, limit),
  ]);
  return { headCommit: ws.headCommit, ...page, busy: ws.activeRunCount > 0 };
}

export async function readBuilderCommitPage(ctx: AuthorizedProjectContext, offset: number, limit: number) {
  if (!ctx.project) return { items: [], hasMore: false };
  const page = (await ctx.runtime.request(
    `/v1/workspaces/${ctx.project.workspaceId}/commits?${new URLSearchParams({ offset: String(offset), limit: String(limit + 1) })}`,
  )) as WorkspaceCommitPage;
  return { items: page.items.slice(0, limit), hasMore: page.items.length > limit };
}

export async function readBuilderCommitEntryChoices(
  ctx: AuthorizedProjectContext,
  commit: string | null,
  locale?: string,
): Promise<BuilderPublishEntryChoices> {
  if (!ctx.project || !commit) return { kind: "missing" };
  const tree = (await ctx.runtime.request(
    `/v1/workspaces/${ctx.project.workspaceId}/tree?${new URLSearchParams({ commit })}`,
  )) as WorkspaceTree;
  if (!tree.files.some(file => file.path === APPLICATION_SOURCE_FILE)) {
    return { kind: "missing" };
  }
  const params = new URLSearchParams({ path: APPLICATION_SOURCE_FILE, commit });
  const bytes = await ctx.runtime.bytes(`/v1/workspaces/${ctx.project.workspaceId}/files/content?${params}`);
  let raw: unknown;
  try {
    raw = JSON.parse(bytes.toString("utf8"));
  } catch (error) {
    if (error instanceof SyntaxError) {
      return { kind: "invalid", reason: tForLocale(locale, "panels.appBuilder.sourceInvalidJson", { path: APPLICATION_SOURCE_FILE }) };
    }
    throw error;
  }
  let parsed: ApplicationSourceManifest;
  try {
    parsed = readStoredApplicationSource(raw);
  } catch (error) {
    if (error instanceof z.ZodError) {
      return { kind: "invalid", reason: tForLocale(locale, "panels.appBuilder.sourceInvalidSchema") };
    }
    throw error;
  }
  const resolvedLocale = resolveLocale(locale);
  const entries = parsed.panelUses.map(use => ({
    id: use.id,
    label: localizedApplicationText(use.names, resolvedLocale) ?? use.id,
    path: use.path,
  }));
  return {
    kind: "entries",
    commit,
    entries,
    ...(parsed.initialOpenEntryIds !== undefined && { initialOpenEntryIds: parsed.initialOpenEntryIds }),
  };
}

export async function readBuilderSourceDiff(ctx: AuthorizedProjectContext, target: string) {
  if (!ctx.project) return { patch: "", from: null, to: "working", commit: null, materialized: false };
  return workspaceSourceDiffResultSchema.parse(await ctx.runtime.request(
    `/v1/workspaces/${ctx.project.workspaceId}/source-diff?${new URLSearchParams({ target })}`,
  ));
}

export async function listBuilderUncommittedFiles(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
): Promise<string[]> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true });
  if (!ctx.project) return [];
  return workspaceUncommittedSchema.parse(
    await ctx.runtime.request(`/v1/workspaces/${ctx.project.workspaceId}/uncommitted`),
  ).files;
}

export async function restoreApplicationSourceCommit(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  commit: string,
  confirmedDiscard: readonly string[],
): Promise<{ commit: string }> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true, localWrite: true });
  if (!ctx.project) throw new HttpError(409, "No source history to restore", "SOURCE_NOT_MATERIALIZED");
  await assertConfirmedDiscard(ctx.runtime, ctx.project.workspaceId, credentials.locale, confirmedDiscard);
  const saved = z.object({ commit: workspaceCommitSchema }).parse(
    await rethrowWorkspaceBusy(credentials.locale, "busyRestore", () =>
      ctx.runtime.request(`/v1/workspaces/${ctx.project!.workspaceId}/restore`, "POST", { commit })),
  );
  return saved;
}

/**
 * Validates and uploads one static asset file directly into the application source workspace's `assets/` directory,
 * committing only that file so it flows through preview, publish, and release rollback.
 */
export async function uploadBuilderAsset(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  file: { name: string; bytes: Buffer; mime?: string },
  locale?: string,
): Promise<{ path: string; commit: string; size: number; mime: ApplicationAssetMime }> {
  const effectiveLocale = locale ?? credentials.locale;
  await assertAppBuilderAccess(credentials);
  const assetPath = `${APPLICATION_ASSET_ROOT}/${file.name}`;
  const checked = assertValidApplicationAssetBytes(assetPath, file.bytes, file.mime, effectiveLocale);
  const project = await ensureMaterializedWorkspace(owner, credentials, appId);
  const runtime = appRuntimeClient(owner, appId);

  const saved = workspaceWriteFileResultSchema.parse(
    await rethrowWorkspaceBusy(effectiveLocale, "busyUploadAsset", async () => {
      try {
        return await runtime.request(`/v1/workspaces/${project.workspaceId}/files`, "POST", {
          file: { path: checked.path, encoding: "base64", content: file.bytes.toString("base64") },
          message: "Upload static asset",
        });
      } catch (error) {
        if (error instanceof HttpError && error.status === 413 && error.code === "SOURCE_TOO_LARGE") {
          throw new HttpError(
            413,
            tForLocale(effectiveLocale, "panels.appBuilder.assetTotalTooLarge"),
            "SOURCE_TOTAL_TOO_LARGE",
            undefined,
            { localized: true, technicalDetail: error.message },
          );
        }
        throw error;
      }
    }),
  );
  return { path: saved.path, commit: saved.commit, size: checked.size, mime: checked.mime };
}

/**
 * Synchronizes current live platform definitions into the application's source repository
 * using a 3-way merge anchored at `last_synced_commit`.
 * Preserves committed unpublished changes alongside platform edits; discards uncommitted working-tree
 * edits after user confirmation, emits standard conflict markers on overlapping divergent changes,
 * and returns the list of conflicted files.
 */
export async function syncApplicationBuilderSource(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  confirmedDiscard: readonly string[],
): Promise<{ commit: string; mergedPaths: string[]; conflictFiles: string[]; hasConflicts: boolean }> {
  const { project: existing, runtime, published } = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true, localWrite: true });
  if (!published) {
    throw new HttpError(409, "Unpublished application has no live platform definition to sync", "APPLICATION_NOT_PUBLISHED");
  }

  // If no workspace yet, lazy materialization initializes cleanly from live definition.
  if (!existing) {
    const created = await ensureMaterializedWorkspace(owner, credentials, appId);
    return {
      commit: created.lastSyncedCommit!,
      mergedPaths: [],
      conflictFiles: [],
      hasConflicts: false,
    };
  }

  const ws = workspaceSchema.parse(await runtime.request(`/v1/workspaces/${existing.workspaceId}`));

  const live = await readLiveApplicationSnapshot(owner.domainId, appId, credentials, { ownedOnly: true });

  const liveFingerprint = computeLiveFingerprint(live.snapshot);

  const [baseFiles, oursFiles] = await Promise.all([
    existing.lastSyncedCommit
      ? readWorkspaceFiles(runtime, existing.workspaceId, existing.lastSyncedCommit)
      : Promise.resolve<WorkspaceFile[]>([]),
    readWorkspaceFiles(runtime, existing.workspaceId, ws.headCommit),
  ]);
  const theirsFiles = serializeApplicationSource(live.snapshot);

  const merged = threeWayMergeFiles(baseFiles, oursFiles, theirsFiles);
  const message = merged.hasConflicts
    ? `Sync current platform definition with ${merged.conflictFiles.length} conflict(s)`
    : "Sync current definition from platform";

  await assertConfirmedDiscard(runtime, existing.workspaceId, credentials.locale, confirmedDiscard);
  const saved = z.object({ commit: workspaceCommitSchema, baselineCommit: workspaceCommitSchema }).parse(
    await rethrowWorkspaceBusy(credentials.locale, "busySync", () =>
      runtime.request(`/v1/workspaces/${existing.workspaceId}/import`, "POST", {
        files: merged.files,
        baseline: theirsFiles,
        message,
      })),
  );

  await appBuilderProjectStore.markSynced(owner.domainId, appId, liveFingerprint, saved.baselineCommit, false);
  return {
    commit: saved.commit,
    mergedPaths: merged.mergedPaths,
    conflictFiles: merged.conflictFiles,
    hasConflicts: merged.hasConflicts,
  };
}

export function assertNoForeignResourceOwnership(
  appId: string,
  panelOwners: ReadonlyMap<string, string>,
  projectionOwners: ReadonlyMap<string, string>,
  locale?: string,
): void {
  for (const [panelId, ownerAppId] of panelOwners) {
    if (ownerAppId !== appId) {
      const params = { id: panelId, ownerAppId };
      throw new HttpError(
        409,
        tForLocale(locale, "panels.appBuilder.panelOwnedByAnotherApp", params),
        "RESOURCE_OWNED_BY_ANOTHER_APP",
        { kind: "panel", id: panelId, ownerAppId },
        { localized: true, params },
      );
    }
  }
  for (const [projectionId, ownerAppId] of projectionOwners) {
    if (ownerAppId !== appId) {
      const params = { id: projectionId, ownerAppId };
      throw new HttpError(
        409,
        tForLocale(locale, "panels.appBuilder.projectionOwnedByAnotherApp", params),
        "RESOURCE_OWNED_BY_ANOTHER_APP",
        { kind: "projection", id: projectionId, ownerAppId },
        { localized: true, params },
      );
    }
  }
}

async function validateCommitPanelAssetReferences(
  domainId: string,
  manifest: ApplicationSourceManifest,
  ownedPanels: readonly { id: string; input: ProductPanelInput }[],
  assets: readonly ApplicationAssetRecord[],
  locale?: string,
): Promise<void> {
  const ownedMap = new Map(ownedPanels.map(panel => [panel.id, panel.input]));
  const visited = new Set<string>();
  const targets: PanelAssetCheckTarget[] = [];
  let frontier = applicationDirectPanelIds(manifest);

  while (frontier.length > 0) {
    const batch = frontier.filter(id => !visited.has(id));
    if (!batch.length) break;
    for (const id of batch) visited.add(id);

    const externalIds = batch.filter(id => !ownedMap.has(id));
    const externalRows = externalIds.length ? await findCurrentProducts(domainId, "panel", externalIds) : new Map();
    const next: string[] = [];

    for (const panelId of batch) {
      const owned = ownedMap.get(panelId);
      if (owned) {
        targets.push({
          fileLabelHtml: `${PANELS_SOURCE_DIR}/${panelId}/panel.html`,
          fileLabelStyle: `${PANELS_SOURCE_DIR}/${panelId}/panel.css`,
          html: owned.content.html,
          ...(owned.content.style !== undefined && { style: owned.content.style }),
        });
        for (const childId of panelDirectReferences(owned).panelIds) {
          if (!visited.has(childId)) next.push(childId);
        }
        continue;
      }
      const row = externalRows.get(panelId);
      if (!row) continue;
      const parsedPanel = (row.domainId === null ? builtinProductPanelInputSchema : productPanelInputSchema)
        .parse(storedPanelAuthoringDefinition(row.definition));
      targets.push({
        fileLabelHtml: `panel '${panelId}' (panel.html)`,
        fileLabelStyle: `panel '${panelId}' (panel.css)`,
        html: parsedPanel.content.html,
        ...(parsedPanel.content.style !== undefined && { style: parsedPanel.content.style }),
      });
      for (const childId of panelDirectReferences(parsedPanel).panelIds) {
        if (!visited.has(childId)) next.push(childId);
      }
    }
    frontier = next;
  }

  assertPanelAssetReferencesExist(targets, new Set(assets.map(asset => asset.path)), locale);
}

type EntryOpeningAccess = z.infer<typeof initialEntryOpeningResultSchema>;
type BuilderPublication = { appId: string; releaseId: string; commit: string; openingAccess?: EntryOpeningAccess };

async function applyPanelSourceToPlatform(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  commit: string,
  isPublished: boolean,
  manifest: ApplicationSourceManifest,
  panels: Array<{ id: string; input: ProductPanelInput }>,
  projections: Array<{ id: string; input: ProductProjectionInput }>,
  assets: readonly ApplicationAssetRecord[],
  overrides?: { name?: string; icon?: string; initialOpenEntryIds?: string[] },
  draftOwnership?: { draftOwnerUserId: string; draftCoauthorIds: string[] },
): Promise<BuilderPublication> {
  const { initialOpenEntryIds: manifestOpenEntries, ...definition } = manifest;
  const initialOpenEntryIds = isPublished ? null : (overrides?.initialOpenEntryIds ?? manifestOpenEntries);
  if (initialOpenEntryIds === undefined) {
    throw new HttpError(
      400,
      tForLocale(credentials.locale, "panels.appBuilder.entryOpeningRequired"),
      "APPLICATION_ENTRY_OPENING_REQUIRED",
      undefined,
      { localized: true },
    );
  }
  const java = applicationCatalogueClient(credentials);
  const effectiveDeclaration = {
    ...manifest.declaration,
    ...(overrides?.name ? { names: defaultLocalizedMap(overrides.name.trim()) } : {}),
    ...(overrides?.icon ? { icon: overrides.icon } : {}),
  };

  const registration = {
    ...definition, declaration: effectiveDeclaration,
    ...(initialOpenEntryIds !== null && { initialOpenEntryIds }),
  };
  await verifyApplicationComponentDependencies(owner, credentials, {
    application: manifest,
    panels,
    projections,
  });
  const prepared = await java.prepareSourcePublication(appId, registration, !isPublished, isPublished ? undefined : draftOwnership);
  const references = applicationPanelReferencesRequestSchema.parse(prepared.references);
  const { domainId } = owner;
  if (references.domainId !== domainId || references.applicationId !== appId) {
    throw new HttpError(502, "Prepared registration belongs to a different application or domain", "APPLICATION_REGISTRATION_MISMATCH");
  }
  const changes: { kind: CurrentProductKind; id: string }[] = [];
  const publication = await transaction(async client => {
    await lockProducts(client, owner);
    await validateCommitPanelAssetReferences(domainId, manifest, panels, assets, credentials.locale);

    // Prepare, validate, and collect all changed projections & panels before writing atomically to Java.
    const domainProjectionIds = projections.filter(p => !isBuiltinProductId(p.id)).map(p => p.id);
    const domainPanelIds = panels.filter(p => !isBuiltinProductId(p.id)).map(p => p.id);
    const [existingProjections, existingPanels] = await Promise.all([
      findCurrentProducts(domainId, "projection", domainProjectionIds),
      findCurrentProducts(domainId, "panel", domainPanelIds),
    ]);

    const foreignPanels = new Map<string, string>();
    const foreignProjections = new Map<string, string>();
    for (const [id, existing] of existingPanels) {
      if (existing.ownerAppId && existing.ownerAppId !== appId) {
        foreignPanels.set(id, existing.ownerAppId);
      } else if (!existing.ownerAppId) {
        const params = { id };
        throw new HttpError(
          409,
          tForLocale(credentials.locale, "panels.appBuilder.panelNotOwnedByApp", params),
          "RESOURCE_NOT_OWNED_BY_APP",
          { kind: "panel", id },
          { localized: true, params },
        );
      }
    }
    for (const [id, existing] of existingProjections) {
      if (existing.ownerAppId && existing.ownerAppId !== appId) {
        foreignProjections.set(id, existing.ownerAppId);
      } else if (!existing.ownerAppId) {
        const params = { id };
        throw new HttpError(
          409,
          tForLocale(credentials.locale, "panels.appBuilder.projectionNotOwnedByApp", params),
          "RESOURCE_NOT_OWNED_BY_APP",
          { kind: "projection", id },
          { localized: true, params },
        );
      }
    }
    assertNoForeignResourceOwnership(appId, foreignPanels, foreignProjections, credentials.locale);

    const pendingProjections = new Map<string, ProductProjectionInput>();
    const pendingPanels = new Map<string, ProductPanelInput>();
    const batchItems: ProductStorageBatchUpsertItem[] = [];

    for (const { id, input } of projections) {
      if (isBuiltinProductId(id)) continue;
      const existing = existingProjections.get(id);
      if (existing && filesAreCanonicalEqual(existing.definition, input)) continue;
      domainProductIdSchema.parse(id);
      if (existing) {
        await requireObject({ ...currentDefinition("projection", existing, domainId), verb: "EDIT" }, credentials);
      } else {
        await requireObject({ save: "PROJECTION" }, credentials);
      }
      let effectiveInput: ProductProjectionInput;
      if (existing && existing.definition.componentId === METRIC_CHART_COMPONENT) {
        const existingDef = existing.definition as Record<string, unknown>;
        const inputRec = input as unknown as Record<string, unknown>;
        if (
          inputRec.componentId !== METRIC_CHART_COMPONENT ||
          !filesAreCanonicalEqual(existingDef.data, inputRec.data) ||
          existingDef.metricId !== inputRec.metricId
        ) {
          throw new HttpError(
            400,
            tForLocale(credentials.locale, "panels.appBuilder.chartSourceImmutable", { id }),
            "CHART_SOURCE_IMMUTABLE",
            { id },
            { localized: true, params: { id } },
          );
        }
        const current = chartProjectionSchema.parse(currentProductRecord(existing, true));
        const {
          id: _id, domainId: _domainId, ownerId: _ownerId, revision: _revision, editable: _editable,
          createdAt: _createdAt, updatedAt: _updatedAt, ...definition
        } = current;
        effectiveInput = {
          ...definition,
          name: input.name,
          description: input.description,
          visibility: input.visibility,
        };
      } else {
        requireOrdinaryProjection(input);
        effectiveInput = input;
      }
      await validateProjectionForSave(client, owner, credentials, id, effectiveInput);
      pendingProjections.set(id, effectiveInput);
      batchItems.push({
        kind: "PROJECTION",
        id,
        ownerId: owner.userId,
        ownerAppId: appId,
        name: effectiveInput.name ?? "",
        status: "ACTIVE",
        expectedRevision: existing?.revision ?? 0,
        definition: effectiveInput as unknown as Record<string, unknown>,
        references: extractProjectionReferenceEdges(effectiveInput),
        ...(existing ? {} : { firstPublication: { access: "private", policyId: null } }),
        enforceUserAuthorization: true,
      });
      changes.push({ kind: "projection", id });
    }

    for (const { id, input } of panels) {
      if (isBuiltinProductId(id)) continue;
      const existing = existingPanels.get(id);
      if (existing && filesAreCanonicalEqual(existing.definition, input)) continue;
      domainProductIdSchema.parse(id);
      if (existing) {
        await requireObject({ ...currentDefinition("panel", existing, domainId), verb: "EDIT" }, credentials);
      } else {
        await requireObject({ save: "PANEL" }, credentials);
      }
      pendingPanels.set(id, input);
      batchItems.push({
        kind: "PANEL",
        id,
        ownerId: owner.userId,
        ownerAppId: appId,
        name: input.name ?? "",
        status: "ACTIVE",
        expectedRevision: existing?.revision ?? 0,
        definition: input as unknown as Record<string, unknown>,
        references: extractPanelReferenceEdges(input),
        ...(existing ? {} : { firstPublication: { access: "private", policyId: null } }),
        enforceUserAuthorization: true,
      });
      changes.push({ kind: "panel", id });
    }

    const pendingOverrides = { panels: pendingPanels, projections: pendingProjections };
    for (const [id, input] of pendingProjections) {
      await validateCurrentProductReferences(owner, credentials, "projection", id, input, client, pendingOverrides);
    }
    for (const [id, input] of pendingPanels) {
      await validateCurrentProductReferences(owner, credentials, "panel", id, input, client, pendingOverrides);
    }

    if (batchItems.length > 0) {
      try {
        await batchUpsertStoredProducts({ domainId, items: batchItems, enforceUserAuthorization: true }, credentials);
      } catch (error) {
        const first = changes[0]!;
        translateStorageWriteConflict(error, first.kind, first.id);
      }
    }

    await applicationAssetsStore.replaceAll(domainId, appId, assets, client);
    // Java preflights its own constraints and supplies the exact references for Workbench to validate.
    // Java's normal callback uses a different connection and cannot read these pending writes.
    await validateApplicationPanelReferences({ ...references, registrant: credentials }, credentials.locale, client);
    const candidates = references.initialOpenEntries
      ? await readInitialEntryCandidates(domainId, references.initialOpenEntries, credentials.locale)
      : [];
    const openingAccess = await java.publishSource(appId, prepared, candidates);

    const freshLive = await readLiveApplicationSnapshot(domainId, appId, credentials, { ownedOnly: true, client });
    const freshFingerprint = computeLiveFingerprint(freshLive.snapshot);
    await appBuilderProjectStore.markSynced(domainId, appId, freshFingerprint, commit, true, client);
    const release = await appBuilderProjectStore.recordRelease({
      domainId, appId, commitId: commit, publishedBy: owner.userId,
    }, client);
    return { appId, releaseId: release.id, commit, ...(!isPublished && { openingAccess }) };
  });
  try {
    await publishCurrentProductChanges(domainId, changes);
  } catch (error) {
    logger.error(
      `Could not deliver committed application definition changes domainId=${domainId} appId=${appId}`,
      error instanceof Error ? error : new Error(String(error)),
    );
  }
  return publication;
}

/**
 * Publishes a committed revision of the application's source repository to the live platform:
 * the chosen commit, or the latest HEAD commit when none is chosen. Uncommitted working-tree
 * changes are never published, and active conversations do not block publishing.
 * Enforces:
 * - No unresolved 3-way merge conflict markers (`SOURCE_MERGE_CONFLICTS`).
 * - Server-side drift gate for published apps (`409 APPLICATION_SOURCE_DRIFT` with `driftItems`).
 * - Single-application resource ownership (`409 RESOURCE_OWNED_BY_ANOTHER_APP`).
 */
export async function publishApplicationBuilderSource(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  input: { commit?: string | null; name?: string; icon?: string; initialOpenEntryIds?: string[] },
): Promise<BuilderPublication> {
  if (credentials.headers?.[AGENT_EXECUTION_HEADER] !== undefined) {
    if (credentials.executionKind === "preview") {
      throw new HttpError(422, PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN);
    }
    throw new HttpError(403, "Application publication requires user confirmation", "FORBIDDEN");
  }
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { localWrite: true });
  if (!ctx.project) {
    throw new HttpError(409, "No source repository exists to publish", "SOURCE_NOT_MATERIALIZED");
  }
  const workspacePath = `/v1/workspaces/${ctx.project.workspaceId}`;
  const ws = workspaceSchema.parse(await ctx.runtime.request(workspacePath));

  // Enforce server-side drift gate BEFORE touching any live resource.
  if (ctx.published && ctx.live && ctx.project.lastSyncedFingerprint) {
    const liveFingerprint = computeLiveFingerprint(ctx.live.snapshot);
    const appLabel = localizedNameOf(
      ctx.live.snapshot.application.declaration.names,
      credentials.locale,
      appId,
    );
    const drift = diffFingerprints(ctx.project.lastSyncedFingerprint, liveFingerprint, {
      applicationLabel: appLabel,
      panelLabels: ctx.live.panelLabels,
      projectionLabels: ctx.live.projectionLabels,
    });
    if (drift.hasDrift) {
      throw new HttpError(
        409,
        "The live application definition changed outside App Builder; sync the current definition into source before publishing",
        "APPLICATION_SOURCE_DRIFT",
        { driftItems: drift.items },
      );
    }
  }

  const commit = input.commit ?? ws.headCommit;
  const exported = workspaceExportSchema.parse(await ctx.runtime.request(`${workspacePath}/export`, "POST", { commit }));
  const conflicted = detectConflictMarkers(exported.files);
  if (conflicted.length > 0) {
    throw new HttpError(
      409,
      `Resolve merge conflict markers before publishing: ${conflicted.join(", ")}`,
      "SOURCE_MERGE_CONFLICTS",
      { conflictFiles: conflicted },
    );
  }


  let parsed: ReturnType<typeof parseApplicationSource>;
  try {
    parsed = parseApplicationSource(exported.files, credentials.locale);
  } catch (error) {
    if (error instanceof z.ZodError) {
      throw new HttpError(
        400,
        tForLocale(credentials.locale, "panels.appBuilder.sourceInvalidSchema"),
        "APPLICATION_SOURCE_INVALID",
        undefined,
        { localized: true, technicalDetail: error.issues.map(issue => `${issue.path.join(".") || "/"}: ${issue.message}`).join("; ") },
      );
    }
    throw error;
  }
  if (parsed.kind !== "panel-app") {
    throw new HttpError(400, "This commit has no publishable application files", "COMMIT_NOT_PUBLISHABLE");
  }

  return applyPanelSourceToPlatform(
    owner,
    credentials,
    appId,
    commit,
    ctx.published,
    parsed.application,
    parsed.panels,
    parsed.projections,
    parsed.assets,
    {
      name: input.name,
      icon: input.icon,
      ...(input.initialOpenEntryIds !== undefined && { initialOpenEntryIds: input.initialOpenEntryIds }),
    },
    ctx.published ? undefined : {
      draftOwnerUserId: ctx.project.createdBy,
      draftCoauthorIds: ctx.project.coauthorIds,
    },
  );
}

/**
 * Publishes a source tree from outside the platform through the application's builder project: the tree becomes a new
 * commit of that project (created from the live application when missing) and the commit is published.
 */
export async function publishApplicationSourceFiles(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  files: WorkspaceFile[],
): Promise<BuilderPublication> {
  const project = await ensureMaterializedWorkspace(owner, credentials, appId);
  const { commit } = z.object({ commit: workspaceCommitSchema }).parse(
    await rethrowWorkspaceBusy(credentials.locale, "busyImport", () =>
      appRuntimeClient(owner, appId).request(`/v1/workspaces/${project.workspaceId}/import`, "POST", {
        files,
        message: "Import application source",
      })),
  );
  return publishApplicationBuilderSource(owner, credentials, appId, { commit });
}

/**
 * Rolls back a published panel application by re-publishing its commit through the same drift gate.
 */
export async function rollbackApplicationBuilderRelease(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  releaseId: string,
): Promise<BuilderPublication> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId);
  if (!ctx.published || !ctx.live || !ctx.project) {
    throw new HttpError(409, "Application has not been published", "APPLICATION_UNAVAILABLE");
  }
  const releases = await appBuilderProjectStore.listReleases(owner.domainId, appId);
  const target = releases.find(r => r.id === releaseId);
  if (!target) throw new HttpError(404, "Release not found", "NOT_FOUND");

  // For panel apps, rollback is simply re-publishing the target release's commit through the same drift-guarded pipeline.
  return publishApplicationBuilderSource(owner, credentials, appId, { commit: target.commitId });
}

export async function listApplicationBuilderReleases(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
): Promise<AppBuilderReleaseRow[]> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true });
  return readBuilderSourceReleases(owner.domainId, ctx);
}

export function readBuilderSourceReleases(domainId: string, ctx: AuthorizedProjectContext) {
  return appBuilderProjectStore.listReleases(domainId, ctx.appId);
}

export async function deletePublishedApplication(owner: AssistantOwner, credentials: AssistantCredentials, appId: string) {
  const catalogue = applicationCatalogueClient(credentials);
  const project = await appBuilderProjectStore.findByAppId(owner.domainId, appId);
  if (project) {
    await catalogue.requireLocalWrite(appId);
    await deleteBuilderWorkspace(owner, credentials, project, "busyDeleteApp");
    await deleteBuilderRecords(owner.domainId, appId);
  }
  // Last, so a failed removal leaves the application listed and its delete entry can retry.
  // Without a builder project only this call runs, and the catalogue checks edit permission itself.
  await catalogue.remove(appId);
}

/** Deletes an unpublished draft project (creator-only). */
export async function deleteApplicationBuilderDraft(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
): Promise<void> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId, { skipLiveRead: true });
  if (ctx.published || !ctx.project?.draftMeta) {
    throw new HttpError(409, "Use applications.delete to remove a published application", "APPLICATION_PUBLISHED");
  }
  await deleteBuilderWorkspace(owner, credentials, ctx.project, "busyDeleteDraft");
  await deleteBuilderRecords(owner.domainId, appId);
}

function runtimeResourceMissing(error: unknown): boolean {
  return error instanceof HttpError && error.status === 404 && error.code === "NOT_FOUND";
}

async function deleteBuilderWorkspace(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  project: AppBuilderProjectRow,
  reasonKey: "busyDeleteDraft" | "busyDeleteApp",
): Promise<void> {
  const runtime = appRuntimeClient(owner, project.appId);
  const resource = `/v1/workspaces/${project.workspaceId}`;
  try {
    await rethrowWorkspaceBusy(credentials.locale, reasonKey, () => runtime.request(resource, "DELETE"));
  } catch (error) {
    if (!runtimeResourceMissing(error)) throw error;
    // A retry can find the workspace already gone. DELETE can also return NOT_FOUND for a session.
    const workspaceExists = await runtime.request(resource).then(
      () => true,
      lookupError => {
        if (runtimeResourceMissing(lookupError)) return false;
        throw lookupError;
      },
    );
    if (workspaceExists) throw error;
  }
  const { assistantService } = await import("../assistant/service");
  await assistantService.deleteWorkspaceSessions(owner.domainId, project.workspaceId);
}

export async function deleteBuilderRecords(domainId: string, appId: string): Promise<void> {
  await transaction(async client => {
    await applicationAssetsStore.deleteAll(domainId, appId, client);
    await appBuilderProjectStore.deleteProject(domainId, appId, client);
  });
}

export function fileLanguageForPath(filePath: string): string {
  const extension = path.extname(filePath).slice(1).toLowerCase();
  const map: Readonly<Record<string, string>> = {
    html: "html", htm: "html", svg: "html", xml: "html",
    js: "javascript", mjs: "javascript", cjs: "javascript", ts: "javascript",
    json: "json", md: "markdown", css: "text", txt: "text", csv: "text", yml: "text", yaml: "text",
  };
  return Object.hasOwn(map, extension) ? map[extension]! : "";
}

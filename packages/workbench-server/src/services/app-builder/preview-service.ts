import { z } from "zod";
import {
  validateApplicationAssetBytes,
  validateApplicationAssetPath,
  type ApplicationAssetMime,
} from "@ontomato/contracts/application-assets";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type {
  AppCandidatePanelSource,
  CandidateProjectionDefinition,
  ProductPanelNestedReadRequest,
} from "@ontomato/contracts/panel-host";
import {
  isApplicationPanelUse,
  panelDefinitionContentSchema,
  type ApplicationEntryMenu,
  type ApplicationMenuEntry,
  type PanelDefinitionContent,
  type ProductPanelInput,
  type ProductProjectionInput,
} from "@ontomato/contracts/product-panels";
import { isDomainComponentId } from "@ontomato/contracts/product-record-id";
import { workspaceCommitSchema, workspaceExportSchema, type WorkspaceFile } from "@ontomato/contracts/workspaces";
import { resolveLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import type { AssistantOwner } from "../assistant/store";
import { applicationAssetsStore } from "../application-assets/store";
import { manifestFromApplicationAssets } from "../application-assets/validate";
import { readPanelDomainComponents } from "../product-panels/component-catalogue";
import { readCurrentPanelRecord, readCurrentProjectionRecord } from "../product-panels/current";
import { resolvePanelMemberPath } from "../product-panels/member-path";
import { authorizeBuilderProject, type BuilderPreviewEntry } from "./project-service";
import {
  parseApplicationSource,
  serializeApplicationSource,
  type ParsedApplicationSource,
} from "./source-codec";

export const appPreviewQuerySchema = z.object({
  ref: z.union([z.literal("working"), workspaceCommitSchema]).default("working"),
  entryId: z.string().min(1).optional(),
}).strict();

export type AppPreviewDescriptor =
  | {
      kind: "empty";
      appId: string;
      materialized: boolean;
      workspaceId: string | null;
      entries: BuilderPreviewEntry[];
      activeEntryId: null;
      previewContext: { kind: "preview" };
    }
  | {
      kind: "panel";
      appId: string;
      materialized: boolean;
      workspaceId: string | null;
      entries: BuilderPreviewEntry[];
      activeEntryId: string;
      candidate: AppCandidatePanelSource;
      /** Full candidate entry table, including entries hidden from the menu. */
      uses?: ApplicationMenuEntry[];
      /** Active entry as declared by the candidate application. */
      use?: ApplicationMenuEntry;
      /** Visible application menu derived from the candidate declaration (`inMenu` applied). */
      menu?: ApplicationEntryMenu;
      framePanelId?: string;
      theme?: import("@ontomato/contracts/panel-manifest").PanelThemeOverrides;
      /** Candidate frame panel to run around the active entry, when the candidate declares one. */
      frameCandidate?: AppCandidatePanelSource;
    };

interface LoadedPreviewSource {
  appId: string;
  materialized: boolean;
  workspaceId: string | null;
  ref: "working" | string;
  parsed: ParsedApplicationSource;
}

async function readAllWorkingFiles(
  runtime: ReturnType<typeof import("./project-service").appRuntimeClient>,
  workspaceId: string,
  ref: "working" | string,
): Promise<WorkspaceFile[]> {
  if (ref !== "working") {
    const exported = workspaceExportSchema.parse(
      await runtime.request(`/v1/workspaces/${workspaceId}/export`, "POST", { commit: ref }),
    );
    return exported.files;
  }
  const tree = z.object({ files: z.array(z.object({ path: z.string() })) }).parse(
    await runtime.request(`/v1/workspaces/${workspaceId}/tree`),
  );
  const files: WorkspaceFile[] = [];
  for (const entry of tree.files) {
    const bytes = await runtime.bytes(`/v1/workspaces/${workspaceId}/files/content?${new URLSearchParams({ path: entry.path })}`);
    files.push({ path: entry.path, encoding: "base64", content: bytes.toString("base64") });
  }
  return files;
}

async function loadPreviewSource(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  ref: "working" | string,
): Promise<LoadedPreviewSource> {
  const ctx = await authorizeBuilderProject(owner, credentials, appId);
  if (ctx.project) {
    const workspaceId = ctx.project.workspaceId;
    const files = await readAllWorkingFiles(ctx.runtime, workspaceId, ref);
    return {
      appId,
      materialized: true,
      workspaceId,
      ref,
      parsed: parseApplicationSource(files),
    };
  }

  // Unmaterialized published application: derive source in memory with zero writes (Standard §4.3).
  if (ctx.live) {
    const assets = await applicationAssetsStore.listAll(owner.domainId, appId);
    const files = serializeApplicationSource({ ...ctx.live.snapshot, assets });
    return {
      appId,
      materialized: false,
      workspaceId: null,
      ref: "working",
      parsed: parseApplicationSource(files),
    };
  }

  return {
    appId,
    materialized: false,
    workspaceId: null,
    ref: "working",
    parsed: { kind: "empty" },
  };
}

function selectPanelFromSource(
  source: LoadedPreviewSource,
  locale: string | undefined,
  requestedEntryId?: string,
): {
  entries: BuilderPreviewEntry[];
  activeEntryId: string;
  panel: PanelDefinitionContent;
  sourcePanels: Map<string, ProductPanelInput>;
  sourceProjections: Map<string, ProductProjectionInput>;
} | null {
  if (source.parsed.kind === "legacy-single-panel") {
    return {
      entries: [{ id: "preview", panelId: "preview", label: "Preview", path: "/" }],
      activeEntryId: "preview",
      panel: source.parsed.panel,
      sourcePanels: new Map(),
      sourceProjections: new Map(),
    };
  }
  if (source.parsed.kind !== "panel-app") return null;

  const sourcePanels = new Map(source.parsed.panels.map(p => [p.id, p.input]));
  const sourceProjections = new Map(source.parsed.projections.map(p => [p.id, p.input]));
  const loc = resolveLocale(locale);
  const entries: BuilderPreviewEntry[] = source.parsed.application.panelUses
    .filter(isApplicationPanelUse)
    .map(use => ({
      id: use.id,
      panelId: use.panelId,
      label: localizedApplicationText(use.names, loc)!,
      path: use.path,
    }));

  if (!entries.length) return null;
  const chosen = (requestedEntryId ? entries.find(e => e.id === requestedEntryId) : undefined)
    ?? entries[0]!;

  const localPanel = sourcePanels.get(chosen.panelId);
  if (!localPanel) {
    return null;
  }
  const panel = panelDefinitionContentSchema.parse({
    manifest: localPanel.manifest,
    content: localPanel.content,
  });
  return {
    entries,
    activeEntryId: chosen.id,
    panel,
    sourcePanels,
    sourceProjections,
  };
}

/** Packages workspace-owned projections into the candidate descriptor, resolving any referenced domain components. */
async function buildCandidateProjections(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  sourceProjections: ReadonlyMap<string, ProductProjectionInput>,
): Promise<Record<string, CandidateProjectionDefinition> | undefined> {
  if (!sourceProjections.size) return undefined;
  const componentRefs: Record<string, string> = {};
  for (const [id, input] of sourceProjections) {
    if (isDomainComponentId(input.componentId)) componentRefs[id] = input.componentId;
  }
  const domainComponents = Object.keys(componentRefs).length
    ? await readPanelDomainComponents({ domainId: owner.domainId, credentials }, componentRefs)
    : undefined;
  const bundled: Record<string, CandidateProjectionDefinition> = {};
  for (const id of [...sourceProjections.keys()].sort()) {
    const projection = sourceProjections.get(id)!;
    const domainComponent = isDomainComponentId(projection.componentId)
      ? domainComponents?.[projection.componentId]
      : undefined;
    bundled[id] = {
      projection,
      ...(domainComponent && { domainComponent }),
    };
  }
  return bundled;
}

function previewApplicationFacts(
  source: LoadedPreviewSource,
  activeEntryId: string,
): Pick<Extract<AppPreviewDescriptor, { kind: "panel" }>, "uses" | "use" | "menu" | "framePanelId" | "theme"> {
  if (source.parsed.kind !== "panel-app") return {};
  const { application } = source.parsed;
  const uses = application.panelUses as ApplicationMenuEntry[];
  const use = uses.find(entry => entry.id === activeEntryId)
    ?? uses.find(isApplicationPanelUse)
    ?? uses[0];
  const visible = uses.filter(entry => entry.inMenu !== false);
  const menu: ApplicationEntryMenu = {
    names: application.declaration.names,
    singleEntry: visible.length <= 1,
    groups: application.declaration.groups,
    panelUses: visible,
  };
  return {
    uses,
    ...(use ? { use } : {}),
    menu,
    ...(application.framePanelId ? { framePanelId: application.framePanelId } : {}),
    ...(application.theme ? { theme: application.theme } : {}),
  };
}

/** Builds one application-candidate panel bundle and proves external references under the reader's existing use access. */
async function buildApplicationPanelCandidate(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  source: LoadedPreviewSource,
  panel: PanelDefinitionContent,
  sourcePanels: ReadonlyMap<string, ProductPanelInput>,
  sourceProjections: ReadonlyMap<string, ProductProjectionInput>,
  applicationAssets: ReturnType<typeof manifestFromApplicationAssets>,
  entryId: string | undefined,
  componentDomainId: string | null,
): Promise<AppCandidatePanelSource> {
  const externalProjectionIds = new Set<string>();
  const externalPanelIds = new Set<string>();
  for (const { target } of Object.values(panel.manifest.members)) {
    if ("projectionId" in target && !sourceProjections.has(target.projectionId)) {
      externalProjectionIds.add(target.projectionId);
    }
    if ("panelId" in target && !sourcePanels.has(target.panelId)) {
      externalPanelIds.add(target.panelId);
    }
  }
  await Promise.all([
    ...[...externalProjectionIds].map(id => readCurrentProjectionRecord(owner, credentials, id)),
    ...[...externalPanelIds].map(id => readCurrentPanelRecord(owner, credentials, id)),
  ]);

  const [domainComponents, projections] = await Promise.all([
    readPanelDomainComponents({ domainId: componentDomainId, credentials }, panel.manifest.components),
    buildCandidateProjections(owner, credentials, sourceProjections),
  ]);

  return {
    kind: "app-candidate",
    app: { id: source.appId, ref: source.ref, ...(entryId ? { entryId } : {}) },
    panel,
    ...(projections && { projections }),
    ...(domainComponents && { domainComponents }),
    ...(Object.keys(applicationAssets).length > 0 && { applicationAssets }),
    previewContext: { kind: "preview" },
  };
}

/** Reads the frame declared by the candidate application, preferring its working-tree panel over the published record. */
async function buildApplicationFrameCandidate(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  source: LoadedPreviewSource,
  sourcePanels: ReadonlyMap<string, ProductPanelInput>,
  sourceProjections: ReadonlyMap<string, ProductProjectionInput>,
  applicationAssets: ReturnType<typeof manifestFromApplicationAssets>,
): Promise<AppCandidatePanelSource | undefined> {
  if (source.parsed.kind !== "panel-app") return undefined;
  const framePanelId = source.parsed.application.framePanelId;
  if (!framePanelId) return undefined;

  const localFrame = source.parsed.panels.find(panel => panel.id === framePanelId)?.input;
  let panel: PanelDefinitionContent;
  let componentDomainId: string | null = owner.domainId;
  if (localFrame) {
    panel = panelDefinitionContentSchema.parse({ manifest: localFrame.manifest, content: localFrame.content });
  } else {
    const liveFrame = await readCurrentPanelRecord(owner, credentials, framePanelId);
    panel = panelDefinitionContentSchema.parse({ manifest: liveFrame.manifest, content: liveFrame.content });
    componentDomainId = liveFrame.domainId;
  }
  return buildApplicationPanelCandidate(
    owner, credentials, source, panel, sourcePanels, sourceProjections, applicationAssets, undefined, componentDomainId,
  );
}

/**
 * Resolves the authoritative preview descriptor for an application (`AppPreview` host backend).
 * All authorization and source resolution is owned here by the application owner; the SDK component
 * never guesses identity, tokens, or workspace slots.
 */
export async function readApplicationPreviewDescriptor(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  query: { ref?: "working" | string; entryId?: string },
): Promise<AppPreviewDescriptor> {
  const ref = query.ref ?? "working";
  const source = await loadPreviewSource(owner, credentials, appId, ref);

  if (source.parsed.kind === "empty") {
    return {
      kind: "empty",
      appId,
      materialized: source.materialized,
      workspaceId: source.workspaceId,
      entries: [],
      activeEntryId: null,
      previewContext: { kind: "preview" },
    };
  }

  const applicationAssets = manifestFromApplicationAssets(source.parsed.assets);
  const selected = selectPanelFromSource(source, credentials.locale, query.entryId);
  if (!selected) {
    // Entry references a live panel (e.g. builtin or foreign-owned panel) not in local panels/.
    if (source.parsed.kind === "panel-app") {
      const loc = resolveLocale(credentials.locale);
      const entries: BuilderPreviewEntry[] = source.parsed.application.panelUses
        .filter(isApplicationPanelUse)
        .map(use => ({
          id: use.id,
          panelId: use.panelId,
          label: localizedApplicationText(use.names, loc)!,
          path: use.path,
        }));
      if (entries.length > 0) {
        const chosen = (query.entryId ? entries.find(e => e.id === query.entryId) : undefined) ?? entries[0]!;
        const livePanel = await readCurrentPanelRecord(owner, credentials, chosen.panelId);
        const panel = panelDefinitionContentSchema.parse({
          manifest: livePanel.manifest,
          content: livePanel.content,
        });
        const sourcePanels = new Map(source.parsed.panels.map(p => [p.id, p.input]));
        const sourceProjections = new Map(source.parsed.projections.map(p => [p.id, p.input]));
        const [candidate, frameCandidate] = await Promise.all([
          buildApplicationPanelCandidate(
            owner, credentials, source, panel, sourcePanels, sourceProjections, applicationAssets, chosen.id, livePanel.domainId,
          ),
          buildApplicationFrameCandidate(owner, credentials, source, sourcePanels, sourceProjections, applicationAssets),
        ]);
        return {
          kind: "panel",
          appId,
          materialized: source.materialized,
          workspaceId: source.workspaceId,
          entries,
          activeEntryId: chosen.id,
          candidate,
          ...previewApplicationFacts(source, chosen.id),
          ...(frameCandidate && { frameCandidate }),
        };
      }
    }
    return {
      kind: "empty",
      appId,
      materialized: source.materialized,
      workspaceId: source.workspaceId,
      entries: [],
      activeEntryId: null,
      previewContext: { kind: "preview" },
    };
  }

  const [candidate, frameCandidate] = await Promise.all([
    buildApplicationPanelCandidate(
      owner, credentials, source, selected.panel, selected.sourcePanels, selected.sourceProjections,
      applicationAssets, selected.activeEntryId, owner.domainId,
    ),
    buildApplicationFrameCandidate(
      owner, credentials, source, selected.sourcePanels, selected.sourceProjections, applicationAssets,
    ),
  ]);

  return {
    kind: "panel",
    appId,
    materialized: source.materialized,
    workspaceId: source.workspaceId,
    entries: selected.entries,
    activeEntryId: selected.activeEntryId,
    candidate,
    ...previewApplicationFacts(source, selected.activeEntryId),
    ...(frameCandidate && { frameCandidate }),
  };
}

/**
 * Reads validated binary bytes for an application preview's `assets/<path>` file under App Builder authorization.
 * Never opens formal application assets to unprivileged callers.
 */
export async function readApplicationPreviewAsset(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  ref: "working" | string,
  assetPath: string,
): Promise<{ bytes: Buffer; mime: ApplicationAssetMime; size: number }> {
  const checkedPath = validateApplicationAssetPath(assetPath);
  if (!checkedPath.ok) throw new HttpError(400, checkedPath.message, checkedPath.code, { path: assetPath });
  const ctx = await authorizeBuilderProject(owner, credentials, appId);
  let bytes: Buffer;
  if (ctx.project) {
    const params = new URLSearchParams({ path: checkedPath.path, ...(ref !== "working" && { commit: ref }) });
    bytes = await ctx.runtime.bytes(`/v1/workspaces/${ctx.project.workspaceId}/files/content?${params}`);
  } else if (ctx.live) {
    if (ref !== "working") throw new HttpError(404, "The application preview ref does not exist", "NOT_FOUND");
    const liveAssets = await applicationAssetsStore.listAll(owner.domainId, appId);
    const match = liveAssets.find(item => item.path === checkedPath.path);
    if (!match) throw new HttpError(404, `Application asset '${checkedPath.path}' not found`, "NOT_FOUND");
    bytes = match.bytes;
  } else {
    throw new HttpError(404, `Application asset '${checkedPath.path}' not found`, "NOT_FOUND");
  }
  const checked = validateApplicationAssetBytes(checkedPath.path, bytes);
  if (!checked.ok) throw new HttpError(400, checked.message, checked.code, { path: checkedPath.path });
  return { bytes, mime: checked.mime, size: checked.size };
}

/** Resolve candidate and live references through the same placement rules as a registered panel. */
export async function resolveApplicationPreviewPath(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  appId: string,
  query: { ref?: "working" | string; entryId?: string },
  memberPath: ProductPanelNestedReadRequest["memberPath"],
  options: { exactSource?: boolean } = {},
) {
  const source = await loadPreviewSource(owner, credentials, appId, query.ref ?? "working");
  if (options.exactSource && query.ref !== undefined && source.ref !== query.ref)
    throw new HttpError(404, "The application preview ref does not exist", "NOT_FOUND");
  const selected = selectPanelFromSource(source, credentials.locale, query.entryId);
  let activeEntryId = selected?.activeEntryId;
  let rootPanelId = source.parsed.kind === "panel-app"
    ? selected?.entries.find(entry => entry.id === activeEntryId)?.panelId ?? null
    : null;
  let rootPanel = selected?.panel;
  if (!rootPanel && source.parsed.kind === "panel-app") {
    const { panelUses: uses } = source.parsed.application;
    const panelEntries = uses.filter(isApplicationPanelUse);
    const chosen = panelEntries.find(use => use.id === query.entryId)
      ?? panelEntries[0];
    if (chosen) {
      activeEntryId = chosen.id;
      rootPanelId = chosen.panelId;
      if (!options.exactSource || query.entryId === undefined || query.entryId === activeEntryId)
        rootPanel = await readCurrentPanelRecord(owner, credentials, chosen.panelId);
    }
  }
  if (options.exactSource && query.entryId !== undefined && query.entryId !== activeEntryId)
    throw new HttpError(404, "The application preview entry does not exist", "NOT_FOUND");
  if (!rootPanel) throw new HttpError(404, "No previewable panel found for this application", "NOT_FOUND");

  const panels = source.parsed.kind === "panel-app" ? new Map(source.parsed.panels.map(p => [p.id, p.input])) : new Map<string, ProductPanelInput>();
  const projections = source.parsed.kind === "panel-app" ? new Map(source.parsed.projections.map(p => [p.id, p.input])) : new Map<string, ProductProjectionInput>();
  const now = new Date().toISOString();
  const placement = await resolvePanelMemberPath(owner, credentials, rootPanel, memberPath, undefined, undefined, undefined, ({ kind, id }) => {
    const input = (kind === "panel" ? panels : projections).get(id);
    return input && { ...input, id, domainId: owner.domainId, ownerId: owner.userId,
      revision: 1, createdAt: now, updatedAt: now, editable: true };
  });
  const entryApplication = {
    applicationId: source.appId,
    includePlatformAgentsInChat: source.parsed.kind === "panel-app"
      ? source.parsed.application.declaration.includePlatformAgentsInChat
      : undefined,
  };
  return {
    ...placement, entryApplication, previewContext: { kind: "preview" as const },
    appPreview: { id: source.appId, ref: source.ref, entryId: activeEntryId, workspaceId: source.workspaceId, rootPanelId },
  };
}

export async function resolveApplicationPreviewMember(...args: Parameters<typeof resolveApplicationPreviewPath>) {
  const placement = await resolveApplicationPreviewPath(...args);
  if (placement.kind !== "projection") {
    throw new HttpError(403, "The member path does not select a projection", "PANEL_MEMBER_FORBIDDEN");
  }
  return placement;
}

import { z } from "zod";
import {
  validateApplicationAssetBytes,
  validateApplicationAssetPath,
  type ApplicationAssetMime,
} from "@ontomato/contracts/application-assets";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type {
  AppCandidatePanelSource,
  ApplicationPreviewDescriptor,
  CandidateProjectionDefinition,
  ProductPanelNestedReadRequest,
} from "@ontomato/contracts/panel-host";
import {
  isApplicationPanelUse,
  panelDefinitionContentSchema,
  type ApplicationPanelUse,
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
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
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
  panelRole?: "entry" | "frame",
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
    app: {
      id: source.appId,
      ref: source.ref,
      ...(entryId ? { entryId } : {}),
      ...(panelRole ? { panel: panelRole } : {}),
    },
    panel,
    ...(projections && { projections }),
    ...(domainComponents && { domainComponents }),
    ...(Object.keys(applicationAssets).length > 0 && { applicationAssets }),
    previewContext: { kind: "preview" },
  };
}

/** Reads the frame resolved by Java's catalogue rules, preferring its working-tree panel over the published record. */
async function buildApplicationFrameCandidate(
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  source: LoadedPreviewSource,
  framePanelId: string,
  activeEntryId: string,
  sourcePanels: ReadonlyMap<string, ProductPanelInput>,
  sourceProjections: ReadonlyMap<string, ProductProjectionInput>,
  applicationAssets: ReturnType<typeof manifestFromApplicationAssets>,
): Promise<AppCandidatePanelSource> {
  const localFrame = source.parsed.kind === "panel-app"
    ? source.parsed.panels.find(panel => panel.id === framePanelId)?.input
    : undefined;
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
    owner, credentials, source, panel, sourcePanels, sourceProjections, applicationAssets,
    activeEntryId, componentDomainId, "frame",
  );
}

async function readCandidateEntryResolution(
  credentials: AssistantCredentials,
  source: LoadedPreviewSource & { parsed: Extract<ParsedApplicationSource, { kind: "panel-app" }> },
  entryId?: string,
) {
  return applicationCatalogueClient(credentials).candidateEntryResolution(
    source.appId,
    source.parsed.application,
    entryId,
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
): Promise<ApplicationPreviewDescriptor> {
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
  if (source.parsed.kind === "legacy-single-panel") {
    const selected = selectPanelFromSource(source, credentials.locale, query.entryId)!;
    const candidate = await buildApplicationPanelCandidate(
      owner, credentials, source, selected.panel, selected.sourcePanels, selected.sourceProjections,
      applicationAssets, selected.activeEntryId, owner.domainId,
    );
    return {
      kind: "panel",
      appId,
      materialized: source.materialized,
      workspaceId: source.workspaceId,
      entries: selected.entries,
      activeEntryId: selected.activeEntryId,
      candidate,
    };
  }

  const sourcePanels = new Map(source.parsed.panels.map(panel => [panel.id, panel.input]));
  const sourceProjections = new Map(source.parsed.projections.map(projection => [projection.id, projection.input]));
  const loc = resolveLocale(credentials.locale);
  const rawEntries = source.parsed.application.panelUses.filter(isApplicationPanelUse);
  if (!rawEntries.length) {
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

  const requested = query.entryId ? rawEntries.find(entry => entry.id === query.entryId) : undefined;
  const resolution = await readCandidateEntryResolution(credentials, {
    ...source,
    parsed: source.parsed,
  }, requested?.id);
  const use = resolution.use;
  if (!isApplicationPanelUse(use)) {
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
  const entries: BuilderPreviewEntry[] = resolution.uses.filter(isApplicationPanelUse).map(entry => ({
    id: entry.id,
    panelId: entry.panelId,
    label: localizedApplicationText(entry.names, loc)!,
    path: entry.path,
  }));

  const localPanel = sourcePanels.get(use.panelId);
  let panel: PanelDefinitionContent;
  let componentDomainId: string | null = owner.domainId;
  if (localPanel) {
    panel = panelDefinitionContentSchema.parse({ manifest: localPanel.manifest, content: localPanel.content });
  } else {
    const livePanel = await readCurrentPanelRecord(owner, credentials, use.panelId);
    panel = panelDefinitionContentSchema.parse({ manifest: livePanel.manifest, content: livePanel.content });
    componentDomainId = livePanel.domainId;
  }

  const framePanelId = resolution.framePanelId;
  const [candidate, frameCandidate] = await Promise.all([
    buildApplicationPanelCandidate(
      owner, credentials, source, panel, sourcePanels, sourceProjections, applicationAssets,
      use.id, componentDomainId,
    ),
    framePanelId
      ? buildApplicationFrameCandidate(
          owner, credentials, source, framePanelId, use.id, sourcePanels, sourceProjections, applicationAssets,
        )
      : Promise.resolve(undefined),
  ]);

  return {
    kind: "panel",
    appId,
    materialized: source.materialized,
    workspaceId: source.workspaceId,
    entries,
    activeEntryId: use.id,
    candidate,
    use,
    uses: resolution.uses,
    menu: resolution.menu,
    ...(framePanelId ? { framePanelId } : {}),
    ...(resolution.theme ? { theme: resolution.theme } : {}),
    ...(frameCandidate ? { frameCandidate } : {}),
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
  query: { ref?: "working" | string; entryId?: string; panel?: "entry" | "frame" },
  memberPath: ProductPanelNestedReadRequest["memberPath"],
  options: { exactSource?: boolean } = {},
) {
  const source = await loadPreviewSource(owner, credentials, appId, query.ref ?? "working");
  if (options.exactSource && query.ref !== undefined && source.ref !== query.ref)
    throw new HttpError(404, "The application preview ref does not exist", "NOT_FOUND");

  let activeEntryId: string | undefined;
  let rootPanelId: string | null = null;
  let rootPanel: PanelDefinitionContent | undefined;
  let entry: import("@ontomato/contracts/product-panels").ApplicationPanelUse | undefined;
  let sourcePanels = new Map<string, ProductPanelInput>();
  let sourceProjections = new Map<string, ProductProjectionInput>();
  const frameRoot = query.panel === "frame";

  if (source.parsed.kind === "legacy-single-panel") {
    const selected = selectPanelFromSource(source, credentials.locale, query.entryId);
    activeEntryId = selected?.activeEntryId;
    rootPanel = selected?.panel;
    rootPanelId = rootPanel ? "preview" : null;
  } else if (source.parsed.kind === "panel-app") {
    sourcePanels = new Map(source.parsed.panels.map(panel => [panel.id, panel.input]));
    sourceProjections = new Map(source.parsed.projections.map(projection => [projection.id, projection.input]));
    const panelEntries = source.parsed.application.panelUses.filter(isApplicationPanelUse);
    const requested = query.entryId ? panelEntries.find(item => item.id === query.entryId) : undefined;
    if (options.exactSource && query.entryId !== undefined && !requested)
      throw new HttpError(404, "The application preview entry does not exist", "NOT_FOUND");
    if (!panelEntries.length) throw new HttpError(404, "No previewable panel found for this application", "NOT_FOUND");
    const resolution = await readCandidateEntryResolution(credentials, { ...source, parsed: source.parsed }, requested?.id);
    if (!isApplicationPanelUse(resolution.use))
      throw new HttpError(404, "No previewable panel found for this application", "NOT_FOUND");
    entry = resolution.use;
    activeEntryId = entry.id;
    rootPanelId = frameRoot ? resolution.framePanelId ?? null : entry.panelId;
    if (!rootPanelId) throw new HttpError(404, "No previewable application frame found", "NOT_FOUND");
    const input = sourcePanels.get(rootPanelId);
    if (input) {
      rootPanel = panelDefinitionContentSchema.parse({ manifest: input.manifest, content: input.content });
    } else {
      const live = await readCurrentPanelRecord(owner, credentials, rootPanelId);
      rootPanel = panelDefinitionContentSchema.parse({ manifest: live.manifest, content: live.content });
    }
  }
  if (!rootPanel) throw new HttpError(404, "No previewable panel found for this application", "NOT_FOUND");

  const now = new Date().toISOString();
  const placement = await resolvePanelMemberPath(owner, credentials, rootPanel, memberPath, entry, undefined, undefined, ({ kind, id }) => {
    const input = (kind === "panel" ? sourcePanels : sourceProjections).get(id);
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
    ...placement,
    entry,
    frameRoot,
    entryApplication,
    previewContext: { kind: "preview" as const },
    appPreview: { id: source.appId, ref: source.ref, entryId: activeEntryId, workspaceId: source.workspaceId, rootPanelId },
  };
}

export type ApplicationPreviewMemberPlacement = Awaited<ReturnType<typeof resolveApplicationPreviewPath>> & {
  kind: "projection";
  entry?: ApplicationPanelUse;
  frameRoot?: boolean;
};

export async function resolveApplicationPreviewMember(
  ...args: Parameters<typeof resolveApplicationPreviewPath>
): Promise<ApplicationPreviewMemberPlacement> {
  const placement = await resolveApplicationPreviewPath(...args);
  if (placement.kind !== "projection") {
    throw new HttpError(403, "The member path does not select a projection", "PANEL_MEMBER_FORBIDDEN");
  }
  return placement as ApplicationPreviewMemberPlacement;
}

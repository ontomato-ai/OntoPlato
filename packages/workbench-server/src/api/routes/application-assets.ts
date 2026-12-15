import { sendAssetBytes } from "../utils/asset-bytes";
import { Router } from "express";
import { z } from "zod";
import {
  applicationAssetDigestSchema,
  applicationAssetManifestResponseSchema,
  applicationAssetPathSchema,
} from "@ontomato/contracts/application-assets";
import { productPanelNestedReadRequestSchema } from "@ontomato/contracts/panel-host";
import { productCurrentIdParamsSchema } from "@ontomato/contracts/product-record-id";
import { workspaceCommitSchema, workspaceIdSchema } from "@ontomato/contracts/workspaces";
import { HttpError } from "../../utils/errors";
import { context, wrap } from "../utils/agent-host";
import { findCurrentProduct } from "../../infrastructure/product-current";
import { appBuilderProjectStore } from "../../services/app-builder/project-store";
import {
  panelReferencedAssetPaths,
  resolvePanelAssetContext,
} from "../../services/application-assets/panel-assets";
import { applicationAssetsStore } from "../../services/application-assets/store";
import { platformHomeStore } from "../../services/platform-home/store";
import { admitEntryViaJava } from "../../services/product-panels/java-panel-reads";
import { requireRegisteredPanelRoot, resolvePanelMemberPath } from "../../services/product-panels/member-path";
import { panelDefinition } from "../../services/product-panels/render-definitions";
import { readApplicationPreviewAsset } from "../../services/app-builder/preview-service";
import { readWorkspaceCandidateAsset } from "../../services/workspaces/panel-candidate";

const formalAssetQuerySchema = z.object({
  use: z.string().min(1).max(200),
  entryApp: productCurrentIdParamsSchema.shape.id.optional(),
  sourceKind: z.enum(["registered", "frame"]).optional(),
  memberPath: z.string().min(2).max(4096).optional(),
}).strict().superRefine((value, ctx) => {
  if (value.sourceKind !== undefined && value.memberPath === undefined) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["memberPath"],
      message: "memberPath is required when sourceKind is provided",
    });
  }
});

const previewRefQuerySchema = z.object({
  ref: z.union([z.literal("working"), workspaceCommitSchema]).default("working"),
}).strict();

const formalAssetParamsSchema = z.object({
  appId: productCurrentIdParamsSchema.shape.id,
  digest: applicationAssetDigestSchema,
  0: applicationAssetPathSchema,
});

const previewAppAssetParamsSchema = z.object({
  appId: productCurrentIdParamsSchema.shape.id,
  0: applicationAssetPathSchema,
});

const previewWorkspaceAssetParamsSchema = z.object({
  workspaceId: workspaceIdSchema,
  0: applicationAssetPathSchema,
});

async function requireAdmittedApplicationEntry(
  applicationId: string,
  useId: string,
  credentials: ReturnType<typeof context>["credentials"],
  panelId?: string,
) {
  const decision = await admitEntryViaJava(
    { applicationId, useId, ...(panelId !== undefined && { panelId }) },
    credentials,
  );
  if (decision.status === "ready") return decision.viewer;
  if (decision.status === "forbidden") {
    throw new HttpError(403, decision.reason ?? "Application entry access denied", decision.code ?? "FORBIDDEN");
  }
  if (decision.status === "empty") {
    throw new HttpError(404, decision.reason ?? "Application entry not found", decision.code ?? "NOT_FOUND");
  }
  throw new HttpError(502, decision.reason ?? "Failed to admit application entry", decision.code ?? "PANEL_READ_OWNER_ERROR");
}

function parseNestedMemberPath(raw: string) {
  let parsedJson: unknown;
  try {
    parsedJson = JSON.parse(raw);
  } catch {
    throw new HttpError(400, "Invalid memberPath JSON", "INVALID_REQUEST");
  }
  const checked = productPanelNestedReadRequestSchema.shape.memberPath.safeParse(parsedJson);
  if (!checked.success) {
    throw new HttpError(400, checked.error.issues[0]?.message ?? "Invalid memberPath", "INVALID_REQUEST");
  }
  return checked.data;
}

async function resolveAdmittedNestedPanel(
  owner: ReturnType<typeof context>["owner"],
  credentials: ReturnType<typeof context>["credentials"],
  hostingAppId: string,
  useId: string,
  sourceKind: "registered" | "frame",
  memberPathJson: string,
) {
  const memberPath = parseNestedMemberPath(memberPathJson);
  const { panel, entry } = await requireRegisteredPanelRoot(
    owner,
    credentials,
    { kind: sourceKind, applicationId: hostingAppId, useId },
    { admitEntry: true },
  );
  const resolved = await resolvePanelMemberPath(owner, credentials, panel, memberPath, entry);
  if (resolved.kind !== "panel") {
    throw new HttpError(404, "The member path does not select a panel", "PANEL_MEMBER_UNAVAILABLE");
  }
  const useOwningApplication = hostingAppId === "home"
    || resolved.trail.some(step => "fromState" in step.member.target);
  return { panel: resolved.panel, useOwningApplication };
}

async function requireCrossHostPanelAssetAuthorization(
  domainId: string,
  panel: { id: string; content: { html: string; style?: string } },
  targetAppId: string,
  assetPath?: string,
) {
  const owners = await appBuilderProjectStore.findResourceOwners(domainId, "panel", [panel.id]);
  if (owners.get(panel.id) !== targetAppId) {
    throw new HttpError(404, "Application asset not found", "NOT_FOUND");
  }
  if (assetPath !== undefined && !panelReferencedAssetPaths(panel.content).has(assetPath)) {
    throw new HttpError(404, "Application asset not found", "NOT_FOUND");
  }
}

export const applicationAssetsRouter = Router();

/** Application Builder preview asset bytes (author authorization only; never opens formal assets). */
applicationAssetsRouter.get("/preview/app/:appId/*", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { appId, 0: assetPath } = previewAppAssetParamsSchema.parse(req.params);
  const { ref } = previewRefQuerySchema.parse(req.query);
  const asset = await readApplicationPreviewAsset(owner, credentials, appId, ref, assetPath);
  sendAssetBytes(res, asset);
}));

/** Workspace single-panel candidate preview asset bytes (author authorization only). */
applicationAssetsRouter.get("/preview/workspace/:workspaceId/*", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { workspaceId, 0: assetPath } = previewWorkspaceAssetParamsSchema.parse(req.params);
  const { ref } = previewRefQuerySchema.parse(req.query);
  const asset = await readWorkspaceCandidateAsset(owner, credentials, { id: workspaceId, ref }, assetPath);
  sendAssetBytes(res, asset);
}));

/** Current published asset manifest for an admitted application entry (or verified personal home / nested mount). */
applicationAssetsRouter.get("/:appId", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const appId = productCurrentIdParamsSchema.shape.id.parse(req.params.appId);
  const { use, entryApp, sourceKind, memberPath } = formalAssetQuerySchema.parse(req.query);
  const hostingAppId = entryApp ?? appId;

  if (memberPath !== undefined) {
    const { panel, useOwningApplication } = await resolveAdmittedNestedPanel(
      owner, credentials, hostingAppId, use, sourceKind ?? "registered", memberPath,
    );
    const resolved = await resolvePanelAssetContext(owner.domainId, hostingAppId, panel, { useOwningApplication });
    if (entryApp !== undefined && entryApp !== appId && resolved?.assetApplicationId !== appId) {
      throw new HttpError(404, "Application asset not found", "NOT_FOUND");
    }
    res.set("Cache-Control", "no-store").json(
      applicationAssetManifestResponseSchema.parse({
        applicationId: resolved?.assetApplicationId ?? appId,
        assets: resolved?.applicationAssets ?? {},
      }),
    );
    return;
  }

  if (hostingAppId === "home" && use === "home") {
    const homePanelId = await platformHomeStore.homePanelId(owner);
    if (homePanelId === null) {
      if (entryApp !== undefined && entryApp !== appId) {
        throw new HttpError(404, "Application asset not found", "NOT_FOUND");
      }
      const viewer = await requireAdmittedApplicationEntry("home", "home", credentials);
      const assets = await applicationAssetsStore.listManifest(viewer.domainId, "home");
      res.set("Cache-Control", "no-store").json(
        applicationAssetManifestResponseSchema.parse({ applicationId: "home", assets }),
      );
      return;
    }
    const viewer = await requireAdmittedApplicationEntry("home", "home", credentials, homePanelId);
    const row = await findCurrentProduct(viewer.domainId, "panel", homePanelId);
    if (!row) throw new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE");
    const panel = panelDefinition(row, false);
    const resolved = await resolvePanelAssetContext(viewer.domainId, "home", panel, { useOwningApplication: true });
    if (entryApp !== undefined && entryApp !== appId && resolved?.assetApplicationId !== appId) {
      throw new HttpError(404, "Application asset not found", "NOT_FOUND");
    }
    res.set("Cache-Control", "no-store").json(
      applicationAssetManifestResponseSchema.parse({
        applicationId: resolved?.assetApplicationId ?? appId,
        assets: resolved?.applicationAssets ?? {},
      }),
    );
    return;
  }

  if (entryApp !== undefined && entryApp !== appId) {
    throw new HttpError(404, "Application asset not found", "NOT_FOUND");
  }
  const viewer = await requireAdmittedApplicationEntry(appId, use, credentials);
  const assets = await applicationAssetsStore.listManifest(viewer.domainId, appId);
  res.set("Cache-Control", "no-store").json(
    applicationAssetManifestResponseSchema.parse({ applicationId: appId, assets }),
  );
}));

/** Current published asset bytes for an admitted application entry, bound to the current manifest digest. */
applicationAssetsRouter.get("/:appId/:digest/*", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { appId, digest, 0: assetPath } = formalAssetParamsSchema.parse(req.params);
  const { use, entryApp, sourceKind, memberPath } = formalAssetQuerySchema.parse(req.query);
  const hostingAppId = entryApp ?? appId;
  let domainId: string;

  if (memberPath !== undefined) {
    const { panel, useOwningApplication } = await resolveAdmittedNestedPanel(
      owner, credentials, hostingAppId, use, sourceKind ?? "registered", memberPath,
    );
    domainId = owner.domainId;
    if (hostingAppId !== appId) {
      if (!useOwningApplication) {
        throw new HttpError(404, "Application asset not found", "NOT_FOUND");
      }
      await requireCrossHostPanelAssetAuthorization(domainId, panel, appId, assetPath);
    }
  } else if (hostingAppId === "home" && use === "home") {
    const homePanelId = await platformHomeStore.homePanelId(owner);
    if (homePanelId === null) {
      if (hostingAppId !== appId) {
        throw new HttpError(404, "Application asset not found", "NOT_FOUND");
      }
      const viewer = await requireAdmittedApplicationEntry("home", "home", credentials);
      domainId = viewer.domainId;
    } else {
      const viewer = await requireAdmittedApplicationEntry("home", "home", credentials, homePanelId);
      domainId = viewer.domainId;
      if (hostingAppId !== appId) {
        const row = await findCurrentProduct(domainId, "panel", homePanelId);
        if (!row) throw new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE");
        await requireCrossHostPanelAssetAuthorization(domainId, panelDefinition(row, false), appId, assetPath);
      }
    }
  } else {
    if (hostingAppId !== appId) {
      throw new HttpError(404, "Application asset not found", "NOT_FOUND");
    }
    const viewer = await requireAdmittedApplicationEntry(appId, use, credentials);
    domainId = viewer.domainId;
  }

  const record = await applicationAssetsStore.findByDigestAndPath(domainId, appId, digest, assetPath);
  if (!record) throw new HttpError(404, "Application asset not found", "NOT_FOUND");
  sendAssetBytes(res, record);
}));

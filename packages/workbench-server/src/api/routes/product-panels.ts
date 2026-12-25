import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import { hasActivePresentationForRun, isLivePresentationEligibleRun } from "../../services/agent-host/presentation";
import { randomUUID } from "node:crypto";
import { createWriteStream } from "node:fs";
import { mkdir, unlink } from "node:fs/promises";
import path from "node:path";
import { Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import {
  cancelPanelOperationIntentRequestSchema, createPanelHumanOperationIntentRequestSchema, dispatchPanelHumanOperationIntentRequestSchema,
  inspectPanelOperationImpactRequestSchema, localPanelConfirmationRequestSchema, panelHumanOperationDispatchResponseSchema, panelHumanOperationIntentParamsSchema,
  panelOperationDescriptorResponseSchema, panelOperationRefSchema, panelQuestionDispatchResponseSchema, panelUseRefSchema,
  panelUnsettledGewuWritesResponseSchema, panelUploadRequestSchema, readPanelOperationRequestSchema, readPanelOperationResponseSchema,
  reconcilePanelOperationWriteRequestSchema, reconcilePanelOperationWriteResponseSchema, updatePanelOperationSettingsRequestSchema,
} from "@ontomato/contracts/panel-agent";
import { PANEL_UPLOADS_PATH, panelUploadAccepted, panelUploadExtensions, panelUploadResponseSchema, type PanelUploadDeclaration } from "@ontomato/contracts/panel-upload";
import { panelDownloadFileSchema } from "@ontomato/contracts/panel-download";
import { agentSessionRefSchema } from "@ontomato/contracts/agent-channel";
import { PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN } from "@ontomato/contracts/execution-context";
import {
  PANEL_MEMBER_RENDER_HEADER, PANEL_NESTED_READ_PATH, productPanelNestedReadRequestSchema, productPanelNestedReadResponseSchema,
} from "@ontomato/contracts/panel-host";
import {
  cancelHumanPanelOperation, cancelPendingAgentPageQuestion, claimPendingLocalConfirmation,
  dispatchHumanPanelOperation, dispatchPendingAgentPageQuestion, inspectPanelOperationImpact, listUnsettledPanelWrites, ownPanelSettings, prepareHumanPanelOperation,
  projectPanelOperationIntent, readPanelOperation, readPanelOperationDescriptor, reconcileUnsettledPanelWrite,
  registerPendingLocalConfirmation, stagePanelUpload,
} from "../../services/product-panels/operations";
import { panelOperationStore } from "../../services/product-panels/operation-store";
import { Router, type Request as ExpressRequest } from "express";
import multer from "multer";
import { declaredPanelUpload } from "../../services/product-panels/direct-operations";
import { panelUploadsTempDir } from "../../services/product-panels/upload-store";
import { z } from "zod";
import {
  APPLICATION_OPEN_PATH, applicationEntryResolutionQuerySchema,
  chartProjectionLookupResponseSchema, chartProjectionTemplateSchema, METRIC_CHART_COMPONENT,
  isApplicationPanelUse, isFrameConversationEntry, PLATFORM_CONVERSATION_PANEL_ID,
  PROJECTION_REUSE_PANEL_HEADER,
  productCurrentIdParamsSchema, productPanelGetQuerySchema, productPanelReadQuerySchema,
  type ProductPanel, type ProductPanelResponse, type ProductProjection, type ProductPanelReadQuery,
  registerChartProjectionRequestSchema, registerChartProjectionResponseSchema,
  registerProductPanelRequestSchema,
  registerProductProjectionRequestSchema, updateChartProjectionSourceRequestSchema,
} from "@ontomato/contracts/product-panels";
import { CHART_PROJECTION_SOURCES_PATH, chartProjectionSourceRead } from "@ontomato/contracts/panel-client-requests";
import { domainProductIdParamsSchema, domainProductIdSchema } from "@ontomato/contracts/product-record-id";
import { mountProductCatalog } from "./product-catalog";
import { mountPanelPersonalState } from "./panel-personal-state";
import { context, wrap } from "../utils/agent-host";
import { parseRegistration } from "../utils/registration";
import { getApiKeyFromRequest, getLocaleFromRequest, getTokenFromRequest } from "../../utils/request";
import { buildAttachmentContentDisposition } from "../utils/http";
import { readFirstPublicationOptions } from "../../services/product-governance/authorization";
import {
  readCurrentPanelRecord, readCurrentProjectionRecord, saveCurrentPanel, saveCurrentProjection,
} from "../../services/product-panels/current";
import { HttpError } from "../../utils/errors";
import { readBundledPanelProjections } from "../../services/product-panels/bundled-projections";
import { bundledPanelProjectionIds, renderDefinitionJson } from "../../services/product-panels/render-definitions";
import { resolveLocale, tForLocale } from "../../i18n";
import type { AuthenticatedRequest } from "../../utils/request-identity";
import { readPanelDomainComponents, validateProjectionComponent } from "../../services/product-panels/component-catalogue";
import { readNestedPanel, requireRegisteredPanelRoot } from "../../services/product-panels/member-path";
import { productDefinitionStreamRequestSchema, type ProductDefinitionStreamFrame } from "@ontomato/contracts/product-subscriptions";
import { authorizeDefinitionStream, requirePanelDefinitions, snapshotPanelDefinitions } from "../../services/product-panels/definition-stream";
import type { createChartProjectionService } from "../../services/product-panels/chart-sources";
import { readRegisteredPanelEntry } from "../../services/product-panels/application-use";
import { openApplicationDefinitions } from "../../services/product-panels/open-entry";
import { resolvePanelAssetContext } from "../../services/application-assets/panel-assets";
import { scanPanelContentAssetReferences, type ApplicationAssetManifest } from "@ontomato/contracts/application-assets";
import { platformHomeStore } from "../../services/platform-home/store";
import { admitEntryViaJava } from "../../services/product-panels/java-panel-reads";
import { panelConfirmation } from "../../services/product-panels/confirmation";
import { runForOwner } from "../../services/assistant/execution";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { runWithLogContext } from "../../logging/log-context";

type FrameRead = Extract<ProductPanelReadQuery, { source: "frame" }>;

function requireFrameForRead({ applicationId, useId }: FrameRead, caller: ReturnType<typeof context>, id: string) {
  return requireRegisteredPanelRoot(caller.owner, caller.credentials,
    { kind: "frame", applicationId, useId }, { expectedPanelId: id });
}

function renderProjectionFields(
  projection: ProductProjection,
  domainComponent: Awaited<ReturnType<typeof validateProjectionComponent>>,
) {
  const component = domainComponent === undefined ? "" : `,"domainComponent":${renderDefinitionJson(domainComponent)}`;
  return `"projection":${renderDefinitionJson(projection)}${component}`;
}

function renderPanelJson(
  panel: ProductPanel, projections: ProductPanelResponse["projections"],
  domainComponents: ProductPanelResponse["domainComponents"],
  applicationAssets?: ApplicationAssetManifest,
  assetApplicationId?: string,
) {
  const fields = [`"panel":${renderDefinitionJson(panel)}`];
  if (projections !== undefined) {
    const entries = Object.entries(projections).map(([id, entry]) => {
      const value = entry.status === "ready"
        ? `{"status":"ready",${renderProjectionFields(entry.projection, entry.domainComponent)}}`
        : JSON.stringify(entry);
      return `${JSON.stringify(id)}:${value}`;
    });
    fields.push(`"projections":{${entries.join(",")}}`);
  }
  if (domainComponents !== undefined) fields.push(`"domainComponents":${JSON.stringify(domainComponents)}`);
  if (applicationAssets !== undefined && Object.keys(applicationAssets).length > 0) {
    fields.push(`"applicationAssets":${JSON.stringify(applicationAssets)}`);
  }
  if (assetApplicationId !== undefined) {
    fields.push(`"assetApplicationId":${JSON.stringify(assetApplicationId)}`);
  }
  return `{${fields.join(",")}}`;
}

export const productPanelsRouter = Router();
mountProductCatalog(productPanelsRouter, "panel");
mountPanelPersonalState(productPanelsRouter);
productPanelsRouter.get("/preview/app/:appId", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { appPreviewQuerySchema, readApplicationPreviewDescriptor } = await import("../../services/app-builder/preview-service");
  const appId = productCurrentIdParamsSchema.shape.id.parse(req.params.appId);
  const preview = await readApplicationPreviewDescriptor(owner, credentials, appId, appPreviewQuerySchema.parse(req.query));
  res.set("Cache-Control", "no-store").json(preview);
}));
productPanelsRouter.post(PANEL_NESTED_READ_PATH.slice("/product-panels".length), wrap(async (req, res) => {
  res.set("Cache-Control", "no-store");
  const { owner, credentials } = context(req);
  const request = productPanelNestedReadRequestSchema.parse(req.body);
  res.json(productPanelNestedReadResponseSchema.parse(await readNestedPanel(owner, credentials, request, true)));
}));
export const productPanelOpeningRouter = Router();
productPanelOpeningRouter.get(APPLICATION_OPEN_PATH.slice("/product-panels".length), wrap(async (req, res) => {
  const ref = applicationEntryResolutionQuerySchema.parse(req.query);
  const credentials = { token: getTokenFromRequest(req), apiKey: getApiKeyFromRequest(req), locale: resolveLocale(getLocaleFromRequest(req)) };
  const { owner, entry, frame, content, projections, componentUsable } = await openApplicationDefinitions(ref, credentials);
  await runWithLogContext(owner, async () => {
    const render = async (root: typeof content) => {
      if (!root) return "null";
      const { panel, projectionIds, applicationAssets, assetApplicationId } = root;
      const [bundled, components] = await Promise.all([
        readBundledPanelProjections(owner, credentials, projectionIds, { records: projections, componentUsable }),
        readPanelDomainComponents({ domainId: panel.domainId, viewerDomainId: owner.domainId, credentials, componentUsable }, panel.manifest.components),
      ]);
      return renderPanelJson(panel, bundled, components, applicationAssets, assetApplicationId);
    };
    const [frameJson, contentJson] = await Promise.all([render(frame), render(content)]);
    res.set("Cache-Control", "no-store").type("json")
      .send(`${JSON.stringify(entry).slice(0, -1)},"frame":${frameJson},"content":${contentJson}}`);
  });
}));
productPanelsRouter.get("/:id/snapshot", wrap(async (req, res) => {
  res.set("Cache-Control", "no-store");
  const c = context(req), { id } = productCurrentIdParamsSchema.parse(req.params);
  const query = productPanelReadQuerySchema.parse(req.query);
  if ("source" in query) {
    const { panel } = await requireFrameForRead(query, c, id);
    res.json(await snapshotPanelDefinitions(c.owner, c.credentials, panel));
    return;
  }
  res.json(await requirePanelDefinitions(c.owner, c.credentials, id));
}));
productPanelsRouter.post("/definition-stream", wrap(async (req, res) => {
  const {owner,credentials}=context(req);
  const {targets}=productDefinitionStreamRequestSchema.parse(req.body);
  const {attach,snapshot}=await authorizeDefinitionStream(owner,credentials,targets);
  if(res.destroyed)return;
  const send=(frame:ProductDefinitionStreamFrame)=>res.write(`data: ${JSON.stringify(frame)}\n\n`);
  const stop=attach(send,()=>res.end());
  res.once('close',stop);
  res.set({'Content-Type':'text/event-stream','Cache-Control':'no-cache, no-transform','X-Accel-Buffering':'no'});
  res.flushHeaders();
  const definitions=await snapshot();
  if(!res.destroyed)send({kind:'snapshot',definitions});
}));
productPanelsRouter.get("/first-publication-options", wrap(async (req, res) => {
  const { credentials } = context(req);
  res.set("Cache-Control", "no-store").json(await readFirstPublicationOptions(credentials));
}));
productPanelsRouter.get("/:id", wrap(async (req, res) => {
  res.set("Cache-Control", "no-store");
  const c = context(req), { id } = productCurrentIdParamsSchema.parse(req.params);
  const query = productPanelGetQuerySchema.parse(req.query);
  const { owner, credentials } = c;
  const [panel, placement] = await Promise.all([
    "source" in query && query.source === "frame"
      ? requireFrameForRead(query, c, id).then(({ panel }) => panel)
      : readCurrentPanelRecord(owner, credentials, id, !("view" in query && query.view === "1")),
    "source" in query && query.source === "registered" ? readRegisteredPanelEntry(credentials, query, owner) : undefined,
  ]);
  const use = placement?.use;
  const frameConversation = use && isFrameConversationEntry(use) && id === PLATFORM_CONVERSATION_PANEL_ID;
  if (use && !frameConversation && (!isApplicationPanelUse(use) || use.panelId !== id))
    throw new HttpError(404, "This entry does not use the requested panel", "PANEL_ENTRY_UNAVAILABLE");
  const needsAssets = "source" in query && scanPanelContentAssetReferences(panel.content).all.length > 0;
  const resolveAssetsIfAdmitted = async () => {
    if (!("source" in query) || !needsAssets) return null;
    const isPersonalHome = query.source === "registered" && query.applicationId === "home" && query.useId === "home";
    const homePanelId = isPersonalHome ? await platformHomeStore.homePanelId(owner) : null;
    if (isPersonalHome && homePanelId !== panel.id) return null;
    const decision = await admitEntryViaJava(
      { applicationId: query.applicationId, useId: query.useId, ...(homePanelId !== null && { panelId: homePanelId }) },
      credentials,
    );
    if (decision.status !== "ready") return null;
    return resolvePanelAssetContext(owner.domainId, query.applicationId, panel, { useOwningApplication: isPersonalHome });
  };
  const [projections, domainComponents, assetContext] = await Promise.all([
    query.includeProjections === "1"
      ? readBundledPanelProjections(owner, credentials, bundledPanelProjectionIds(panel, use && isApplicationPanelUse(use) ? use.inputs : undefined)) : undefined,
    panel.manifest?.components ? readPanelDomainComponents({ domainId: panel.domainId, viewerDomainId: owner.domainId, credentials }, panel.manifest.components) : undefined,
    resolveAssetsIfAdmitted(),
  ]);
  const assetApplicationId = "source" in query && assetContext && assetContext.assetApplicationId !== query.applicationId
    ? assetContext.assetApplicationId
    : undefined;
  res.type("json").send(renderPanelJson(panel, projections, domainComponents, assetContext?.applicationAssets, assetApplicationId));
}));
productPanelsRouter.put(workbenchRoutePath(workbenchManagement.panelSave.routes.save, "/api/product-panels"), wrap(async (req, res) => {
  const c = context(req), { id } = domainProductIdParamsSchema.parse(req.params);
  const { revision, publicationAccess, ...input } = parseRegistration(registerProductPanelRequestSchema, req.body, `Panel '${id}'`);
  const panel = await saveCurrentPanel(c.owner, c.credentials, id, input, revision, publicationAccess);
  res.json({ panel });
}));
export const productProjectionsRouter = Router();
mountProductCatalog(productProjectionsRouter, "projection");
export function createChartProjectionsRouter(service: ReturnType<typeof createChartProjectionService>) {
  const router = Router();
  const collection = CHART_PROJECTION_SOURCES_PATH.slice("/product-projections".length);
  const template = chartProjectionSourceRead.template.slice("/product-projections".length);
  const projectionParams = z.object({ projectionId: productCurrentIdParamsSchema.shape.id }).strict();
  const savedTemplateSchema = chartProjectionTemplateSchema.pick({ chartFile: true });
  router.get(collection, wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const source = registerChartProjectionRequestSchema.parse(req.query);
    const projectionId = await service.lookup(owner, credentials, source);
    res.json(chartProjectionLookupResponseSchema.parse({ projectionId }));
  }));
  router.post(collection, wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const source = registerChartProjectionRequestSchema.parse(req.body);
    const projection = await service.register(owner, credentials, source);
    res.json(registerChartProjectionResponseSchema.parse({ projection }));
  }));
  router.get(template, wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const { projectionId } = projectionParams.parse(req.params);
    res.json(chartProjectionTemplateSchema.parse(await service.read(owner, credentials, projectionId)));
  }));
  router.put(template, wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const { projectionId } = projectionParams.parse(req.params);
    const { chartFile } = updateChartProjectionSourceRequestSchema.parse(req.body);
    res.json(savedTemplateSchema.parse(await service.edit(owner, credentials, projectionId, chartFile.content)));
  }));
  return router;
}

productProjectionsRouter.get("/first-publication-options", wrap(async (req, res) => {
  const { credentials } = context(req);
  res.set("Cache-Control", "no-store").json(await readFirstPublicationOptions(credentials));
}));
productProjectionsRouter.get("/:id", wrap(async (req, res) => {
  res.set("Cache-Control", "no-store");
  const c = context(req), { id } = productCurrentIdParamsSchema.parse(req.params);
  const rendering = req.header(PANEL_MEMBER_RENDER_HEADER) === "1";
  const projection = await readCurrentProjectionRecord(c.owner, c.credentials, id, !rendering);
  const domainComponent = rendering
    ? await validateProjectionComponent(id, projection, undefined, { domainId: projection.domainId, credentials: c.credentials })
    : undefined;
  res.type("json").send(`{${renderProjectionFields(projection, domainComponent)}}`);
}));
productProjectionsRouter.put(workbenchRoutePath(workbenchManagement.projectionSave.routes.save, "/api/product-projections"), wrap(async (req, res) => {
  const c = context(req), { id } = domainProductIdParamsSchema.parse(req.params);
  const branch = req.body?.componentId === METRIC_CHART_COMPONENT ? 1 : 0;
  const request = parseRegistration(registerProductProjectionRequestSchema, req.body, `Projection '${id}'`, branch);
  const solePanelId = domainProductIdSchema.optional().parse(req.header(PROJECTION_REUSE_PANEL_HEADER));
  const projection = await saveCurrentProjection(c.owner, c.credentials, id, request, solePanelId);
  res.json({ projection });
}));

export const panelOperationsRouter = Router();
function parseOperationQueryJson(value: unknown, label: string): unknown {
  if (typeof value !== "string") return value;
  try { return JSON.parse(value); }
  catch { throw new HttpError(400, `Invalid ${label} JSON`, "INVALID_REQUEST"); }
}

panelOperationsRouter.get("/panel-operations/descriptor", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { memberPath, source, ...scope } = req.query;
  const query = panelOperationRefSchema.parse({
    ...scope,
    ...(source !== undefined && { source: parseOperationQueryJson(source, "candidate source") }),
    memberPath: parseOperationQueryJson(memberPath, "member path"),
  });
  res.json(panelOperationDescriptorResponseSchema.parse(await readPanelOperationDescriptor(owner, credentials, query)));
}));
panelOperationsRouter.post("/panel-operations/read", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const input = readPanelOperationRequestSchema.parse(req.body);
  const result = await readPanelOperation(owner, credentials, input, { protocol: req.protocol, headers: req.headers });
  if (result.kind !== "file") {
    res.json(readPanelOperationResponseSchema.parse(result));
    return;
  }
  const { kind: _kind, ...data } = result;
  const file = panelDownloadFileSchema.safeParse(data);
  if (!file.success)
    throw new HttpError(502, `The operation returned an invalid file: ${file.error.issues[0]!.message}`, "PANEL_OPERATION_FILE_INVALID");
  const { bytes, mime, suggestedName } = file.data;
  const body = bytes instanceof Uint8Array ? Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    : Buffer.from(bytes instanceof Blob ? await bytes.arrayBuffer() : bytes);
  res.set({
    "Content-Type": mime,
    "Content-Disposition": buildAttachmentContentDisposition(suggestedName),
    "Cache-Control": "no-store",
  }).send(body);
}));

interface ResolvedUploadMultipart {
  readonly request: ReturnType<typeof panelUploadRequestSchema.parse>;
  readonly declared: PanelUploadDeclaration;
  fileCount: number;
  totalBytes: number;
}

const uploadMultipartState = new WeakMap<ExpressRequest, Promise<ResolvedUploadMultipart>>();

function parsePanelUploadMetadata(req: ExpressRequest) {
  let operation: unknown;
  try { operation = JSON.parse(String(req.body?.operation)); }
  catch { throw new HttpError(400, "The operation field must be JSON", "INVALID_REQUEST"); }
  let target: unknown;
  if (req.body?.target !== undefined && String(req.body.target).length > 0) {
    try { target = JSON.parse(String(req.body.target)); }
    catch { throw new HttpError(400, "The target field must be JSON", "INVALID_REQUEST"); }
  }
  const input = req.body?.input !== undefined && String(req.body.input).length > 0
    ? String(req.body.input)
    : undefined;
  return panelUploadRequestSchema.parse({
    operation,
    ...(input !== undefined && { input }),
    ...(target !== undefined && { target }),
  });
}

function resolveUploadMultipartState(req: ExpressRequest): Promise<ResolvedUploadMultipart> {
  let pending = uploadMultipartState.get(req);
  if (!pending) {
    pending = (async () => {
      const { owner, credentials } = context(req);
      if (credentials.executionKind === "preview") {
        throw new HttpError(422, PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN);
      }
      const parsed = parsePanelUploadMetadata(req);
      const declared = await declaredPanelUpload(owner, credentials, parsed.operation, parsed.input, parsed.target);
      return { request: parsed, declared, fileCount: 0, totalBytes: 0 };
    })();
    uploadMultipartState.set(req, pending);
  }
  return pending;
}

const stagedDiskStorage: multer.StorageEngine = {
  _handleFile(req, file, callback) {
    file.stream.pause();
    void (async () => {
      const { credentials } = context(req);
      const state = await resolveUploadMultipartState(req);
      const { declared } = state;
      state.fileCount += 1;
      const maxFiles = declared.maxFiles ?? 1;
      if (state.fileCount > maxFiles) {
        file.stream.resume();
        throw new HttpError(400, "Too many files for this operation", "UPLOAD_FILE_COUNT", { maxFiles });
      }
      if (!panelUploadAccepted(declared, file.originalname)) {
        file.stream.resume();
        const extensions = panelUploadExtensions(declared);
        throw new HttpError(
          400,
          tForLocale(credentials.locale, "panels.upload.typeUnsupported", { extensions: extensions.join(", ") }),
          "UPLOAD_TYPE_UNSUPPORTED",
          { extensions },
        );
      }
      const tmpDir = panelUploadsTempDir();
      await mkdir(tmpDir, { recursive: true, mode: 0o700 });
      const tempPath = path.join(tmpDir, `${randomUUID()}.part`);
      let fileBytes = 0;
      const counter = new Transform({
        transform(chunk: Buffer, _encoding, next) {
          fileBytes += chunk.length;
          state.totalBytes += chunk.length;
      if (declared.maxBytes !== undefined && state.totalBytes > declared.maxBytes) {
            next(new HttpError(
              413,
              tForLocale(credentials.locale, "panels.upload.tooLarge", { megabytes: declared.maxBytes / 1024 / 1024 }),
              "UPLOAD_TOO_LARGE",
              { maxBytes: declared.maxBytes },
            ));
            return;
          }
          next(null, chunk);
        },
      });
      const writer = createWriteStream(tempPath, { flags: "wx", mode: 0o600 });
      try {
        await pipeline(file.stream, counter, writer);
      } catch (error) {
        file.stream.resume();
        await unlink(tempPath).catch(() => undefined);
        throw error;
      }
      callback(null, { path: tempPath, size: fileBytes });
    })().catch((error: unknown) => {
      file.stream.resume();
      callback(error as Error);
    });
  },
  _removeFile(_req, file, callback) {
    if (file.path) {
      void unlink(file.path).catch(() => undefined).finally(() => callback(null));
    } else {
      callback(null);
    }
  },
};

const pickedFile = multer({
  storage: stagedDiskStorage,
  defParamCharset: "utf8",
  limits: { fields: 3 },
}).array("file", Number.MAX_SAFE_INTEGER);

panelOperationsRouter.post(PANEL_UPLOADS_PATH, wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  if (credentials.executionKind === "preview") {
    throw new HttpError(422, PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN);
  }
  await new Promise<void>((resolve, reject) => {
    pickedFile(req, res, error => {
      if (!error) return resolve();
      if (error instanceof multer.MulterError) {
        reject(new HttpError(400, error.message, "INVALID_REQUEST"));
        return;
      }
      reject(error);
    });
  });
  const uploadedFiles = (req.files as Express.Multer.File[] | undefined) ?? [];
  try {
    const resolved = await resolveUploadMultipartState(req);
    const picked = uploadedFiles.map(file => ({
      name: file.originalname,
      tempPath: file.path,
      size: file.size,
    }));
    res.json(panelUploadResponseSchema.parse(await stagePanelUpload(owner, credentials, resolved.request.operation, picked, {
      input: resolved.request.input,
      target: resolved.request.target,
      declared: resolved.declared,
    })));
  } catch (error) {
    await Promise.all(uploadedFiles.map(file => file.path ? unlink(file.path).catch(() => undefined) : Promise.resolve()));
    throw error;
  }
}));
panelOperationsRouter.post("/panel-operations/inspect-impact", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const input = inspectPanelOperationImpactRequestSchema.parse(req.body);
  res.json(await inspectPanelOperationImpact(owner, credentials, input));
}));
panelOperationsRouter.post("/panel-operations/intents", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const input = createPanelHumanOperationIntentRequestSchema.parse(req.body);
  res.json(await prepareHumanPanelOperation(owner, credentials, input, (req as AuthenticatedRequest).userName));
}));
panelOperationsRouter.get("/panel-operation-intents/:intentId", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { intentId } = panelHumanOperationIntentParamsSchema.parse(req.params);
  const scope = "source" in req.query
    ? dispatchPanelHumanOperationIntentRequestSchema.pick({ source: true }).required().parse({
      ...req.query, source: parseOperationQueryJson(req.query.source, "candidate source"),
    }).source
    : Object.keys(req.query).length ? panelUseRefSchema.parse(req.query) : undefined;
  res.json(await projectPanelOperationIntent(owner, intentId, scope, credentials));
}));
panelOperationsRouter.post("/panel-operations/intents/:intentId/dispatch", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { intentId } = panelHumanOperationIntentParamsSchema.parse(req.params);
  const { source, option } = dispatchPanelHumanOperationIntentRequestSchema.parse(req.body);
  res.set("Cache-Control", "no-store").json(panelHumanOperationDispatchResponseSchema.parse(
    await dispatchHumanPanelOperation(owner, credentials, intentId, source, option),
  ));
}));
panelOperationsRouter.post("/panel-operations/intents/:intentId/cancel", wrap(async (req, res) => {
  const { owner } = context(req);
  const { intentId } = panelHumanOperationIntentParamsSchema.parse(req.params);
  const reason = cancelPanelOperationIntentRequestSchema.parse(req.body);
  res.json(await cancelHumanPanelOperation(owner, intentId, reason));
}));
panelOperationsRouter.get("/panel-operations/unsettled-writes", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  res.set("Cache-Control", "no-store").json(panelUnsettledGewuWritesResponseSchema.parse(
    await listUnsettledPanelWrites(owner, credentials),
  ));
}));
panelOperationsRouter.post("/panel-operations/intents/:intentId/reconcile-write", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const { intentId } = panelHumanOperationIntentParamsSchema.parse(req.params);
  reconcilePanelOperationWriteRequestSchema.parse(req.body);
  res.set("Cache-Control", "no-store").json(reconcilePanelOperationWriteResponseSchema.parse(
    await reconcileUnsettledPanelWrite(owner, credentials, intentId),
  ));
}));
panelOperationsRouter.post("/panel-operations/questions/:questionId/dispatch", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const questionId = z.string().uuid().parse(req.params.questionId);
  res.set("Cache-Control", "no-store").json(panelQuestionDispatchResponseSchema.parse(
    await dispatchPendingAgentPageQuestion(owner, credentials, questionId),
  ));
}));
panelOperationsRouter.post("/panel-operations/questions/:questionId/cancel-if-pending", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const questionId = z.string().uuid().parse(req.params.questionId);
  const reason = cancelPanelOperationIntentRequestSchema.parse(req.body);
  res.json(await cancelPendingAgentPageQuestion(owner, credentials, questionId, reason));
}));
panelOperationsRouter.post("/panel-operations/local-confirmations", wrap(async (req, res) => {
  const { owner, credentials } = context(req);
  const input = localPanelConfirmationRequestSchema.parse(req.body);
  const run = await runForOwner(owner, input.agentRun.runId);
  if (!run.channel || run.status !== "running") throw new HttpError(409, "Execution is closed", "RUN_CLOSED");
  if (run.sessionId !== input.agentRun.sessionId) throw new HttpError(403, "Run session mismatch", "FORBIDDEN");
  const root = run.channel.userRecipient?.session;
  if (!root) {
    throw new HttpError(409, "Execution has no authenticated human session", "USER_SESSION_UNAVAILABLE");
  }
  const preview = run.channel.authority.executionKind === "preview";
  if (preview && (!isLivePresentationEligibleRun({
    host: "workbench", owner, sessionId: run.sessionId, channel: run.channel,
  }) || !hasActivePresentationForRun("workbench", owner, input.agentRun.runId))) {
    throw new HttpError(422, PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN);
  }
  const settings = await panelOperationStore.settings(owner, root);
  const autoMode = !preview && !input.requireConfirmation && !settings.confirmBeforeExecute;
  const intentId = randomUUID();
  const questionId = autoMode ? null : randomUUID();
  if (!autoMode && questionId) {
    const questionPrompt = await panelConfirmation(credentials, {
      operation: input.operationLabel,
      target: input.targetLabel,
      ...(input.impactSummary ? { impactSummary: input.impactSummary } : {}),
      executionUserId: null,
      initiatorName: (req as AuthenticatedRequest).userName ?? owner.userId,
    });
    await new RuntimeClient(owner.domainId, undefined, owner.userId).request("/v1/channel/user-questions", "POST", {
      source: { session: { providerId: run.channel.agent.providerId, sessionId: run.sessionId }, runId: input.agentRun.runId },
      ...questionPrompt,
    }, questionId);
    registerPendingLocalConfirmation(owner, questionId, intentId, root.sessionId);
  }
  res.json({ intentId, questionId, autoMode, label: input.operationLabel });
}));
panelOperationsRouter.post("/panel-operations/local-confirmations/:questionId/claim", wrap(async (req, res) => {
  const { owner } = context(req);
  const questionId = z.string().uuid().parse(req.params.questionId);
  res.json(claimPendingLocalConfirmation(owner, questionId));
}));
panelOperationsRouter.get("/panel-operation-settings/:providerId/:sessionId",wrap(async(req,res)=>{
  const c=context(req),root=agentSessionRefSchema.parse(req.params);
  await ownPanelSettings(c.owner,root);
  res.json(await panelOperationStore.settings(c.owner,root));
}));
panelOperationsRouter.put("/panel-operation-settings/:providerId/:sessionId",wrap(async(req,res)=>{
  const c=context(req),root=agentSessionRefSchema.parse(req.params);
  const input=updatePanelOperationSettingsRequestSchema.parse(req.body);
  await ownPanelSettings(c.owner,root);
  res.json(await panelOperationStore.setSettings(c.owner,root,input.confirmBeforeExecute));
}));

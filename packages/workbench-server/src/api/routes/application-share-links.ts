import { Router, type Request, type RequestHandler } from "express";
import { z } from "zod";
import {
  APPLICATION_SHARE_HEADER, applicationShareCreatedSchema, applicationShareReadPaths as paths,
  applicationSharedAssetSchema, applicationSharedPackageAssetSchema, applicationSharedPackageResolveSchema,
  applicationSharedPlatformPackageSchema, type ApplicationSharedPanel,
} from "@ontomato/contracts/application-share-links";
import {
  productPanelNestedReadRequestSchema, type ProductPanelReadSource,
} from "@ontomato/contracts/panel-host";
import { applicationEntryResolutionQuerySchema, type ProductPanel } from "@ontomato/contracts/product-panels";
import type { ApplicationAssetManifest } from "@ontomato/contracts/application-assets";
import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";
import { parseComponentReference } from "@ontomato/contracts/component-reference";
import { config } from "../../config/application";
import { resolveLocale } from "../../i18n";
import { applicationAssetsStore } from "../../services/application-assets/store";
import { panelReferencedAssetPaths } from "../../services/application-assets/panel-assets";
import { readDomainPackageAsset, resolveDomainPackages } from "../../services/component-packages/domain-read";
import { readComponentPackage } from "../../services/component-packages/store";
import { withPanelReadRegistration } from "../../services/product-panels/application-use";
import { readBundledPanelProjections } from "../../services/product-panels/bundled-projections";
import { readPanelDomainComponents } from "../../services/product-panels/component-catalogue";
import { openViaJava } from "../../services/product-panels/java-panel-reads";
import { PanelReadBatchCache, readNestedPanel } from "../../services/product-panels/member-path";
import { openApplicationDefinitions } from "../../services/product-panels/open-entry";
import { productGovernanceServiceHeaders } from "../../services/product-governance/service-authentication";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { backendPost, buildBackendHeaders } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { shareResponseHeaders } from "../../utils/share-response-headers";
import { getLocaleFromRequest } from "../../utils/request";
import { wrap } from "../utils/agent-host";
import { createProductPanelReadRouter } from "./product-panel-data";

const placementPolicy = { personalState: false, unrestrictedCandidates: false };

const accessSchema = z.object({
  applicationId: applicationShareCreatedSchema.shape.link.shape.applicationId,
  startAddress: applicationShareCreatedSchema.shape.link.shape.startAddress,
});
type ExternalAccess = z.infer<typeof accessSchema> & { credentials: AssistantCredentials };

function requireSharedSource(access: ExternalAccess, source: ProductPanelReadSource) {
  if ((source.kind !== "registered" && source.kind !== "frame") || source.applicationId !== access.applicationId) {
    throw new HttpError(403, "The source is outside the published shared application", "SHARED_SOURCE_FORBIDDEN");
  }
  return source;
}

function rejectOperationRead() {
  throw new HttpError(403, "Operations are unavailable on shared links", "SHARED_OPERATION_FORBIDDEN");
}

function openSharedDefinitions(access: ExternalAccess, query: z.infer<typeof applicationEntryResolutionQuerySchema>) {
  if ("applicationId" in query && query.applicationId !== access.applicationId)
    throw new HttpError(403, "The entry is outside the shared application", "SHARED_SOURCE_FORBIDDEN");
  return openApplicationDefinitions(query, access.credentials);
}

function referencedAssets(root: {
  panel: Pick<ProductPanel, "content">;
  applicationAssets?: ApplicationAssetManifest;
}) {
  const paths = panelReferencedAssetPaths(root.panel.content);
  return Object.fromEntries(Object.entries(root.applicationAssets ?? {}).filter(([path]) => paths.has(path)));
}

async function renderSharedRoot(
  opened: Awaited<ReturnType<typeof openApplicationDefinitions>>,
  root: NonNullable<Awaited<ReturnType<typeof openApplicationDefinitions>>["content"]>,
  credentials: AssistantCredentials,
) {
  const { owner, projections, componentUsable } = opened;
  const { panel, projectionIds, assetApplicationId } = root;
  const [bundled, components] = await Promise.all([
    readBundledPanelProjections(owner, credentials, projectionIds, { records: projections, componentUsable }),
    readPanelDomainComponents({ domainId: panel.domainId, viewerDomainId: owner.domainId, credentials, componentUsable }, panel.manifest.components),
  ]);
  return { panel, projections: bundled, domainComponents: components, applicationAssets: referencedAssets(root), assetApplicationId };
}

async function readSharedPanel(access: ExternalAccess, target: ApplicationSharedPanel) {
  const source = requireSharedSource(access, target.source);
  if (target.memberPath) {
    const ref = { applicationId: source.applicationId, useId: source.useId };
    const { entry, viewer } = await openViaJava(ref, [], access.credentials);
    const batch = new PanelReadBatchCache(viewer, access.credentials, async () => withPanelReadRegistration(entry), placementPolicy, true);
    const result = await readNestedPanel(viewer, access.credentials, { source, memberPath: target.memberPath }, true, batch);
    return { domainId: viewer.domainId, definition: { ...result, applicationAssets: referencedAssets(result) } };
  }
  const opened = await openSharedDefinitions(access, { applicationId: source.applicationId, useId: source.useId });
  const root = source.kind === "frame" ? opened.frame : opened.content;
  if (!root) throw new HttpError(404, "The shared panel is unavailable", "SHARED_PANEL_UNAVAILABLE");
  return { domainId: opened.owner.domainId, definition: await renderSharedRoot(opened, root, access.credentials) };
}

function requireComponent(
  definition: Awaited<ReturnType<typeof readSharedPanel>>["definition"],
  componentId: string,
  expectedSource: "domain-package" | "platform-package" = "domain-package",
) {
  const direct = Object.hasOwn(definition.domainComponents ?? {}, componentId);
  const projected = Object.values(definition.projections ?? {}).some(item =>
    item.status === "ready" && item.projection.componentId === componentId);
  const reference = parseComponentReference(componentId);
  if (reference.source !== expectedSource || !(direct || projected))
    throw new HttpError(403, "The component is outside the shared panel's dependencies", "SHARED_COMPONENT_FORBIDDEN");
  return reference;
}

async function admitExternalRequest(req: Request): Promise<ExternalAccess> {
  const token = req.header(APPLICATION_SHARE_HEADER);
  if (token === undefined) throw new HttpError(401, "The share link is unavailable", "SHARE_UNAVAILABLE");
  if (req.header("tk") !== undefined || req.header("x-api-key") !== undefined
      || Object.hasOwn(req.query, "tk") || Object.hasOwn(req.query, "apiKey")) {
    throw new HttpError(400, "Other credentials cannot accompany a share link", "SHARE_CREDENTIAL_CONFLICT");
  }
  if (req.header(EXECUTION_CONTEXT_HEADER) === previewExecutionContextHeader)
    throw new HttpError(422, "Preview execution cannot use shared links", "BUILD_TEST_UNSUPPORTED");
  const locale = resolveLocale(getLocaleFromRequest(req));
  const credentials = { locale, headers: { [APPLICATION_SHARE_HEADER]: token } };
  try {
    const reply = await backendPost("application-share-access", config.dataQuery.baseUrl + "/internal/share-links/access", {}, {
      headers: buildBackendHeaders(undefined, undefined, locale, undefined, {
        ...productGovernanceServiceHeaders(), ...credentials.headers,
      }),
      retries: 1,
    });
    return { ...accessSchema.parse(JSON.parse(reply.text)), credentials };
  } catch (error) {
    if (error instanceof HttpError && error.status === 429)
      throw new HttpError(429, "Share link request limit reached", "SHARE_RATE_LIMITED");
    if (error instanceof HttpError && error.status === 401)
      throw new HttpError(401, "The share link is unavailable", "SHARE_UNAVAILABLE");
    throw error;
  }
}

export function createApplicationShareRouter(parseBody: RequestHandler) {
  const router = Router();
  router.use((req, res, next) => {
    void admitExternalRequest(req).then(share => {
      res.locals.share = share;
      next();
    }, next);
  });
  router.use(parseBody);
  router.get(paths.open, wrap(async (req, res) => {
    const access: ExternalAccess = res.locals.share;
    const { address, ...query } = req.query;
    const requestedAddress = z.string().optional().parse(address);
    const defaultAddress = Object.keys(query).length === 0 ? access.startAddress : undefined;
    const startAddress = requestedAddress ?? defaultAddress;
    const ref = applicationEntryResolutionQuerySchema.parse(startAddress === undefined ? query
      : { ...query, path: startAddress.split("?")[0] });
    const opened = await openSharedDefinitions(access, ref);
    const { pageSkillContext: _pageSkillContext, ...entry } = opened.entry;
    const [frame, content] = await Promise.all([opened.frame, opened.content].map(root =>
      root ? renderSharedRoot(opened, root, access.credentials) : null));
    res.json({ ...entry, frame, content, ...(startAddress && { startAddress }) });
  }));
  router.post(paths.nested, wrap(async (req, res) => {
    const request = productPanelNestedReadRequestSchema.parse(req.body);
    const { definition } = await readSharedPanel(res.locals.share, request);
    res.json(definition);
  }));
  router.post(paths.asset, wrap(async (req, res) => {
    const input = applicationSharedAssetSchema.parse(req.body);
    const access: ExternalAccess = res.locals.share;
    const { domainId, definition } = await readSharedPanel(access, input.panel);
    if (definition.applicationAssets[input.path]?.digest !== input.digest)
      throw new HttpError(403, "The asset is outside the shared panel's dependencies", "SHARED_ASSET_FORBIDDEN");
    const file = await applicationAssetsStore.findByDigestAndPath(domainId,
      definition.assetApplicationId ?? access.applicationId, input.digest, input.path);
    if (!file) throw new HttpError(404, "The shared asset is unavailable", "SHARED_ASSET_UNAVAILABLE");
    res.set("X-Content-Type-Options", "nosniff").type(file.mime).send(file.bytes);
  }));
  router.post(paths.platformPackage, wrap(async (req, res) => {
    const { panel, name, componentIds } = applicationSharedPlatformPackageSchema.parse(req.body);
    const { definition } = await readSharedPanel(res.locals.share, panel);
    for (const id of componentIds) {
      const reference = requireComponent(definition, id, "platform-package");
      if (reference.packageRef !== name) {
        throw new HttpError(403, "The component is outside the shared panel's dependencies", "SHARED_COMPONENT_FORBIDDEN");
      }
    }
    const release = await readComponentPackage(name);
    if (!release) throw new HttpError(404, `Component package '${name}' is not installed`, "COMPONENT_PACKAGE_NOT_FOUND");
    res.json(release);
  }));
  router.post(paths.resolvePackage, wrap(async (req, res) => {
    const { panel, ...input } = applicationSharedPackageResolveSchema.parse(req.body);
    const access: ExternalAccess = res.locals.share;
    const { domainId, definition } = await readSharedPanel(access, panel);
    input.componentIds.forEach(id => requireComponent(definition, id, "domain-package"));
    res.json(await resolveDomainPackages(domainId, access.credentials, input));
  }));
  router.post(paths.packageAsset, wrap(async (req, res) => {
    const { panel, ...input } = applicationSharedPackageAssetSchema.parse(req.body);
    const access: ExternalAccess = res.locals.share;
    const { domainId, definition } = await readSharedPanel(access, panel);
    requireComponent(definition, input.componentId, "domain-package");
    const asset = await readDomainPackageAsset(domainId, access.credentials, input);
    res.set("X-Content-Type-Options", "nosniff").type(asset.mime).send(asset.bytes);
  }));
  router.use(createProductPanelReadRouter((_req, _res, next) => next(), (req) => {
    const access: ExternalAccess = req.res!.locals.share;
    return {
      credentials: access.credentials,
      cacheControl: shareResponseHeaders["Cache-Control"],
      requireRead(item) {
        requireSharedSource(access, item.source);
        if ("operations" in item) rejectOperationRead();
      },
      options: {
        includeRowOperations: false,
        placementPolicy,
        shared: true,
      },
    };
  }));
  router.use((_req, _res, next) => next(new HttpError(404, "Unknown share route", "SHARED_ROUTE_NOT_FOUND")));
  return router;
}

import { z } from "zod";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { createPlatformErrorBody } from "@ontomato/contracts/error-body";
import { hostedAppIdSchema } from "@ontomato/contracts/workspaces";
import {
  MARKET, MARKET_OPERATIONS, marketAdoptableKindSchema, marketIdSchema, marketKindSchema, parseMarketCatalogRef,
  type MarketAdoptableKind, type MarketCatalogCoordinate, type MarketInstallReceipt, type MarketKind,
} from "@ontomato/contracts/market";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { APPLICATION, SDK_COMPONENT, SKILL } from "@ontomato/contracts/platform-object-types";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import {
  panelOwnerReceiptSchema,
  type SinglePanelOperationOutcome,
} from "@ontomato/contracts/panel-agent";
import { PANEL_UPLOAD_MAX_FILES, type PanelFileInput, type PanelUploadDeclaration } from "@ontomato/contracts/panel-upload";
import { installedApplicationId } from "../app-builder/market-owner";
import { exportMarketApplication, previewMarketApplicationExport } from "../app-builder/market-export";
import { selectedTargetSchema } from "../product-panels/local-operations";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { localReadRegistration, formParams, RegisteredDataReadFailure } from "../product-panels/registered-data-read";
import type { PanelOperationActor, PanelOperationAvailability, PanelOperationHost, PanelRecordTarget, PanelServerOperation } from "../product-panels/server-operations";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import { javaMarketInstallations, readMarketAccess } from "./installation-store";
import { resolveLocale } from "../../i18n";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import {
  adoptMarketAsset, listAdoptableAssets, prepareMarketAdoptForm, prepareMarketAdoptSourceForm,
} from "./adopt";
import {
  applyMarketFromSource, browseMarketCatalog, downloadMarketBundle, prepareMarketCatalogPlanForm,
  prepareMarketSourceForm, prepareMarketUpgradeForm, readMarketCatalogEntry, readMarketCatalogVersions,
  scopeUnsupportedReason,
} from "./catalog";
import { MARKET_PACKAGE_BYTE_LIMIT, marketKindOf, type MarketSource } from "./manifest";
import {
  describeMarketExport, marketAdoptDraftSchema, marketAdoptSourceDraftSchema, marketApplyDraftSchema,
  marketApplySourceDraftSchema, marketCatalogPlanRequestFromDraft, marketDraftRequest, marketExportRequest,
  marketSourceDraftRequest,
} from "./panel-forms";
import {
  canMaintainApplication, marketAdoptableRows, marketCatalogEntryRecord, marketCatalogQueryResult,
  marketCatalogVersionRows, marketInventoryRows, marketUninstallPreflightQuery, resolveInstalledProductNames,
} from "./panel-rows";
import { marketSourcesAvailability } from "./sources";
import { marketText } from "./text";
import {
  applyMarket, hasMarketOwner, marketChangeRefusal, marketError, marketReadRefusal, prepareMarketForm,
  preflightMarketUninstall, transferMarketApplication, uninstallFromMarket,
} from "./use-cases";

const packages: PanelUploadDeclaration = {
  input: "/packages",
  accept: [{ mime: "application/zip", extension: ".zip" }],
  maxBytes: MARKET_PACKAGE_BYTE_LIMIT,
  maxFiles: PANEL_UPLOAD_MAX_FILES,
  group: "market-packages",
};
const instance = z.object({ instanceId: z.string().uuid() }).strict();
const app = z.object({ appId: hostedAppIdSchema }).strict();
const exportInput = z.object({ draft: runtimeJsonObjectSchema, parameters: app }).strict();
const bundleDownloadInput = z.object({
  draft: runtimeJsonObjectSchema,
  parameters: runtimeJsonObjectSchema,
}).strict();
const catalogSourceFilterSchema = z.enum(["all", "public", "private"]);

type MarketChangeFacts = {
  change: boolean;
  maintenance?: boolean;
  application?: boolean;
  installSupported?: boolean;
  installUnavailableReason?: string;
  kind?: string;
};

const readOnlyAccess: PanelOperationAvailability<undefined, { read: boolean }> = {
  async local(targets, { credentials }) {
    const access = await readMarketAccess(credentials);
    return targets.map(() => ({ read: access.canRead }));
  },
  refuse: ({ facts }) => facts?.read ? undefined : marketReadRefusal,
};

const change: PanelOperationAvailability<undefined, MarketChangeFacts> = {
  async local(targets, { credentials }) {
    const access = await readMarketAccess(credentials);
    return targets.map(() => ({ change: access.canChange }));
  },
  row: ({ fields }) => ({ change: fields.canChange === true, application: typeof fields.appId === "string",
    maintenance: fields.canMaintain === true }),
  refuse: ({ facts }) => facts?.change ? undefined : marketChangeRefusal,
};

const sourceInstallAvailability: PanelOperationAvailability<undefined, MarketChangeFacts> = {
  async local(targets, { credentials }) {
    const access = await readMarketAccess(credentials);
    return targets.map(() => ({ change: access.canChange }));
  },
  row: ({ fields }) => ({
    change: fields.canChange === true,
    installSupported: fields.installSupported !== false,
    ...(typeof fields.installUnavailableReason === "string" && { installUnavailableReason: fields.installUnavailableReason }),
    ...(typeof fields.kind === "string" && { kind: fields.kind }),
  }),
  refuse({ facts, params, locale }) {
    if (!facts?.change) return marketChangeRefusal;
    if (facts.installSupported === false) {
      return { reason: facts.installUnavailableReason ?? marketText(locale, "ownerUnavailable", { kind: facts.kind ?? "unknown" }) };
    }
    const candidateId = typeof params.packageId === "string" ? params.packageId
      : typeof params.id === "string" ? params.id : undefined;
    if (candidateId && marketIdSchema.safeParse(candidateId).success) {
      const kind = marketKindOf(candidateId);
      const scopeReason = scopeUnsupportedReason(kind, "domain", locale);
      if (scopeReason) return { reason: scopeReason };
      if (!hasMarketOwner(kind)) return { reason: marketText(locale, "ownerUnavailable", { kind }) };
    }
  },
};

const maintenanceTarget = z.union([selectedTargetSchema(MARKET), selectedTargetSchema(APPLICATION)]);
const unsupportedMaintenance = { reason: "Only managed applications can be transferred to local maintenance" };

async function maintenanceApplication(target: PanelRecordTarget, credentials: AssistantCredentials) {
  return target.objectType === APPLICATION ? target.primaryKey
    : installedApplicationId((await javaMarketInstallations.get(credentials, target.primaryKey)).products);
}

async function maintenanceApplicationLabel(host: PanelOperationHost, target: PanelRecordTarget): Promise<string> {
  const credentials = host.initiator.credentials;
  const locale = resolveLocale(host.locale ?? credentials.locale);
  const appId = await maintenanceApplication(target, credentials);
  if (!appId) return target.primaryKey;
  const record = await applicationCatalogueClient(credentials).record(appId).catch(error => {
    if (error instanceof HttpError && (error.status === 403 || error.status === 404)) return undefined;
    throw error;
  });
  return (record && localizedApplicationText(record.names, locale)) || appId;
}

const localMaintenance: PanelOperationAvailability<undefined, MarketChangeFacts> = {
  ...change,
  async local(targets, { credentials }) {
    const access = await readMarketAccess(credentials);
    if (!access.canChange) return targets.map(() => ({ change: false }));
    return Promise.all(targets.map(async target => {
      const application = target && await maintenanceApplication(target, credentials);
      return { change: true, application: Boolean(application),
        maintenance: Boolean(application && await canMaintainApplication(application, credentials)) };
    }));
  },
  refuse(facts) {
    const permission = change.refuse(facts);
    if (permission) return permission;
    if (facts.facts.application === false) return unsupportedMaintenance;
    if (facts.facts.maintenance === false) return { reason: "Application maintenance permission is required" };
  },
};

function operation(key: keyof typeof MARKET_OPERATIONS) {
  const handlerRef = MARKET_OPERATIONS[key];
  return { handlerRef, binding: { kind: "PlatformOperation" as const, id: handlerRef },
    labelKey: `panels.market.${key}`, kind: "action" as const, batch: false as const, targetSchema: z.null() };
}

function caller(executor: PanelOperationActor) {
  return { userId: executor.owner.userId, credentials: executor.credentials };
}

type MarketSuccessMeta = Pick<Extract<SinglePanelOperationOutcome, { kind: "success" }>, "created" | "affected" | "message">;

async function write<T>(
  action: () => Promise<T>,
  annotate?: (result: T) => MarketSuccessMeta,
): Promise<SinglePanelOperationOutcome> {
  try {
    const result = await action();
    const receipt = panelOwnerReceiptSchema.parse({ kind: "success", data: runtimeJsonObjectSchema.parse(result) });
    if (receipt.kind !== "success") return receipt;
    const meta = annotate?.(result);
    return {
      ...receipt,
      ...(meta?.message && { message: meta.message }),
      ...(meta?.created && { created: meta.created }),
      ...(meta?.affected && { affected: meta.affected }),
    };
  } catch (error) {
    const { status, body } = marketError(error);
    return panelOwnerReceiptSchema.parse({
      kind: status < 500 ? "refusal" : "failure", code: body.error.code,
      message: body.error.message ?? body.error.code, error: body.error,
      ...(body.details && { details: body.details }),
    });
  }
}

function touchedObjectTypes(installations: readonly { products: readonly { kind: string }[] }[]): string[] {
  const types = new Set<string>([MARKET, APPLICATION]);
  for (const installation of installations) {
    for (const product of installation.products) {
      if (product.kind === "SKILL") types.add(SKILL);
      if (product.kind === "COMPONENT" || product.kind === "DOMAIN_COMPONENT_PACKAGE"
          || product.kind === "PLATFORM_COMPONENT_PACKAGE" || product.kind === "COMPONENT_PACKAGE") {
        types.add(SDK_COMPONENT);
      }
    }
  }
  return [...types];
}

function marketMutationMeta(result: { completed: readonly MarketInstallReceipt[] }): MarketSuccessMeta {
  const objects = result.completed.map(item => ({ objectType: MARKET, primaryKey: item.installation.instanceId }));
  const root = objects.at(-1);
  const guidanceMessages = result.completed.flatMap(item => item.guidance?.message ? [item.guidance.message] : []);
  return {
    ...(root && { created: root }),
    ...(guidanceMessages.length > 0 && { message: guidanceMessages.join("\n") }),
    affected: {
      objects,
      objectTypes: touchedObjectTypes(result.completed.map(item => item.installation)),
    },
  };
}

function marketAdoptionMeta(result: { installation: { instanceId: string; products: readonly { kind: string }[] } }): MarketSuccessMeta {
  const created = { objectType: MARKET, primaryKey: result.installation.instanceId };
  return {
    created,
    affected: {
      objects: [created],
      objectTypes: touchedObjectTypes([result.installation]),
    },
  };
}

export const marketPanelOperations: readonly PanelServerOperation[] = [
  { ...operation("apply"), effect: "write", uploads: [packages], inputSchema: marketApplyDraftSchema,
    availability: change, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, { packages, root, instanceId, ...values }: Record<string, unknown>) => write(
      () => applyMarket(caller(executor), marketDraftRequest(values as RuntimeJsonObject, root as { id: string; version: string },
        instanceId as string | undefined), (packages as PanelUploadedFile[]).map(file => file.bytes)),
      marketMutationMeta,
    ) },
  { ...operation("applySource"), effect: "write", inputSchema: marketApplySourceDraftSchema,
    availability: sourceInstallAvailability, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, input: Record<string, unknown>) => write(
      () => applyMarketFromSource(caller(executor), marketSourceDraftRequest(input as RuntimeJsonObject)),
      marketMutationMeta,
    ) },
  { ...operation("downloadBundle"), effect: "read", target: { source: "draft" }, targetSchema: z.undefined(),
    inputSchema: bundleDownloadInput, availability: readOnlyAccess, resultSchema: panelDownloadReceiptSchema,
    execute: async ({ executor }, { input }) => {
      const { draft } = input as z.infer<typeof bundleDownloadInput>;
      const { bytes, mime, suggestedName } = await downloadMarketBundle(executor.credentials, marketCatalogPlanRequestFromDraft(draft));
      return { kind: "file", bytes: new Uint8Array(bytes), mime, suggestedName };
    } },
  { ...operation("uninstall"), effect: "write", inputSchema: instance, availability: change, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, input: Record<string, unknown>) => write(() =>
      uninstallFromMarket(caller(executor), input.instanceId as string)) },
  { ...operation("exportApplication"), effect: "read", target: { source: "draft" }, targetSchema: z.undefined(),
    inputSchema: exportInput, resultSchema: panelDownloadReceiptSchema,
    execute: async ({ executor }, { input }) => {
      const { parameters: { appId }, draft } = input as z.infer<typeof exportInput>;
      const request = marketExportRequest(draft);
      const bytes = await exportMarketApplication(executor.owner, executor.credentials, appId, request);
      return { kind: "file", bytes, mime: "application/zip", suggestedName: `${appId}-${request.version}.zip` };
    } },
  { ...operation("localMaintenance"), effect: "write", targetTypes: { platformTypes: [MARKET, APPLICATION] },
    targetInput: "target", targetSchema: maintenanceTarget,
    inputSchema: z.object({}).strict(), availability: localMaintenance, resultSchema: panelOwnerReceiptSchema,
    targetLabel: maintenanceApplicationLabel,
    inspectImpact: {
      handlerRef: `${MARKET_OPERATIONS.localMaintenance}.inspect-impact`,
      async inspect(host, calls) {
        const [call] = calls;
        if (!call) return null;
        const target = call.target as PanelRecordTarget;
        const locale = host.locale ?? host.initiator.credentials.locale;
        const label = await maintenanceApplicationLabel(host, target);
        return {
          summary: marketText(locale, "localMaintenanceConfirm"),
          total: 1,
          objects: [{ target: { objectType: target.objectType, primaryKey: target.primaryKey }, label }],
        };
      },
    },
    execute: ({ executor }: PanelOperationHost, target: PanelRecordTarget) => write(async () => {
      const appId = await maintenanceApplication(target, executor.credentials);
      if (!appId) throw new HttpError(422, unsupportedMaintenance.reason, "MARKET_OWNER_UNAVAILABLE");
      await transferMarketApplication(executor.credentials, appId);
      return { appId };
    }) },
  { ...operation("adopt"), effect: "write", uploads: [packages], inputSchema: marketAdoptDraftSchema,
    availability: change, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, input: Record<string, unknown>) => write(
      () => adoptMarketAsset(
        caller(executor),
        { kind: input.kind as MarketAdoptableKind, assetId: input.assetId as string },
        (input.packages as PanelUploadedFile[]).map(file => file.bytes),
      ),
      marketAdoptionMeta,
    ) },
  { ...operation("adoptSource"), effect: "write", inputSchema: marketAdoptSourceDraftSchema,
    availability: change, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, input: Record<string, unknown>) => write(
      () => adoptMarketAsset(
        caller(executor),
        {
          kind: input.kind as MarketAdoptableKind,
          assetId: input.assetId as string,
          source: input.coordinate as MarketCatalogCoordinate,
        },
      ),
      marketAdoptionMeta,
    ) },
];

function requireCatalogRef(primaryKey: string | undefined) {
  const ref = primaryKey ? parseMarketCatalogRef(primaryKey) : null;
  if (!ref) throw new RegisteredDataReadFailure({ status: "empty" });
  return ref;
}

async function mapCatalogReadError<T>(action: () => Promise<T>): Promise<T> {
  try {
    return await action();
  } catch (error) {
    if (error instanceof HttpError) {
      if (error.code === "MARKET_SOURCE_UNCONFIGURED" || error.code === "MARKET_ENTRY_NOT_FOUND") {
        throw new RegisteredDataReadFailure({ status: "empty" });
      }
      if (error.code === "MARKET_SOURCE_UNAVAILABLE"
        || error.code === "MARKET_VERSION_NOT_FOUND"
        || error.code === "MARKET_PACKAGE_INVALID"
        || error.code === "MARKET_PACKAGE_DUPLICATE") {
        throw new RegisteredDataReadFailure({
          status: "error",
          error: createPlatformErrorBody({ code: error.code, message: error.message }),
        });
      }
    }
    throw error;
  }
}

export const marketDataReads = [
  localReadRegistration(MARKET, "access", {
    async read(_owner, _visibility, _facts, credentials) {
      const { canChange, canRead } = await readMarketAccess(credentials);
      const { publicConfigured, privateConfigured } = marketSourcesAvailability();
      return {
        primaryKey: "access", label: "Market access", fields: {},
        outputs: { canChange, canRead, publicConfigured, privateConfigured },
      };
    },
  }),
  localReadRegistration(MARKET, "catalog", {
    read: (_owner, _visibility, _facts, credentials, _key, params) => mapCatalogReadError(async () => {
      const source = params.source === undefined ? "all" : catalogSourceFilterSchema.parse(params.source);
      const kind = params.kind === undefined || params.kind === "all"
        ? "all" : marketKindSchema.parse(params.kind) as MarketKind;
      const result = await browseMarketCatalog(credentials, {
        source,
        search: typeof params.search === "string" ? params.search : undefined,
        kind,
      });
      return marketCatalogQueryResult(result.items, result.canChange, result.diagnostics, credentials.locale);
    }),
  }),
  localReadRegistration(MARKET, "catalogEntry", {
    read: (_owner, _visibility, _facts, credentials, key, params) => mapCatalogReadError(async () => {
      const ref = requireCatalogRef(key);
      const detail = await readMarketCatalogEntry(credentials, {
        ...ref,
        version: typeof params.version === "string" ? params.version : undefined,
      });
      return marketCatalogEntryRecord(detail, credentials.locale);
    }),
  }),
  localReadRegistration(MARKET, "catalogVersions", {
    read: (_owner, _visibility, _facts, credentials, key) => mapCatalogReadError(async () => {
      const ref = requireCatalogRef(key);
      const data = await readMarketCatalogVersions(credentials, ref);
      return marketCatalogVersionRows(data, credentials.locale);
    }),
  }),
  localReadRegistration(MARKET, "catalogPlan", {
    read: (_owner, _visibility, _facts, credentials, key, params) => mapCatalogReadError(async () => {
      const ref = requireCatalogRef(key);
      return prepareMarketCatalogPlanForm(
        credentials,
        { ...ref, version: typeof params.version === "string" ? params.version : undefined },
        formParams(params).values ?? {},
      );
    }),
  }),
  localReadRegistration(MARKET, "inventory", {
    read: async (owner, _visibility, _facts, credentials) =>
      marketInventoryRows(await readMarketAccess(credentials), owner, credentials),
  }),
  localReadRegistration(MARKET, "prepare", {
    read: (owner, _visibility, _facts, credentials, _key, params) => prepareMarketForm(
      { userId: owner.userId, credentials },
      params.packages as { references: PanelFileInput[]; files: PanelUploadedFile[] },
      params.instanceId as string | undefined, formParams(params).values ?? {}),
  }),
  localReadRegistration(MARKET, "prepareSource", {
    read: (owner, _visibility, _facts, credentials, _key, params) => mapCatalogReadError(() => prepareMarketSourceForm(
      { userId: owner.userId, credentials },
      {
        source: params.source as MarketSource,
        id: params.packageId as string,
        version: typeof params.version === "string" ? params.version : undefined,
      },
      formParams(params).values ?? {},
    )),
  }),
  localReadRegistration(MARKET, "prepareUpgrade", {
    read: (owner, _visibility, _facts, credentials, _key, params) => mapCatalogReadError(() => prepareMarketUpgradeForm(
      { userId: owner.userId, credentials },
      params.instanceId as string,
      formParams(params).values ?? {},
    )),
  }),
  localReadRegistration(MARKET, "uninstallPreflight", {
    async read(owner, _visibility, _facts, credentials, _key, params) {
      const preflight = await preflightMarketUninstall({ userId: owner.userId, credentials }, params.instanceId as string);
      const { names } = await resolveInstalledProductNames([preflight.installation], owner, credentials);
      return marketUninstallPreflightQuery(preflight, names, credentials.locale);
    },
  }),
  localReadRegistration(MARKET, "adoptable", {
    async read(owner, _visibility, _facts, credentials, _key, params) {
      const access = await readMarketAccess(credentials);
      if (!access.canChange) throw new HttpError(403, marketChangeRefusal.reason, "MANAGEMENT_FORBIDDEN");
      const kind = params.kind === undefined || params.kind === "all"
        ? undefined
        : marketAdoptableKindSchema.parse(params.kind);
      const assets = await listAdoptableAssets({ userId: owner.userId, credentials }, kind);
      return marketAdoptableRows(assets, access.canChange, credentials.locale);
    },
  }),
  localReadRegistration(MARKET, "prepareAdopt", {
    read: (owner, _visibility, _facts, credentials, _key, params) => prepareMarketAdoptForm(
      { userId: owner.userId, credentials },
      { kind: marketAdoptableKindSchema.parse(params.kind), assetId: String(params.assetId) },
      (params.packages as { references: PanelFileInput[]; files: PanelUploadedFile[] } | undefined) ?? { references: [], files: [] },
      formParams(params).values ?? {},
    ),
  }),
  localReadRegistration(MARKET, "prepareAdoptSource", {
    read: (owner, _visibility, _facts, credentials, _key, params) => mapCatalogReadError(() => prepareMarketAdoptSourceForm(
      { userId: owner.userId, credentials },
      { kind: marketAdoptableKindSchema.parse(params.kind), assetId: String(params.assetId) },
      formParams(params).values ?? {},
    )),
  }),
  localReadRegistration(APPLICATION, "marketExport", {
    read: async (owner, _visibility, _facts, credentials, key, params) =>
      describeMarketExport(await previewMarketApplicationExport(owner, credentials, key!), formParams(params).values, credentials.locale),
  }),
];

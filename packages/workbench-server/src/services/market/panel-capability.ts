import { z } from "zod";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { hostedAppIdSchema } from "@ontomato/contracts/workspaces";
import { MARKET, MARKET_OPERATIONS } from "@ontomato/contracts/market";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { PANEL_UPLOAD_MAX_FILES, type PanelFileInput, type PanelUploadDeclaration } from "@ontomato/contracts/panel-upload";
import { installedApplicationId } from "../app-builder/market-owner";
import { exportMarketApplication, previewMarketApplicationExport } from "../app-builder/market-export";
import { selectedTargetSchema } from "../product-panels/local-operations";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { localReadRegistration, formParams } from "../product-panels/registered-data-read";
import type { PanelOperationActor, PanelOperationAvailability, PanelOperationHost, PanelRecordTarget, PanelServerOperation } from "../product-panels/server-operations";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import { javaMarketInstallations, readMarketAccess } from "./installation-store";
import { resolveLocale } from "../../i18n";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { MARKET_PACKAGE_BYTE_LIMIT } from "./manifest";
import { describeMarketExport, marketApplyDraftSchema, marketDraftRequest, marketExportRequest } from "./panel-forms";
import { canMaintainApplication, marketInventoryRows, marketUsageRows } from "./panel-rows";
import { marketText } from "./text";
import {
  applyMarket, marketChangeRefusal, marketError, prepareMarketForm, preflightMarketUninstall, transferMarketApplication, uninstallFromMarket,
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

type MarketChangeFacts = {
  change: boolean;
  maintenance?: boolean;
  application?: boolean;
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

async function write(action: () => Promise<unknown>) {
  try {
    return panelOwnerReceiptSchema.parse({ kind: "success", data: runtimeJsonObjectSchema.parse(await action()) });
  } catch (error) {
    const { status, body } = marketError(error);
    return panelOwnerReceiptSchema.parse({
      kind: status < 500 ? "refusal" : "failure", code: body.error.code,
      message: body.error.message ?? body.error.code, error: body.error,
      ...(body.details && { details: body.details }),
    });
  }
}

export const marketPanelOperations: readonly PanelServerOperation[] = [
  { ...operation("apply"), effect: "write", uploads: [packages], inputSchema: marketApplyDraftSchema,
    availability: change, resultSchema: panelOwnerReceiptSchema,
    execute: ({ executor }: PanelOperationHost, _target: null, { packages, root, instanceId, ...values }: Record<string, unknown>) => write(() =>
      applyMarket(caller(executor), marketDraftRequest(values as RuntimeJsonObject, root as { id: string; version: string },
        instanceId as string | undefined), (packages as PanelUploadedFile[]).map(file => file.bytes))) },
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

];

export const marketDataReads = [
  localReadRegistration(MARKET, "access", {
    async read(_owner, _visibility, _facts, credentials) {
      const { canChange, canRead } = await readMarketAccess(credentials);
      return { primaryKey: "access", label: "Market access", fields: {}, outputs: { canChange, canRead } };
    },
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
  localReadRegistration(MARKET, "uninstallPreflight", {
    async read(owner, _visibility, _facts, credentials, _key, params) {
      const { issues, impacts } = await preflightMarketUninstall({ userId: owner.userId, credentials }, params.instanceId as string);
      return marketUsageRows(issues, impacts);
    },
  }),
  localReadRegistration(APPLICATION, "marketExport", {
    read: async (owner, _visibility, _facts, credentials, key, params) =>
      describeMarketExport(await previewMarketApplicationExport(owner, credentials, key!), formParams(params).values, credentials.locale),
  }),
];

import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { panelFormSaveInputSchema, type PanelFormSaveInput } from "@ontomato/contracts/panel-projection";
import { APPLICATION, APPLICATION_PANEL_USE, OBJECT_TYPE, PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import {
  METRIC_CHART_COMPONENT, copyProductCurrentRequestSchema, deleteProductCurrentQuerySchema, deleteProductCurrentResponseSchema,
  deleteProductPanelQuerySchema, deleteProductPanelResponseSchema, productCurrentIdParamsSchema,
  registerProductPanelRequestSchema, registerProductProjectionRequestSchema,
} from "@ontomato/contracts/product-panels";
import { tForLocale as productCatalogOperationText } from "../../i18n";
import { applicationOperationText } from "./application-operation-text";
import {
  copyCurrentProduct, currentProductUsedBy, deleteCurrentProduct,
  readCataloguePanel, readCataloguePanelInRanges,
} from "./catalog";
import { createProductPanelReadAdapter, createProductProjectionReadAdapter } from "./catalog-reads";
import { formValues, InputRefusal, inputRefusal, writeInput } from "./catalog-form-input";
import { catalogWriteRefusal } from "./catalog-write-refusal";
import { readCurrentPanel, readCurrentPanelLabel, readCurrentProjection, requireCurrentProduct, saveCurrentPanel, saveCurrentProjection } from "./current";
import { defaultDraftInput, inspectImpact, runWithHttpRefusal, selectedTargetSchema, targetIdentity } from "./local-operations";
import { readyPayload } from "./registered-data-read";
import type { PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelRecordTarget, PanelWriteServerOperation } from "./server-operations";
import { applySubmittedFields } from "./submitted-form-values";

const savedId = productCurrentIdParamsSchema;
const { revision: updateRevision } = deleteProductCurrentQuerySchema.shape;
const chartMetadata = registerProductProjectionRequestSchema.options[1].omit({ revision: true }).strip();
const panelCopyInputSchema = copyProductCurrentRequestSchema.extend({ template: z.boolean().optional() }).strict();

type ProductKind = "panel" | "projection";
type ProductLabel = (actor: PanelOperationHost["initiator"], primaryKey: string) => Promise<string>;

async function saveProduct(kind: ProductKind, { executor: { owner, credentials } }: PanelOperationHost, { primaryKey }: PanelRecordTarget,
  input: PanelFormSaveInput,
) {
  const { values: { id: _id, ...submitted }, revision, submittedFields } = input;
  const expectedRevision = writeInput(updateRevision, revision);
  let values = submitted;
  if (submittedFields !== undefined) {
    const { definition } = await requireCurrentProduct(owner, credentials, kind, primaryKey, "edit");
    if (!submittedFields.length) return { id: primaryKey };
    const current = kind === "projection" && definition.componentId === METRIC_CHART_COMPONENT
      ? chartMetadata.parse(definition) : runtimeJsonObjectSchema.parse(definition);
    values = applySubmittedFields(current, submitted, submittedFields);
  }

  const reads = kind === "projection"
    ? createProductProjectionReadAdapter(owner, credentials) : createProductPanelReadAdapter(owner, credentials);
  const fields = async () => (await reads.form(primaryKey, { values })).fields;
  if (kind === "projection") {
    await saveCurrentProjection(owner, credentials, primaryKey,
      formValues(registerProductProjectionRequestSchema, { ...values, revision: expectedRevision }, fields));
  } else {
    const { revision: parsedRevision, publicationAccess, ...definition } = formValues(registerProductPanelRequestSchema, {
      ...values, revision: expectedRevision,
    }, fields);
    await saveCurrentPanel(owner, credentials, primaryKey, definition, parsedRevision, publicationAccess);
  }
  return { id: primaryKey };
}

function deleteImpact(kind: ProductKind, targetLabel: ProductLabel): PanelImpactInspector["inspect"] {
  return async ({ locale, initiator: { owner, credentials } }, calls) => {
    const { objectType, primaryKey } = calls[0]!.target as PanelRecordTarget;
    const label = await targetLabel({ owner, credentials }, primaryKey);
    const usage = await currentProductUsedBy(owner, credentials, kind, primaryKey);
    const word = (key: string, params: Record<string, string | number>) =>
      productCatalogOperationText(locale ?? credentials.locale, `panels.productCatalog.${key}`, params);
    const objects = usage.panels.map(({ id, name }) => ({ target: { objectType: PRODUCT_PANEL, primaryKey: id }, label: name }));
    if ("applicationEntries" in usage) {
      for (const entry of usage.applicationEntries) {
        objects.push({
          target: { objectType: APPLICATION_PANEL_USE, primaryKey: entry.entryId },
          label: `${entry.applicationName} (${entry.path})`,
        });
      }
      for (const frame of usage.applicationFrames) {
        objects.push({
          target: { objectType: APPLICATION, primaryKey: frame.applicationId },
          label: word("usedBy.frame", { application: frame.applicationName }),
        });
      }
      for (const className of usage.classNames) {
        objects.push({ target: { objectType: OBJECT_TYPE, primaryKey: className }, label: className });
      }
    }
    const total = objects.length + usage.hiddenCount;
    if (!total) {
      return {
        objects: [{ target: { objectType, primaryKey }, label }],
        total: 1,
        summary: word(`${kind}.deleteImpact`, { name: label }),
      };
    }
    const summary = word(`${kind}.deleteInUse`, { name: label });
    return {
      objects,
      total,
      summary: usage.hiddenCount ? `${summary} ${word("deleteHiddenReferences", { count: usage.hiddenCount })}` : summary,
    };
  };
}

function panelDeleteRefusal(
  result: Awaited<ReturnType<typeof readCataloguePanel>> | undefined, locale?: string,
) {
  if (!result) return { reason: applicationOperationText(locale, "panels.productCatalog.application.availabilityUnavailable") };
  const { panel, unavailable } = result;
  if (unavailable ? unavailable.revision !== undefined : panel.editable) return;
  return { reason: applicationOperationText(locale, "panels.productCatalog.application.readOnly") };
}

type PanelRanges = Parameters<typeof readCataloguePanelInRanges>[2];

/** A panel deletes for whoever may edit it, judged on the stored panel within the reader's panel ranges. */
const panelDeletion: PanelOperationAvailability<PanelRanges, Awaited<ReturnType<typeof readCataloguePanelInRanges>>> = {
  shared: {
    reads: [{ visibleKinds: [{ kind: "PANEL", verbs: ["VIEW", "EDIT"] }] }],
    facts: ([result]) => {
      const { VIEW, EDIT } = readyPayload(result!).visibility!.PANEL!;
      return { VIEW: VIEW!, EDIT: EDIT! };
    },
  },
  local: (targets, { owner }, ranges) =>
    Promise.all(targets.map(target => readCataloguePanelInRanges(owner.domainId, target!.primaryKey, ranges))),
  refuse: ({ facts, locale }) => panelDeleteRefusal(facts, locale),
};

const panelLabel: ProductLabel = async ({ owner, credentials }, id) => (await readCurrentPanel(owner, credentials, id)).name;
const projectionLabel: ProductLabel = async ({ owner, credentials }, id) => (await readCurrentProjection(owner, credentials, id)).name;
const removablePanelLabel: ProductLabel = ({ owner, credentials }, id) => readCurrentPanelLabel(owner, credentials, id);

const products = [{
  kind: "panel", objectType: PRODUCT_PANEL, collection: "productPanels",
  label: panelLabel, deleteLabel: removablePanelLabel, deleteAvailability: panelDeletion,
  copyInput: panelCopyInputSchema, deleteInput: deleteProductPanelQuerySchema, deleteResult: deleteProductPanelResponseSchema,
}, {
  kind: "projection", objectType: PRODUCT_PROJECTION, collection: "productProjections",
  label: projectionLabel, deleteLabel: projectionLabel,
  copyInput: copyProductCurrentRequestSchema, deleteInput: deleteProductCurrentQuerySchema, deleteResult: deleteProductCurrentResponseSchema,
}] as const;

function catalogRefusal(host: PanelOperationHost) {
  return (error: Parameters<typeof catalogWriteRefusal>[0]) =>
    catalogWriteRefusal(error, host.locale ?? host.executor.credentials.locale);
}

function buildProductOperations(product: (typeof products)[number]): PanelWriteServerOperation[] {
  const { kind, objectType, collection } = product;
  const targetSchema = selectedTargetSchema(objectType);
  const saveId = `${objectType}.save`;
  const copyId = `${collection}.copy`;
  const deleteId = `${collection}.delete`;
  const savePermission = kind === "panel" ? workbenchManagement.panelSave : workbenchManagement.projectionSave;

  return [
    {
      handlerRef: saveId,
      binding: { kind: "PlatformObjectType", id: objectType },
      labelKey: "panels.productCatalog.save",
      kind: "form.save",
      effect: "write",
      managementPermissions: [savePermission.id],
      batch: false,
      targetType: objectType,
      targetSchema,
      inputSchema: panelFormSaveInputSchema,
      resultSchema: savedId,
      draftInput: defaultDraftInput,
      execute(host, target, input) {
        return runWithHttpRefusal(async () => {
          try {
            const data = savedId.parse(await saveProduct(kind, host, target as PanelRecordTarget, panelFormSaveInputSchema.parse(input)));
            return {
              kind: "success",
              data,
              affected: { objects: [{ objectType, primaryKey: data.id }], objectTypes: [objectType] },
            };
          } catch (error) {
            if (!(error instanceof InputRefusal)) throw error;
            return inputRefusal(error, host.locale ?? host.executor.credentials.locale);
          }
        }, catalogRefusal(host));
      },
    },
    {
      handlerRef: copyId,
      binding: { kind: "PlatformOperation", id: copyId },
      labelKey: "panels.productCatalog.copy",
      kind: "action",
      effect: "write",
      batch: false,
      targetType: objectType,
      targetInput: kind,
      targetSchema,
      targetLabel: ({ initiator }, { primaryKey }) => product.label(initiator, primaryKey),
      inputSchema: product.copyInput,
      resultSchema: savedId,
      execute(host, target, input) {
        return runWithHttpRefusal(async () => {
          const { owner, credentials } = host.executor;
          const copied = await copyCurrentProduct(owner, credentials, kind, (target as PanelRecordTarget).primaryKey, product.copyInput.parse(input));
          const data = savedId.parse({ id: copied.id });
          return {
            kind: "success",
            data,
            affected: { objects: [{ objectType, primaryKey: data.id }], objectTypes: [objectType] },
          };
        }, catalogRefusal(host));
      },
    },
    {
      handlerRef: deleteId,
      binding: { kind: "PlatformOperation", id: deleteId },
      labelKey: "panels.productCatalog.delete",
      kind: "action",
      effect: "write",
      batch: false,
      targetType: objectType,
      targetInput: kind,
      targetSchema,
      targetLabel: ({ initiator }, { primaryKey }) => product.deleteLabel(initiator, primaryKey),
      ...("deleteAvailability" in product && { availability: product.deleteAvailability }),
      inspectImpact: inspectImpact(deleteId, deleteImpact(kind, product.deleteLabel)),
      inputSchema: product.deleteInput,
      resultSchema: product.deleteResult,
      execute(host, target, input) {
        return runWithHttpRefusal(async () => {
          const recordTarget = target as PanelRecordTarget;
          const { revision } = product.deleteInput.parse(input);
          const data = product.deleteResult.parse(await deleteCurrentProduct(
            host.executor.owner, host.executor.credentials, kind, recordTarget.primaryKey, revision,
          ));
          return {
            kind: "success",
            data,
            affected: { objects: [targetIdentity(recordTarget)], objectTypes: [objectType] },
          };
        }, catalogRefusal(host));
      },
    },
  ];
}

export const productCatalogOperations: readonly PanelWriteServerOperation[] = products.flatMap(buildProductOperations);

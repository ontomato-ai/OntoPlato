import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { changeProductObjectGrantSchema } from "@ontomato/contracts/object-policy-access";
import { panelFormSaveInputSchema, type PanelFormSaveInput } from "@ontomato/contracts/panel-projection";
import { APPLICATION, APPLICATION_PANEL_USE, OBJECT_TYPE, PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { changeProductDomainGrantRequestSchema, productGrantChangeResponseSchema } from "@ontomato/contracts/product-governance";
import {
  METRIC_CHART_COMPONENT, copyProductCurrentRequestSchema, deleteProductCurrentQuerySchema, deleteProductCurrentResponseSchema,
  deleteProductPanelQuerySchema, deleteProductPanelResponseSchema, productCurrentIdParamsSchema,
  registerProductPanelRequestSchema, registerProductProjectionRequestSchema,
} from "@ontomato/contracts/product-panels";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { applicationOperationText } from "./application-operation-text";
import {
  changeCurrentProductDomainGrant, changeCurrentProductGrant, copyCurrentProduct, currentProductUsedBy, deleteCurrentProduct,
  readCataloguePanel, readCataloguePanelInRanges,
} from "./catalog";
import { productCatalogOperationText } from "./catalog-operation-locales";
import { createProductPanelReadAdapter, createProductProjectionReadAdapter } from "./catalog-reads";
import { formValues, InputRefusal, inputRefusal, writeInput } from "./catalog-form-input";
import { catalogWriteRefusal } from "./catalog-write-refusal";
import { readCurrentPanel, readCurrentPanelLabel, readCurrentProjection, requireCurrentProduct, saveCurrentPanel, saveCurrentProjection } from "./current";
import type { DeclaredOperation, OperationOwner, OwnerOperationCalls } from "./owner-operation";
import { readyPayload } from "./registered-data-read";
import type { PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelRecordTarget } from "./server-operations";
import { applySubmittedFields } from "./submitted-form-values";

const savedId = productCurrentIdParamsSchema;
const { revision: updateRevision } = deleteProductCurrentQuerySchema.shape;
const chartMetadata = registerProductProjectionRequestSchema.options[1].omit({ revision: true }).strip();
const panelCopyInputSchema = copyProductCurrentRequestSchema.extend({ template: z.boolean().optional() }).strict();
const grantInput = changeProductObjectGrantSchema.omit({ remove: true });
const noData = z.object({}).strict();
const schema = (source: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(source, { effectStrategy: "input" });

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
  label: panelLabel, deleteLabel: removablePanelLabel, deleteAvailability: "panelDelete",
  copyInput: panelCopyInputSchema, deleteInput: deleteProductPanelQuerySchema, deleteResult: deleteProductPanelResponseSchema,
}, {
  kind: "projection", objectType: PRODUCT_PROJECTION, collection: "productProjections",
  label: projectionLabel, deleteLabel: projectionLabel,
  copyInput: copyProductCurrentRequestSchema, deleteInput: deleteProductCurrentQuerySchema, deleteResult: deleteProductCurrentResponseSchema,
}] as const;

type WriteCall = OwnerOperationCalls["writes"][string];

function declareProductOperations(product: (typeof products)[number]) {
  const { kind, objectType, collection } = product;
  const saveId = `${objectType}.save`;
  const deleteId = `${collection}.delete`;
  const identity = { objectType, from: "data.id" };
  const selected = { from: "target" };
  const affects = (target: typeof selected) => ({ objects: [target], objectTypes: [objectType] });
  const bind = (id: string, input: z.ZodType<Record<string, unknown>, z.ZodTypeDef, unknown>, write: WriteCall, operation: DeclaredOperation) => ({
    id, input, write, operation,
  });
  function action<Input extends Record<string, unknown>>(
    name: "copy" | "delete" | "grant" | "revoke" | "share",
    input: z.ZodType<Input, z.ZodTypeDef, unknown>, result: z.ZodTypeAny,
    run: (actor: PanelOperationHost["executor"], primaryKey: string, input: Input) => ReturnType<WriteCall>,
    extra: Pick<DeclaredOperation, "result" | "availability" | "impact">,
  ) {
    const id = `${collection}.${name}`;
    return bind(id, input, ({ executor }, { primaryKey }: PanelRecordTarget, values) => run(executor, primaryKey, values as Input), {
      id, objectType, kind: "action", effect: "write", batch: false, permission: [],
      target: { source: "input", input: kind },
      labelKey: `panels.productCatalog.${name}`,
      targetLabelCall: name === "delete" ? deleteId : collection,
      inputSchema: schema(input), resultSchema: schema(result),
      call: { name: id, refusal: "catalog" },
      ...extra,
    });
  }

  return [
    bind(saveId, panelFormSaveInputSchema, async (host, target: PanelRecordTarget, input) => {
      try {
        const data = await saveProduct(kind, host, target, input as PanelFormSaveInput);
        return { kind: "success", data };
      } catch (error) {
        if (!(error instanceof InputRefusal)) throw error;
        return inputRefusal(error, host.locale ?? host.executor.credentials.locale);
      }
    }, {
      id: saveId, objectType, kind: "form.save", effect: "write", batch: false, permission: [],
      target: { source: "draft" },
      labelKey: "panels.productCatalog.save", inputSchema: schema(panelFormSaveInputSchema), resultSchema: schema(savedId),
      call: { name: saveId, refusal: "catalog", response: "ownerReceipt" },
      result: affects(identity),
    }),
    action("copy", product.copyInput, savedId, async ({ owner, credentials }, primaryKey, input) => {
      const copied = await copyCurrentProduct(owner, credentials, kind, primaryKey, input);
      return { id: copied.id };
    }, { result: affects(identity) }),
    action("delete", product.deleteInput, product.deleteResult, async ({ owner, credentials }, primaryKey, { revision }) =>
      deleteCurrentProduct(owner, credentials, kind, primaryKey, revision),
    {
      result: affects(selected), impact: { call: deleteId },
      ...("deleteAvailability" in product && { availability: { kind: "owner", plan: product.deleteAvailability } }),
    }),
    ...(["grant", "revoke"] as const).map(name => action(name, grantInput, noData, async ({ owner, credentials }, primaryKey, input) => {
      await changeCurrentProductGrant(owner, credentials, kind, primaryKey, { ...input, remove: name === "revoke" });
      return {};
    }, { result: affects(selected) })),
    action("share", changeProductDomainGrantRequestSchema, productGrantChangeResponseSchema,
      ({ owner, credentials }, primaryKey, { shared }) => changeCurrentProductDomainGrant(owner, credentials, kind, primaryKey, shared),
      { result: affects(selected) }),
  ];
}

const declarations = products.flatMap(declareProductOperations);

export const productCatalogOperationOwner: OperationOwner = {
  operations: declarations.map(({ operation }) => operation),
  text: productCatalogOperationText,
  inputSchemas: Object.fromEntries(declarations.map(({ id, input }) => [id, input as z.ZodType<Record<string, unknown>>])),
  calls: {
    writes: Object.fromEntries(declarations.map(({ id, write }) => [id, write])),
    labels: Object.fromEntries(products.flatMap(({ collection, label, deleteLabel }) => [
      [collection, ({ initiator }: PanelOperationHost, { primaryKey }: PanelRecordTarget) => label(initiator, primaryKey)],
      [`${collection}.delete`, ({ initiator }: PanelOperationHost, { primaryKey }: PanelRecordTarget) => deleteLabel(initiator, primaryKey)],
    ])),
    impacts: Object.fromEntries(products.map(({ kind, collection, deleteLabel }) => [`${collection}.delete`, deleteImpact(kind, deleteLabel)])),
    availability: { panelDelete: panelDeletion },
    refusals: { catalog: (error, host) => catalogWriteRefusal(error, host.locale ?? host.executor.credentials.locale) },
  },
};

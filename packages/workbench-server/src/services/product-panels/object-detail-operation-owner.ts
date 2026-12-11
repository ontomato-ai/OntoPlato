import { z } from "zod";
import { saveObjectDetailValuesSchema } from "@ontomato/contracts/object-detail";
import { panelFormTargetSchema } from "@ontomato/contracts/panel-manifest";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import { CLEAR_OBJECT_DETAIL_PANEL, OBJECT_TYPE, SAVE_OBJECT_DETAIL_PANEL } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { objectDetailOperationText } from "./object-detail-operation-locales";
import { findObjectDetailPanelId } from "./object-detail";
import { clearObjectDetail, setObjectDetail } from "./object-detail-write";
import type { DeclaredOperation, OperationOwner } from "./owner-operation";
import { readyPayload } from "./registered-data-read";
import type { PanelOperationAvailability, PanelRecordTarget } from "./server-operations";

const targetSchema = panelFormTargetSchema.options[0].extend({ objectType: z.literal(OBJECT_TYPE) });
const empty = z.object({}).strict();
const inputSchemas = {
  [SAVE_OBJECT_DETAIL_PANEL]: panelFormSaveInputSchema.omit({ revision: true }).extend({ values: saveObjectDetailValuesSchema }).strict(),
  [CLEAR_OBJECT_DETAIL_PANEL]: empty,
};

const clearAvailability: PanelOperationAvailability<boolean, boolean> = {
  shared: {
    reads: [{ call: { type: OBJECT_TYPE, name: "detailPanel", parameters: {} } }],
    facts: ([result]) => z.boolean().parse(readyPayload(result).payload),
  },
  local: (targets, { owner }, canConfigure) => Promise.all(targets.map(async target =>
    canConfigure && await findObjectDetailPanelId(owner.domainId, targetSchema.parse(target).primaryKey) !== null)),
  refuse: ({ shared: canConfigure, facts: configured, locale }) => {
    if (!canConfigure) return { reason: objectDetailOperationText(locale, "panels.objectDetail.configureForbidden") };
    if (!configured) return { reason: objectDetailOperationText(locale, "panels.objectDetail.unconfigured") };
  },
};

const mappingWrite = {
  objectType: OBJECT_TYPE, effect: "write", batch: false, permission: workbenchManagement.objectDetailsChange.id,
  resultSchema: cachedZodToRuntimeJsonSchema(empty, { effectStrategy: "input" }),
  result: { value: {}, objects: [{ from: "target" }], objectTypes: [OBJECT_TYPE] },
} satisfies Partial<DeclaredOperation>;

export const objectDetailOperationOwner: OperationOwner = {
  operations: [
    {
      ...mappingWrite,
      id: SAVE_OBJECT_DETAIL_PANEL,
      kind: "form.save",
      formBinding: "operation",
      target: { source: "draft" },
      labelKey: "panels.objectDetail.save",
      inputSchema: cachedZodToRuntimeJsonSchema(inputSchemas[SAVE_OBJECT_DETAIL_PANEL], { effectStrategy: "input" }),
      call: { name: "saveMapping" },
    },
    {
      ...mappingWrite,
      id: CLEAR_OBJECT_DETAIL_PANEL,
      kind: "action",
      target: { source: "input", input: "objectType" },
      labelKey: "panels.objectDetail.clear",
      inputSchema: cachedZodToRuntimeJsonSchema(inputSchemas[CLEAR_OBJECT_DETAIL_PANEL], { effectStrategy: "input" }),
      call: { name: "clearMapping" },
      targetLabelCall: "className",
      availability: { kind: "owner", plan: "clearMapping" },
    },
  ],
  text: objectDetailOperationText,
  inputSchemas,
  calls: {
    writes: {
      async saveMapping({ executor }, { primaryKey }: PanelRecordTarget, input) {
        const { panelId } = input.values as z.infer<typeof saveObjectDetailValuesSchema>;
        if (panelId) await setObjectDetail(executor.owner, executor.credentials, primaryKey, panelId);
        else await clearObjectDetail(executor.owner, executor.credentials, primaryKey);
      },
      clearMapping: ({ executor }, { primaryKey }: PanelRecordTarget) =>
        clearObjectDetail(executor.owner, executor.credentials, primaryKey),
    },
    labels: { className: async (_host, { primaryKey }) => primaryKey },
    availability: { clearMapping: clearAvailability },
  },
};

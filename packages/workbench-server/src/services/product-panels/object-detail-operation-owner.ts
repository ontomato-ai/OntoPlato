import { z } from "zod";
import { saveObjectDetailValuesSchema } from "@ontomato/contracts/object-detail";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import { CLEAR_OBJECT_DETAIL_PANEL, OBJECT_TYPE, SAVE_OBJECT_DETAIL_PANEL } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { tForLocale } from "../../i18n";
import { defaultDraftInput, runWithHttpRefusal, selectedTargetSchema, targetIdentity } from "./local-operations";
import { findObjectDetailPanelId } from "./object-detail";
import { clearObjectDetail, setObjectDetail } from "./object-detail-write";
import { readyPayload } from "./registered-data-read";
import type { PanelOperationAvailability, PanelRecordTarget, PanelWriteServerOperation } from "./server-operations";

const targetSchema = selectedTargetSchema(OBJECT_TYPE);
const empty = z.object({}).strict();
const saveInputSchema = panelFormSaveInputSchema.omit({ revision: true }).extend({ values: saveObjectDetailValuesSchema }).strict();

const clearAvailability: PanelOperationAvailability<boolean, boolean> = {
  shared: {
    reads: [{ call: { type: OBJECT_TYPE, name: "detailPanel", parameters: {} } }],
    facts: ([result]) => z.boolean().parse(readyPayload(result).payload),
  },
  local: (targets, { owner }, canConfigure) => Promise.all(targets.map(async target =>
    canConfigure && await findObjectDetailPanelId(owner.domainId, targetSchema.parse(target).primaryKey) !== null)),
  refuse: ({ shared: canConfigure, facts: configured, locale }) => {
    if (!canConfigure) return { reason: tForLocale(locale, "panels.objectDetail.configureForbidden") };
    if (!configured) return { reason: tForLocale(locale, "panels.objectDetail.unconfigured") };
  },
};

export const objectDetailOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: SAVE_OBJECT_DETAIL_PANEL,
    binding: { kind: "PlatformOperation", id: SAVE_OBJECT_DETAIL_PANEL },
    labelKey: "panels.objectDetail.save",
    kind: "form.save",
    effect: "write",
    batch: false,
    targetType: OBJECT_TYPE,
    targetSchema,
    managementPermissions: [workbenchManagement.objectDetailsChange.id],
    inputSchema: saveInputSchema,
    resultSchema: empty,
    draftInput: defaultDraftInput,
    execute({ executor }, target, input) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const { panelId } = saveInputSchema.parse(input).values;
        if (panelId) await setObjectDetail(executor.owner, executor.credentials, recordTarget.primaryKey, panelId);
        else await clearObjectDetail(executor.owner, executor.credentials, recordTarget.primaryKey);
        return {
          kind: "success",
          data: {},
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [OBJECT_TYPE] },
        };
      });
    },
  },
  {
    handlerRef: CLEAR_OBJECT_DETAIL_PANEL,
    binding: { kind: "PlatformOperation", id: CLEAR_OBJECT_DETAIL_PANEL },
    labelKey: "panels.objectDetail.clear",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: OBJECT_TYPE,
    targetInput: "objectType",
    targetSchema,
    targetLabel: async (_host, { primaryKey }) => primaryKey,
    managementPermissions: [workbenchManagement.objectDetailsChange.id],
    availability: clearAvailability,
    inputSchema: empty,
    resultSchema: empty,
    execute({ executor }, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await clearObjectDetail(executor.owner, executor.credentials, recordTarget.primaryKey);
        return {
          kind: "success",
          data: {},
          affected: { objects: [targetIdentity(recordTarget)], objectTypes: [OBJECT_TYPE] },
        };
      });
    },
  },
];

import { z } from "zod";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelReadOperationJsonResultSchema } from "@ontomato/contracts/panel-operations";
import { EXPORT_FEEDBACK, FEEDBACK_RECORD } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { assertManagement } from "../../identity/management";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { operationTextFor, type OperationOwner } from "../product-panels/owner-operation";
import { exportFeedback, feedbackExportTimeZone } from "./feedback-export";
import { queryInputSchema } from "./feedback-panel-reads";

const inputSchema = queryInputSchema.pick({ search: true, sourceType: true, rating: true })
  .extend({ timeZone: z.string() });

const text = operationTextFor({
  "en": {
    "panels.feedback.export": "Export CSV",
    "panels.feedback.exportEmpty": "No feedback records match the current filters",
  },
  "ar": {
    "panels.feedback.export": "تصدير CSV",
    "panels.feedback.exportEmpty": "لا توجد سجلات ملاحظات تطابق عوامل التصفية الحالية",
  },
  "de": {
    "panels.feedback.export": "CSV exportieren",
    "panels.feedback.exportEmpty": "Keine Feedback-Einträge entsprechen den aktuellen Filtern",
  },
  "fr": {
    "panels.feedback.export": "Exporter en CSV",
    "panels.feedback.exportEmpty": "Aucun retour ne correspond aux filtres actuels",
  },
  "it": {
    "panels.feedback.export": "Esporta CSV",
    "panels.feedback.exportEmpty": "Nessun feedback corrisponde ai filtri attuali",
  },
  "ja": {
    "panels.feedback.export": "CSV をエクスポート",
    "panels.feedback.exportEmpty": "現在の絞り込み条件に一致するフィードバック記録はありません",
  },
  "zh-CN": {
    "panels.feedback.export": "导出 CSV",
    "panels.feedback.exportEmpty": "当前筛选条件下没有可导出的反馈记录",
  },
  "zh-TW": {
    "panels.feedback.export": "匯出 CSV",
    "panels.feedback.exportEmpty": "目前篩選條件下沒有可匯出的回饋記錄",
  },
});

export const feedbackExportOwner: OperationOwner = {
  operations: [{
    id: EXPORT_FEEDBACK,
    objectType: FEEDBACK_RECORD,
    labelKey: "panels.feedback.export",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "none" },
    permission: workbenchManagement.feedbackExport.id,
    inputSchema: cachedZodToRuntimeJsonSchema(inputSchema, { effectStrategy: "input" }),
    resultSchema: cachedZodToRuntimeJsonSchema(
      z.union([panelDownloadReceiptSchema, panelReadOperationJsonResultSchema]), { effectStrategy: "input" },
    ),
    call: { name: "exportFeedback" },
  }],
  text,
  calls: {
    writes: {},
    labels: {},
    reads: {
      async exportFeedback({ executor: { owner, credentials } }, { input }) {
        await assertManagement(workbenchManagement.feedbackExport, owner, credentials);
        const { search, sourceType, rating, timeZone } = input as z.infer<typeof inputSchema>;
        const file = await exportFeedback({
          domainId: owner.domainId,
          keyword: search || undefined,
          sourceType: sourceType === "all" ? undefined : sourceType,
          rating: rating === "all" ? undefined : rating,
          locale: credentials.locale,
          viewer: credentials,
          timeZone: feedbackExportTimeZone(timeZone),
        });
        if (file.count === 0) {
          return {
            kind: "json",
            value: { exported: 0, empty: true },
            message: text(credentials.locale, "panels.feedback.exportEmpty"),
          };
        }
        return { kind: "file", bytes: file.bytes, suggestedName: file.suggestedName, mime: file.mime };
      },
    },
  },
};

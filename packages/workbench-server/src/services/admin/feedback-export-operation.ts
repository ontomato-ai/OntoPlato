import { z } from "zod";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelReadOperationJsonResultSchema } from "@ontomato/contracts/panel-operations";
import { EXPORT_FEEDBACK, FEEDBACK_RECORD } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { tForLocale } from "../../i18n";
import { assertManagement } from "../../identity/management";
import type { PanelReadServerOperation } from "../product-panels/server-operations";
import { exportFeedback, feedbackExportTimeZone } from "./feedback-export";
import { queryInputSchema } from "./feedback-panel-reads";

const inputSchema = queryInputSchema.pick({ search: true, sourceType: true, rating: true })
  .extend({ timeZone: z.string() });

const exportFeedbackOperation: PanelReadServerOperation = {
  handlerRef: EXPORT_FEEDBACK,
  binding: { kind: "PlatformOperation", id: EXPORT_FEEDBACK },
  labelKey: "panels.feedback.export",
  kind: "action",
  effect: "read",
  batch: false,
  target: { source: "none" },
  targetType: FEEDBACK_RECORD,
  targetSchema: z.undefined(),
  managementPermissions: [workbenchManagement.feedbackExport.id],
  inputSchema,
  resultSchema: z.union([panelDownloadReceiptSchema, panelReadOperationJsonResultSchema]),
  async execute({ executor: { owner, credentials } }, { input }) {
    await assertManagement(workbenchManagement.feedbackExport, owner, credentials);
    const { search, sourceType, rating, timeZone } = inputSchema.parse(input);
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
        message: tForLocale(credentials.locale, "panels.feedback.exportEmpty"),
      };
    }
    return { kind: "file", bytes: file.bytes, suggestedName: file.suggestedName, mime: file.mime };
  },
};

export const feedbackExportOperations = [exportFeedbackOperation] as const;

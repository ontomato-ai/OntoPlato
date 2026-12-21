import { posix } from "node:path";
import { PANEL_DOWNLOAD_BASENAME_MAX_LENGTH } from "@ontomato/contracts/panel-download";
import { HttpError } from "../../utils/errors";
import { exportMarkdownPdf } from "../analysis-agent/delivery/pdf-export";
import { exportMarkdown } from "./export";
import { dataAgentReportChartTheme } from "@ontomato/design-tokens";
import { assistantService } from "./service";
import type { AssistantOwner } from "./store";

async function readReport(sessionId: string, artifactId: string, owner: AssistantOwner) {
  const artifact = await assistantService.artifact(sessionId, artifactId, owner);
  if (!artifact.path.startsWith("outputs/") || !/\.md$/i.test(artifact.path))
    throw new HttpError(404, "Report not found");
  const markdown = (await assistantService.content(sessionId, artifactId, owner)).toString("utf8");
  if (!markdown.trim()) throw new HttpError(422, "The report is empty", "EMPTY_REPORT");
  return { artifact, markdown, title: posix.basename(artifact.path).replace(/\.md$/i, "") };
}

export async function downloadAssistantReport(sessionId: string, artifactId: string, owner: AssistantOwner, locale?: string) {
  const report = await readReport(sessionId, artifactId, owner);
  const markdown = await exportMarkdown(sessionId, report.artifact.runId, report.markdown, owner, undefined, undefined, locale, dataAgentReportChartTheme);
  const bytes = await exportMarkdownPdf({ title: report.title, markdown, locale, offline: true, renderInlineCharts: true });
  const extension = ".pdf";
  const basename = report.title.replace(/[/\\\p{Cc}\p{Cs}]/gu, "_").replace(/^[.\s]+/u, "").trimEnd()
    .slice(0, PANEL_DOWNLOAD_BASENAME_MAX_LENGTH - extension.length).replace(/\p{Cs}/gu, "");
  return { bytes, fileName: `${basename || "report"}${extension}` };
}

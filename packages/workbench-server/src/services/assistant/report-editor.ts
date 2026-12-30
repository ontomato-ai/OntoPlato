import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import { knowledgeEditorFileLimit } from "@ontomato/contracts/episteme-document-editor";
import { HttpError } from "../../utils/errors";
import { knowledgeEditorBinding, resolveFileEditor } from "../episteme/document-editor";
import type { EpistemeCaller } from "../episteme/service";
import { readReportEdit, writeReportEdit } from "./report-edits";
import { assistantService } from "./service";

export const reportEditLimit = knowledgeEditorFileLimit("report.md")!;

async function editableReport(caller: EpistemeCaller, sessionId: string, artifactId: string) {
  if (caller.credentials.executionKind === "preview" ||
      caller.credentials.headers?.["X-Ontomato-Retrieval-Caller-Id"] !== undefined)
    throw new HttpError(403, "Report editing requires a conversation owner");
  const artifact = await assistantService.artifact(sessionId, artifactId, caller);
  if (!isReportArtifactPath(artifact.path)) throw new HttpError(415, "This file is not an editable report");
  if (artifact.size > reportEditLimit) throw new HttpError(413, "The report exceeds the editor size limit");
  return artifact;
}

export async function openReportEditor(caller: EpistemeCaller, sessionId: string, artifactId: string) {
  const artifact = await editableReport(caller, sessionId, artifactId);
  const binding = knowledgeEditorBinding(caller.domainId, caller.credentials.locale);
  if (!binding) throw new HttpError(503, "The file editing sandbox is unavailable");
  const [edit, component] = await Promise.all([readReportEdit(artifact), resolveFileEditor(caller, binding)]);
  const bytes = edit?.markdown ?? await assistantService.originalArtifactContent(artifact, caller);
  return { revision: edit?.revision ?? 0, content: bytes.toString("utf8"), component };
}

export async function saveReportEdit(caller: EpistemeCaller, sessionId: string, artifactId: string, revision: number, bytes: Buffer) {
  const artifact = await editableReport(caller, sessionId, artifactId);
  const binding = knowledgeEditorBinding(caller.domainId, caller.credentials.locale);
  if (!binding) throw new HttpError(503, "The file editing sandbox is unavailable");
  if (bytes.length > reportEditLimit) throw new HttpError(413, "The report exceeds the editor size limit");
  let markdown: string;
  try { markdown = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch { throw new HttpError(400, "The report must be UTF-8 Markdown"); }
  if (!markdown.trim() || markdown.includes("\0")) throw new HttpError(400, "The report must contain Markdown text");

  return writeReportEdit(artifact, revision, bytes);
}

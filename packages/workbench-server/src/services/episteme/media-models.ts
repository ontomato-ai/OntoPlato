import { knowledgeMediaFormat } from "@ontomato/contracts/episteme";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { epistemeError } from "./errors";

export async function knowledgeMediaSupport(domainId: string, userId?: string) {
  const options = await new RuntimeClient(domainId, undefined, userId).modelOptions();
  return {
    audio: options.models.some(model => model.type === "transcription" && model.name === options.transcriptionModel),
    video: options.models.some(model => model.type === "chat" && model.vision && model.name === options.knowledgeVisionModel),
  };
}

export function requireKnowledgeMedia(kind: "audio" | "video", support: Awaited<ReturnType<typeof knowledgeMediaSupport>>, locale?: string) {
  if (!support[kind]) throw epistemeError(422, kind === "audio" ? "PARSER_TRANSCRIPTION_NOT_CONFIGURED" : "PARSER_VISION_NOT_CONFIGURED", locale);
}

export async function validateKnowledgeMediaFiles(filenames: readonly string[], domainId: string, userId: string, locale?: string) {
  const formats = filenames.map(knowledgeMediaFormat).filter(format => format !== undefined);
  if (formats.length === 0) return;
  const support = await knowledgeMediaSupport(domainId, userId);
  for (const format of formats) requireKnowledgeMedia(format.kind, support, locale);
}

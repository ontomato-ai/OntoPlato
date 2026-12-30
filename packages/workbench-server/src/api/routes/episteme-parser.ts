import { timingSafeEqual } from "node:crypto";
import express, { Router } from "express";
import { z } from "zod";
import { KNOWLEDGE_FILE_MAX_BYTES, knowledgeChunkingSchema } from "@ontomato/contracts/episteme";
import { environment } from "../../config/environment";
import { HttpError } from "../../utils/errors";
import { wrap } from "../utils/agent-host";
import { epistemeError } from "../../services/episteme/errors";
import { parseEvidence } from "../../services/episteme/parse-evidence";

/** Only admitted native Actions call this private, parse-only endpoint; it performs no knowledge writes. */
export const epistemeParserRouter = Router();
epistemeParserRouter.use((req, _res, next) => {
  const expected = Buffer.from(environment.agentRuntime().queryServiceToken);
  const supplied = Buffer.from(req.header("X-Episteme-Parser-Token") ?? "");
  if (!expected.length || expected.length !== supplied.length || !timingSafeEqual(expected, supplied))
    return next(new HttpError(401, "Parser service authentication required"));
  next();
});
epistemeParserRouter.post("/", express.json({ limit: "350mb" }), wrap(async (req, res) => {
  const locale = req.header("accept-language");
  const input = z.object({ bytes: z.string().max(4 * Math.ceil(KNOWLEDGE_FILE_MAX_BYTES / 3)), filename: z.string().min(1),
    id: z.string().min(1), documentId: z.string().min(1), spaceId: z.string().min(1), domainId: z.string().min(1),
    chunking: knowledgeChunkingSchema.optional(), fileHash: z.string(), parseRevision: z.number().int().positive(),
    media: z.object({ allowTranscription: z.boolean(), userId: z.string().min(1) }).strict().optional() }).strict().parse(req.body);
  const bytes = Buffer.from(input.bytes, "base64");
  if (bytes.length > KNOWLEDGE_FILE_MAX_BYTES) throw epistemeError(413, "PARSER_FILE_LIMIT", locale);
  res.json(await parseEvidence(bytes, input.filename, input, locale, input.media));
}));

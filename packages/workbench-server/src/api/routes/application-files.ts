import express, { Router, type Request, type Response, type RequestHandler } from "express";
import { z } from "zod";
import {
  APPLICATION_FILE_MAX_BYTES, APPLICATION_FILE_RESOURCES_PATH,
  applicationFilePathSchema, applicationFilePrefixSchema, applicationFileRevisionSchema,
  applicationFileSourceSchema, applicationFileWriteOptionsSchema,
} from "@ontomato/contracts/application-files";
import { productCurrentIdParamsSchema } from "@ontomato/contracts/product-record-id";
import { context, wrap } from "../utils/agent-host";
import { HttpError } from "../../utils/errors";
import { refuseAgentExecution } from "../../utils/request-identity";
import { admitEntryViaJava } from "../../services/product-panels/java-panel-reads";
import { applicationFilesStore, type FileScope } from "../../services/application-files/store";
import { assistantService } from "../../services/assistant/service";
import { environment } from "../../config/environment";

const applicationFilesRouter = Router();
const accessQuery = z.object({ use: z.string().min(1).max(200) });
const scopeFor = (res: Response) => res.locals.applicationFileScope as FileScope;
const location = z.union([applicationFilePathSchema, applicationFilePrefixSchema.refine(value => value !== "")]);
const operationBody = z.object({ source: location, destination: location }).strict();

applicationFilesRouter.use((_req, res, next) => {
  res.set("Cache-Control", "private, no-store");
  next();
});

/** Files belong to the verified reader, never an owner or domain supplied in the request. */
applicationFilesRouter.use("/:appId", (req, res, next) => wrap(async (req, res) => {
  const { credentials, owner } = context(req);
  refuseAgentExecution(req);
  if (credentials.executionKind === "preview") throw new HttpError(422, "Personal files are unavailable in previews", "PREVIEW_WRITE_FORBIDDEN");
  const appId = productCurrentIdParamsSchema.shape.id.parse(req.params.appId);
  const { use } = accessQuery.parse(req.query);
  const admission = await admitEntryViaJava({ applicationId: appId, useId: use }, credentials);
  if (admission.status !== "ready") throw new HttpError(admission.status === "empty" ? 404 : admission.status === "forbidden" ? 403 : 502,
    "Application file access is not available", admission.status === "forbidden" ? "FILE_FORBIDDEN" : "APPLICATION_UNAVAILABLE");
  if (admission.viewer.userId !== owner.userId || admission.viewer.domainId !== owner.domainId)
    throw new HttpError(403, "Application identity does not match the reader", "FILE_FORBIDDEN");
  res.locals.applicationFileScope = { appId, userId: admission.viewer.userId, domainId: admission.viewer.domainId } satisfies FileScope;
  next();
})(req, res, next));

function mimeFor(path: string): string {
  const extension = path.toLowerCase().split(".").at(-1)!;
  return ({ json: "application/json", gltf: "model/gltf+json", glb: "model/gltf-binary", png: "image/png",
    jpg: "image/jpeg", jpeg: "image/jpeg", webp: "image/webp", gif: "image/gif", bin: "application/octet-stream",
    txt: "text/plain", ktx2: "image/ktx2" } as Record<string, string>)[extension] ?? "application/octet-stream";
}

function sendFile(req: Request, res: Response, file: Awaited<ReturnType<typeof applicationFilesStore.read>>) {
  const { metadata, bytes } = file;
  res.set({ "Content-Type": metadata.mime, "Content-Length": String(metadata.size), ETag: `"${metadata.revision}"`,
    "X-File-Metadata": encodeURIComponent(JSON.stringify(metadata)), "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'none'; sandbox" });
  if (metadata.mime === "application/octet-stream") res.set("Content-Disposition", "attachment");
  if (req.method === "HEAD") res.end();
  else res.send(bytes);
}

const rawBody = express.raw({ type: () => true, limit: APPLICATION_FILE_MAX_BYTES });
const upload: RequestHandler = (req, res, next) => rawBody(req, res, error => {
  next(error ? new HttpError((error as { type?: string }).type === "entity.too.large" ? 413 : 400,
    "Cannot read uploaded file", (error as { type?: string }).type === "entity.too.large" ? "FILE_TOO_LARGE" : "INVALID_FILE") : undefined);
});

applicationFilesRouter.get("/:appId", wrap(async (req, res) => {
  const { prefix, cursor, limit } = z.object({ prefix: applicationFilePrefixSchema.default(""), cursor: z.string().max(4096).optional(),
    limit: z.coerce.number().int().min(1).max(200).default(50) }).parse(req.query);
  res.json(await applicationFilesStore.list(scopeFor(res), prefix, cursor, limit));
}));
applicationFilesRouter.get("/:appId/stat/*", wrap(async (req, res) => {
  res.json((await applicationFilesStore.read(scopeFor(res), req.params[0], false)).metadata);
}));
applicationFilesRouter.get("/:appId/files/*", wrap(async (req, res) => {
  sendFile(req, res, await applicationFilesStore.read(scopeFor(res), req.params[0]));
}));
applicationFilesRouter.put("/:appId/files/*", upload, wrap(async (req, res) => {
  if (!Buffer.isBuffer(req.body)) throw new HttpError(400, "Upload raw bytes as application/octet-stream", "INVALID_FILE");
  const match = req.get("If-Match"), none = req.get("If-None-Match");
  if ((!match && !none) || (match && none)) throw new HttpError(428, "Specify exactly one file write condition", "FILE_PRECONDITION_REQUIRED");
  const condition = applicationFileWriteOptionsSchema.parse(match ? { ifMatch: match.replace(/^"|"$/g, "") } : { ifNoneMatch: none });
  const path = applicationFilePathSchema.parse(req.params[0]);
  const metadata = await applicationFilesStore.write(scopeFor(res), path, req.body, mimeFor(path), condition);
  res.set("ETag", `"${metadata.revision}"`).json(metadata);
}));
applicationFilesRouter.post("/:appId/resource-access", wrap(async (req, res) => {
  const { root } = z.object({ root: applicationFilePrefixSchema }).strict().parse(req.body);
  const access = await applicationFilesStore.openAccess(scopeFor(res), root);
  res.set("Cache-Control", "no-store").json({ id: access.id, expiresAt: access.expiresAt,
    baseUrl: `${environment.publicBasePath()}${APPLICATION_FILE_RESOURCES_PATH}/${access.token}/${root.split("/").map(encodeURIComponent).join("/")}` });
}));
applicationFilesRouter.delete("/:appId/resource-access/:id", wrap(async (req, res) => {
  await applicationFilesStore.revokeAccess(scopeFor(res), z.string().uuid().parse(req.params.id));
  res.sendStatus(204);
}));
applicationFilesRouter.post("/:appId/source", wrap(async (req, res) => {
  const source = applicationFileSourceSchema.parse(req.body), { owner } = context(req);
  let bytes: Buffer, mime: string;
  if (source.kind === "attachment") {
    const input = await assistantService.input(source.sessionId, source.path, owner);
    bytes = input.bytes; mime = input.mediaType;
  } else {
    const info = await assistantService.artifact(source.sessionId, source.artifactId, owner);
    if (info.size > APPLICATION_FILE_MAX_BYTES) throw new HttpError(413, "Source file exceeds the file limit", "FILE_TOO_LARGE");
    bytes = await assistantService.content(source.sessionId, source.artifactId, owner); mime = info.mediaType;
  }
  if (bytes.length > APPLICATION_FILE_MAX_BYTES) throw new HttpError(413, "Source file exceeds the file limit", "FILE_TOO_LARGE");
  res.set({ "Content-Type": mime, "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    "Content-Disposition": "attachment", "Content-Security-Policy": "default-src 'none'; sandbox" }).send(bytes);
}));
for (const op of ["copy", "move"] as const) {
  applicationFilesRouter.post(`/:appId/${op}`, wrap(async (req, res) => {
    const { source, destination } = operationBody.parse(req.body);
    await applicationFilesStore.transfer(scopeFor(res), source, destination, op === "move");
    res.sendStatus(204);
  }));
}
applicationFilesRouter.post("/:appId/remove", wrap(async (req, res) => {
  const input = z.object({ path: location, recursive: z.boolean().default(false), ifMatch: applicationFileRevisionSchema.optional() }).strict().parse(req.body);
  await applicationFilesStore.remove(scopeFor(res), input.path, input.recursive, input.ifMatch);
  res.sendStatus(204);
}));

/** A directory-scoped read capability is the only authorization accepted by this endpoint. */
export const applicationFileResourcesRouter = Router();
applicationFileResourcesRouter.get("/:token/*", wrap(async (req, res) => {
  const token = z.string().regex(/^[A-Za-z0-9_-]{43}$/).parse(req.params.token);
  sendFile(req, res, await applicationFilesStore.resource(token, req.params[0]));
}));
export { applicationFilesRouter };

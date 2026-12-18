import type { Request } from "express";
import { z } from "zod";
import { productCurrentIdParamsSchema } from "@ontomato/contracts/product-record-id";
import { context } from "./agent-host";
import { HttpError } from "../../utils/errors";
import { refuseAgentExecution } from "../../utils/request-identity";
import { admitEntryViaJava } from "../../services/product-panels/java-panel-reads";

const accessQuery = z.object({ use: z.string().min(1).max(200) });

/**
 * The signed-in reader of a registered application entry, for the reader's own application data.
 * The application comes from the admitted entry, never from an owner or domain supplied in the request;
 * previews and agent runs cannot reach a person's data.
 */
export async function admitApplicationReader(req: Request, forbiddenCode: string) {
  const { credentials, owner } = context(req);
  refuseAgentExecution(req);
  if (credentials.executionKind === "preview")
    throw new HttpError(422, "Personal application data is unavailable in previews", "PREVIEW_WRITE_FORBIDDEN");
  const appId = productCurrentIdParamsSchema.shape.id.parse(req.params.appId);
  const { use } = accessQuery.parse(req.query);
  const admission = await admitEntryViaJava({ applicationId: appId, useId: use }, credentials);
  if (admission.status !== "ready") throw new HttpError(admission.status === "empty" ? 404 : admission.status === "forbidden" ? 403 : 502,
    "Application access is not available", admission.status === "forbidden" ? forbiddenCode : "APPLICATION_UNAVAILABLE",
    undefined, { source: "java", params: admission.params });
  if (admission.viewer.userId !== owner.userId || admission.viewer.domainId !== owner.domainId)
    throw new HttpError(403, "Application identity does not match the reader", forbiddenCode);
  return { appId, userId: admission.viewer.userId, domainId: admission.viewer.domainId };
}

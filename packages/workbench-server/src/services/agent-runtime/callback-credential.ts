import {
  createCipheriv,
  createDecipheriv,
  createHash,
  randomBytes,
} from "node:crypto";
import { z } from "zod";
import type { RequestHandler } from "express";
import type { RuntimeRun } from "@ontomato/contracts/agent-runtime";
import { environment } from "../../config/environment";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { isQueryRuntimeGrant } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import type { AuthenticatedRequest } from "../../utils/request-identity";

export const executionCallbackPurpose = z.enum(["workbench", "ontology", "authoring", "panels", "retrieval", "knowledge-submit", "knowledge"]);
const scopeSchema = z.discriminatedUnion("purpose", [
  z.object({ purpose: z.literal("execution"), capability: executionCallbackPurpose }).strict(),
  z.object({ purpose: z.literal("governance"), sessionId: z.string().uuid() }).strict(),
  z.object({
    purpose: z.literal("presentation"),
    host: z.enum(["workbench"]),
    sessionId: z.string().uuid(),
    viewId: z.string().uuid(),
  }).strict(),
  z.object({ purpose: z.literal("diagnosis-evidence") }).strict(),
]);
export type CallbackScope = z.infer<typeof scopeSchema>;

const claimsSchema = z
  .object({
    scope: scopeSchema,
    runId: z.string().uuid(),
    token: z.string(),
    apiKey: z.string(),
  })
  .strict();
function key() {
  const value = environment.agentRuntime().token;
  if (!value) throw new Error("Runtime service credential is not configured");
  return createHash("sha256")
    .update("workbench-callback-v2\0" + value)
    .digest();
}
/** Sealed user delegation: a worker receives only a run-scoped callback capability. */
export function callbackCredential(input: z.infer<typeof claimsSchema>) {
  const claims = claimsSchema.parse(input),
    nonce = randomBytes(12),
    cipher = createCipheriv("aes-256-gcm", key(), nonce);
  const ciphertext = Buffer.concat([
    cipher.update(JSON.stringify(claims), "utf8"),
    cipher.final(),
  ]);
  return {
    kind: "bearer" as const,
    value:
      "wbc2." +
      Buffer.concat([nonce, cipher.getAuthTag(), ciphertext]).toString(
        "base64url",
      ),
  };
}
export interface RuntimeCallback { runId: string; businessGrant?: string; run?: RuntimeRun }

export const presentationHostPaths = {
  workbench: "/api/assistant",
} as const;

function permits(scope: CallbackScope, runId: string, path: string): boolean {
  switch (scope.purpose) {
    case "execution": {
      const endpoint = `/api/assistant/executions/${runId}/${scope.capability}`;
      return ["retrieval", "knowledge-submit", "knowledge"].includes(scope.capability) ? path === endpoint : path.startsWith(endpoint + "/");
    }
    case "governance":
      return path === `/api/assistant/sessions/${scope.sessionId}/governance-window`;
    case "presentation":
      return path === `${presentationHostPaths[scope.host]}/sessions/${scope.sessionId}/runs/${runId}/presentation-call/${scope.viewId}`;
    case "diagnosis-evidence":
      return path.startsWith("/api/observe/evidence/");
  }
}

/** Installed before ordinary authentication, which still verifies the delegated user. */
export const unwrapCallbackCredential: RequestHandler = (req, res, next) => {
  const auth = req.header("X-Ontomato-Callback-Credential") ?? (typeof req.headers.tk === "string" ? req.headers.tk : "");
  if (auth.startsWith("wbc1.")) return next(new HttpError(401, "Expired runtime callback credential"));
  if (!auth.startsWith("wbc2.")) return next();
  try {
    const bytes = Buffer.from(auth.slice("wbc2.".length), "base64url"),
      decipher = createDecipheriv("aes-256-gcm", key(), bytes.subarray(0, 12));
    decipher.setAuthTag(bytes.subarray(12, 28));
    const claims = claimsSchema.parse(
      JSON.parse(
        Buffer.concat([
          decipher.update(bytes.subarray(28)),
          decipher.final(),
        ]).toString(),
      ),
    );
    if (
      !permits(claims.scope, claims.runId, req.path) ||
      req.header("X-Ontomato-Run-Id") !== claims.runId
    )
      throw new Error("Wrong callback scope");
    const businessGrant = req.header("tk");
    res.locals.runtimeCallback = { runId: claims.runId, ...(isQueryRuntimeGrant(businessGrant) && { businessGrant }) };
    delete req.headers["x-ontomato-callback-credential"];
    delete req.headers.authorization;
    delete req.headers.tk;
    delete req.headers["x-api-key"];
    if (claims.token) req.headers.tk = claims.token;
    if (claims.apiKey) req.headers["x-api-key"] = claims.apiKey;
    next();
  } catch {
    next(new HttpError(401, "Invalid or expired runtime callback credential"));
  }
};

/**
 * Single active-run gate for every sealed runtime callback (execution, governance, presentation, diagnosis evidence).
 * Runs after authentication so domainId is verified, and checks only whether the run itself is still running;
 * route-specific ownership rules remain with each route.
 */
export const requireActiveRuntimeCallback: RequestHandler = async (req, res, next) => {
  const callback = res.locals.runtimeCallback as RuntimeCallback | undefined;
  if (!callback) return next();
  const authReq = req as AuthenticatedRequest;
  if (!authReq.domainId) {
    return next(new HttpError(409, "Execution is closed", "RUN_CLOSED"));
  }
  try {
    const { run } = await new RuntimeClient(authReq.domainId, undefined, authReq.userId).run(callback.runId);
    if (run.status !== "running") {
      return next(new HttpError(409, "Execution is closed", "RUN_CLOSED"));
    }
    callback.run = run;
    next();
  } catch (error) {
    if (error instanceof HttpError && error.status === 404) {
      return next(new HttpError(409, "Execution is closed", "RUN_CLOSED"));
    }
    next(error);
  }
};

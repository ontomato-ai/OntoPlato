import { z } from "zod";
import { formFieldErrorSchema } from "@ontomato/contracts/form-fields";
import { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import { HttpError } from "../../utils/errors";
import { BackendResponseError } from "../../utils/backend-client";
import { normalizeErrorBody, normalizeUpstreamErrorResponse } from "../../utils/error-normalizer";
import { httpRefusal, safeRefusalProblem } from "./local-operations";
import type { PanelOwnerReceipt } from "./owner-operation";
import type {
  PanelOperationHost, PanelOperationTarget, SinglePanelOperationOutcome,
} from "./server-operations";

export const ownerEnvelopeSchema = z.object({
  success: z.boolean(),
  message: z.string().nullish(),
  data: z.unknown().optional(),
}).passthrough();

const ownerRefusalCodeSchema = z.string().min(1).max(200).optional();
/** A refusal of values at form fields names them as a form read does. */
const ownerFieldErrorsSchema = z.array(formFieldErrorSchema).optional();

export type DataQueryOperationHost = Pick<PanelOperationHost, "request">;

export type OwnerAuthErrorPolicy = "preserve" | "forbiddenHttpError";

function ownerResponseProblem(response: Response, payload: unknown) {
  return safeRefusalProblem(normalizeErrorBody(payload, {
    status: response.status,
    source: "java",
    correlationId: response.headers.get("x-correlation-id") ?? response.headers.get("x-request-id") ?? undefined,
  }));
}

async function readOwnerProblem(response: Response) {
  return safeRefusalProblem(await normalizeUpstreamErrorResponse(response, { source: "java" }));
}

export async function requestOwnerPost(host: DataQueryOperationHost, path: string, body: unknown,
  options?: { headers?: Record<string, string>; authErrors?: OwnerAuthErrorPolicy },
) {
  const response = await host.request(`${DATA_QUERY_GATEWAY}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...options?.headers },
    body: JSON.stringify(body),
  });
  if (options?.authErrors === "forbiddenHttpError" && response.status === 403)
    throw new BackendResponseError(response.status, await response.text(), response.headers);
  if (options?.authErrors === "preserve" && (response.status === 401 || response.status === 403)) {
    const problem = await readOwnerProblem(response);
    throw new HttpError(response.status, problem.message ?? `Owner request failed: ${path}`, problem.code, undefined, {
      source: "java", problem, params: problem.params,
    });
  }
  return response;
}

/** Reads a strict PanelOwnerReceipt from an owner HTTP response, preserving non-receipt 403 and transport errors. */
export async function readOwnerReceipt(response: Response, path: string): Promise<PanelOwnerReceipt> {
  if (!response.ok) {
    const jsonContent = response.headers.get("content-type")?.includes("json") ?? false;
    if (response.status >= 500 && !jsonContent) {
      throw new HttpError(response.status, `Owner request failed: ${path}`, "OWNER_UNAVAILABLE");
    }
    const raw = await response.text();
    if (raw.trim().startsWith("{")) {
      try {
        const body: unknown = JSON.parse(raw);
        const parsed = panelOwnerReceiptSchema.safeParse(body);
        if (parsed.success) {
          if (parsed.data.kind === "success") {
            throw new HttpError(response.status, "An unsuccessful owner response carried a success receipt", "OWNER_UNAVAILABLE");
          }
          return parsed.data.error
            ? { ...parsed.data, error: ownerResponseProblem(response, parsed.data.error) }
            : parsed.data;
        }
        if (response.status === 403) {
          const problem = ownerResponseProblem(response, body);
          if (problem.code === "MANAGEMENT_FORBIDDEN") {
            return { kind: "refusal", code: problem.code, message: problem.message ?? `Owner request failed: ${path}`, error: problem };
          }
        }
      } catch (error) {
        if (error instanceof HttpError) throw error;
        // Fall through to status-specific transport error for malformed bodies.
      }
    }
    if (response.status === 403) throw new BackendResponseError(response.status, raw, response.headers);
    throw new HttpError(response.status, `Owner request failed: ${path}`, "OWNER_UNAVAILABLE");
  }
  return panelOwnerReceiptSchema.parse(await response.json());
}

const ownerCodeSchema = z.object({ error: z.object({ code: z.string(), message: z.string() }) });
const ownerReadSuccess = ownerEnvelopeSchema.extend({ success: z.literal(true) });

/** Reads a success envelope from an owner whose non-success HTTP body carries its error code. */
export function ownerCodeRead(host: DataQueryOperationHost, path: string, body: unknown, authErrors?: OwnerAuthErrorPolicy) {
  return ownerReadPost(host, path, body, { httpErrors: "ownerCode", authErrors });
}

export async function ownerGet<Envelope>(
  host: DataQueryOperationHost, path: string, schema: z.ZodType<Envelope>,
): Promise<Envelope> {
  const response = await host.request(`${DATA_QUERY_GATEWAY}${path}`, { method: "GET" });
  if (response.status === 403) throw new BackendResponseError(response.status, await response.text(), response.headers);
  if (!response.ok) throw new HttpError(response.status, `Owner request failed: ${path}`, "OWNER_UNAVAILABLE");
  return schema.parse(await response.json());
}

export async function ownerPost<Envelope>(
  host: DataQueryOperationHost, path: string, body: unknown, schema: z.ZodType<Envelope>,
  authErrors?: OwnerAuthErrorPolicy, headers?: Record<string, string>,
): Promise<Envelope> {
  const response = await requestOwnerPost(host, path, body, { authErrors, headers });
  if (response.status === 403)
    throw new BackendResponseError(response.status, await response.text(), response.headers);
  if (!response.ok) throw new HttpError(response.status, `Owner request failed: ${path}`, "OWNER_UNAVAILABLE");
  return schema.parse(await response.json());
}

type OwnerReadFailure = { authErrors?: OwnerAuthErrorPolicy } & (
  | { httpErrors: "ownerCode" }
  | { httpErrors?: "ownerRead"; code: string; unavailable: string }
);

export async function ownerReadPost(host: DataQueryOperationHost, path: string, input: unknown,
  failure: OwnerReadFailure): Promise<unknown> {
  const response = await requestOwnerPost(host, path, input, { authErrors: failure.authErrors });
  if (response.status === 403 && failure.httpErrors !== "ownerRead")
    throw new BackendResponseError(response.status, await response.text(), response.headers);
  if (failure.httpErrors === "ownerCode") {
    const payload: unknown = await response.json();
    if (!response.ok) {
      const { error } = ownerCodeSchema.parse(payload);
      throw new HttpError(response.status, error.message, error.code);
    }
    return ownerReadSuccess.parse(payload).data;
  }
  if (!response.ok) {
    const problem = await readOwnerProblem(response);
    const code = response.status === 403 && problem.code === "MANAGEMENT_FORBIDDEN" ? problem.code : failure.code;
    const detail = response.status === 403 || problem.detail?.startsWith("{") ? undefined : problem.detail;
    throw new HttpError(response.status, problem.message ?? detail ?? failure.unavailable, code, undefined, {
      source: "java", problem, params: problem.params,
    });
  }
  const payload: unknown = await response.json();
  const envelope = ownerEnvelopeSchema.parse(payload);
  if (!envelope.success) {
    const code = typeof envelope.code === "string" && envelope.code ? envelope.code : failure.code;
    throw new HttpError(404, envelope.message ?? failure.unavailable, code);
  }
  return envelope.data;
}

/** A save writes the chosen target: an existing id must match, and a new object carries none. */
export function valuesForTarget(target: PanelOperationTarget, values: Record<string, unknown>,
  messages?: { draft: string; existing: string }): Record<string, unknown> {
  if (target.kind === "draft") {
    if (Object.hasOwn(values, "id"))
      throw new HttpError(400, messages?.draft ?? "A new object cannot carry an id", "TARGET_ID_MISMATCH");
    return values;
  }
  if (Object.hasOwn(values, "id") && values.id !== target.primaryKey)
    throw new HttpError(400, messages?.existing ?? "The values name another object", "TARGET_ID_MISMATCH");
  return { ...values, id: target.primaryKey };
}

/** The objects a write changed and the types whose lists and counts follow it. */
export const affected = (objectType: string, primaryKey: string, objectTypes: string[]) => ({
  objects: [{ objectType, primaryKey }], objectTypes,
});

/**
 * Only an explicit owner code classifies a negative write receipt as a refusal; a refusal of values at form fields keeps
 * the owner's field errors.
 */
export function ownerWriteFailure(
  envelope: z.infer<typeof ownerEnvelopeSchema>, failureCode: string, fallbackMessage: string,
  httpError?: BackendResponseError,
): Extract<SinglePanelOperationOutcome, { kind: "refusal" | "failure" }> {
  const code = ownerRefusalCodeSchema.parse(envelope.code);
  const message = httpError ? httpError.problem?.message ?? fallbackMessage : envelope.message ?? fallbackMessage;
  if (code === undefined) return { kind: "failure", code: failureCode, message };
  const errors = ownerFieldErrorsSchema.parse(envelope.errors);
  const refusal = httpError ? httpRefusal(httpError, code) : { kind: "refusal" as const, code, message };
  return { ...refusal, ...(errors && { errors }) };
}

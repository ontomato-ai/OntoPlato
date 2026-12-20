import { errorBodyParamsSchema } from "@ontomato/contracts/error-body";
import { z } from "zod";
import { firstPublicationOptionsSchema, type FirstPublicationAccess, type FirstPublicationOptions } from "@ontomato/contracts/object-publication";
import {
  objectPermissionSummariesResponseSchema,
  type ObjectPermissionKind,
  type ObjectPermissionSummary,
} from "@ontomato/contracts/object-policy-access";
import { config } from "../../config/application";
import { isQueryRuntimeGrant, type AssistantCredentials } from "../../utils/assistant-credentials";
import { backendPost } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { productDefinitionOwnerHeaders } from "./service-authentication";

export type ObjectKind = "AGENT" | "PANEL" | "PROJECTION" | "COMPONENT" | "METRIC" | "READ_FUNCTION" | "WRITE_FUNCTION" | "TRIGGER" | "SKILL" | "APPLICATION";
export type ObjectVerb = "USE" | "VIEW" | "EDIT";
export interface ObjectDefinition {
  target: { domainId: string; kind: ObjectKind; id: string };
  ownerFacts: { ownerId: string | null; state: "DRAFT" | "PUBLISHED"; coauthorIds?: string[] };
}
export type ObjectDecisionRequest = (ObjectDefinition & { verb: ObjectVerb }) | { save: ObjectKind };

type CatalogueObjectKind = Extract<ObjectKind, "PANEL" | "PROJECTION" | "COMPONENT" | "AGENT">;
export const objectVisibilityRangeSchema = z.object({
  authorId: z.string().nullable(),
  objectIds: z.array(z.string()),
  all: z.boolean(),
});
export type ObjectVisibilityRange = z.infer<typeof objectVisibilityRangeSchema>;

export const objectDecisionSchema = z.discriminatedUnion("allowed", [
  z.object({ allowed: z.literal(true) }),
  z.object({ allowed: z.literal(false), code: z.string(), reason: z.string(), params: errorBodyParamsSchema.optional() }),
]);
export type Decision = z.infer<typeof objectDecisionSchema>;

function requireOrdinaryObjectCredential(credentials: AssistantCredentials) {
  if (isQueryRuntimeGrant(credentials.token || credentials.headers?.tk))
    throw new HttpError(401, "Normal user authentication is required.");
}

async function post(path: string, body: unknown, credentials: AssistantCredentials): Promise<unknown> {
  const result = await backendPost(
    `object-authorization-${path}`, `${config.dataQuery.baseUrl}/authorization/objects/${path}`,
    body, { headers: productDefinitionOwnerHeaders(credentials), retries: 1 },
  );
  if (result.text.length) return JSON.parse(result.text);
}

export async function decideObjects(requests: readonly ObjectDecisionRequest[], credentials: AssistantCredentials): Promise<Decision[]> {
  requireOrdinaryObjectCredential(credentials);
  const decisions: Decision[] = [];
  for (let offset = 0; offset < requests.length; offset += 200) {
    const batch = requests.slice(offset, offset + 200);
    const result = z.object({ decisions: z.array(objectDecisionSchema).length(batch.length) })
      .parse(await post("decide-batch", { requests: batch }, credentials));
    decisions.push(...result.decisions);
  }
  return decisions;
}

export async function readObjectRanges<V extends ObjectVerb>(
  kind: CatalogueObjectKind, verbs: readonly V[], credentials: AssistantCredentials,
): Promise<Record<V, ObjectVisibilityRange>> {
  requireOrdinaryObjectCredential(credentials);
  const result = await post("read-ranges", { kind, verbs }, credentials);
  const shape = Object.fromEntries(verbs.map(verb => [verb, objectVisibilityRangeSchema])) as Record<V, typeof objectVisibilityRangeSchema>;
  return z.object({ ranges: z.object(shape) }).parse(result).ranges as Record<V, ObjectVisibilityRange>;
}

/** Build the domain-row predicate. The owner query supplies the domain restriction and SQL column references. */
export function objectVisibilitySql(
  range: ObjectVisibilityRange, columns: { ownerId: string; id: string }, values: unknown[],
): string {
  if (range.all) return "TRUE";
  const terms: string[] = [];
  if (range.authorId !== null) terms.push(`(${columns.ownerId} IS NOT NULL AND ${columns.ownerId} = $${values.push(range.authorId)})`);
  if (range.objectIds.length) terms.push(`${columns.id} = ANY($${values.push(range.objectIds)}::text[])`);
  return terms.length ? `(${terms.join(" OR ")})` : "FALSE";
}

export async function decideObject(request: ObjectDecisionRequest, credentials: AssistantCredentials): Promise<Decision> {
  const [decision] = await decideObjects([request], credentials);
  return decision;
}

export function requireAllowed(decision: Decision, presentation?: { message: string; code?: string }) {
  if (!decision.allowed) {
    const { params } = decision;
    throw new HttpError(403, presentation?.message ?? decision.reason, presentation?.code ?? decision.code, undefined, {
      source: "java",
      ...(params && Object.keys(params).length > 0 && { params }),
    });
  }
}

export async function requireObject(request: ObjectDecisionRequest, credentials: AssistantCredentials) {
  requireAllowed(await decideObject(request, credentials));
}

export async function readFirstPublicationOptions(credentials: AssistantCredentials): Promise<FirstPublicationOptions> {
  requireOrdinaryObjectCredential(credentials);
  return firstPublicationOptionsSchema.parse(await post("first-publication-options", {}, credentials));
}

export async function writeFirstPublication(
  definition: ObjectDefinition, access: FirstPublicationAccess, credentials: AssistantCredentials,
) {
  return z.object({ granted: z.boolean() })
    .parse(await post("first-publication", { ...definition, access }, credentials));
}

export async function retireObject(definition: ObjectDefinition, credentials: AssistantCredentials) {
  await post("retire", definition, credentials);
}

export interface ObjectPermissionSummaryTargetInput {
  kind: ObjectPermissionKind;
  id: string;
  name?: string;
  ownerFacts?: { ownerId: string | null; state: "DRAFT" | "PUBLISHED"; coauthorIds?: string[] };
}

export async function readObjectPermissionSummaries(
  items: readonly ObjectPermissionSummaryTargetInput[],
  credentials: AssistantCredentials,
): Promise<ObjectPermissionSummary[]> {
  if (!items.length) return [];
  requireOrdinaryObjectCredential(credentials);
  const response = objectPermissionSummariesResponseSchema.parse(await post("summaries", { items }, credentials));
  return response.items;
}

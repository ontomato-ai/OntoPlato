import type { KnowledgeObjectRef } from "@ontomato/contracts/episteme";
import { definitionCondition } from "@ontomato/contracts/business-definitions";
import { config } from "../../config/application";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { backendPost, buildBackendHeaders } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { readDefinition } from "../business-definitions/definitions";
import type { ProductOwner } from "../product-governance/service-authentication";

/** Walk a published business Definition using the caller's governed primary key and keyset pages. */
export async function resolveKnowledgeDefinitionScope(
  owner: ProductOwner,
  credentials: AssistantCredentials,
  definitionId: string,
  parameters: Record<string, unknown>,
  maxObjects = 10000,
): Promise<{ definitionId: string; revision: number; objects: KnowledgeObjectRef[] }> {
  if (!Number.isSafeInteger(maxObjects) || maxObjects < 1 || maxObjects > 10000) {
    throw new HttpError(400, "Invalid scope limit", "KNOWLEDGE_SCOPE_LIMIT_INVALID");
  }
  const definition = await readDefinition(owner, definitionId);
  if (definition.objectType.startsWith("platform:")) {
    throw new HttpError(422, "A knowledge scope requires a business object Definition", "KNOWLEDGE_SCOPE_UNSUPPORTED");
  }
  let predicate: ReturnType<typeof definitionCondition>;
  try { predicate = definitionCondition(definition, parameters); }
  catch {
    throw new HttpError(400, "Invalid Definition parameters", "INVALID_DEFINITION_PARAMETER");
  }
  const headers = buildBackendHeaders(credentials.token, undefined, credentials.locale, credentials.apiKey, credentials.headers);
  const schema = JSON.parse((await backendPost("knowledge-scope-schema", config.dataQuery.baseUrl + "/ontology/query/schema",
    { classNames: [definition.objectType] }, { headers, retries: 1 })).text);
  const object = schema.classes?.find((item: { className: string }) => item.className === definition.objectType);
  const primaryKey = object?.attrs?.find((attribute: { primaryKey?: boolean }) => attribute.primaryKey === true)?.name;
  if (!primaryKey) {
    throw new HttpError(409, "Definition requires an accessible primary key", "DEFINITION_SCHEMA_CHANGED");
  }
  const objects: KnowledgeObjectRef[] = [];
  const seen = new Set<string>();
  let after: string | undefined;
  for (;;) {
    const conditions = [predicate, after === undefined ? undefined : { field: primaryKey, operator: ">", value: after }]
      .filter(value => value !== undefined);
    const properties = conditions.length === 1 ? conditions[0] : { operator: "logic", and: conditions };
    const count = Math.min(50, maxObjects - objects.length + 1);
    const result = JSON.parse((await backendPost("knowledge-scope-query", config.dataQuery.baseUrl + "/ontology/query/execute-dsl", {
      dsl: { answer: { steps: [{
        graph: { pattern_logic: "and", patterns: [{
          objects: [{ idx: 0, variable: "member", class: definition.objectType,
            ...(conditions.length ? { conditions: { properties } } : {}) }], relationship: [],
        }] },
        output: { to_user: true, fields: [{ variable: "member", field: primaryKey, as: "objectId" }],
          sort: { fields: [{ variable: "member", field: primaryKey, order: "asc" }] }, limit: { count } },
      }] } },
    }, { headers, retries: 1 })).text);
    if (result.success === false || result.error) {
      throw new HttpError(400, "Definition query failed", "DEFINITION_QUERY_FAILED");
    }
    if (result.truncated === true || result.data?.[0]?.truncated === true) {
      throw new HttpError(422, "Definition scope was truncated", "DEFINITION_INCOMPLETE");
    }
    const rows = result.data?.[0]?.answer;
    if (!Array.isArray(rows) || rows.length > count) {
      throw new HttpError(502, "Invalid Definition scope response", "INVALID_DEFINITION_RESPONSE");
    }
    for (const row of rows) {
      if (!row || typeof row.objectId !== "string" || !row.objectId || seen.has(row.objectId)) {
        throw new HttpError(502, "Invalid or repeated object identity", "INVALID_DEFINITION_RESPONSE");
      }
      seen.add(row.objectId);
      objects.push({ domainId: owner.domainId, className: definition.objectType, objectId: row.objectId });
    }
    if (objects.length > maxObjects) {
      throw new HttpError(422, "Definition scope exceeds the configured limit", "KNOWLEDGE_SCOPE_TOO_LARGE");
    }
    if (rows.length < count) break;
    after = objects[objects.length - 1].objectId;
  }
  return { definitionId, revision: definition.revision, objects };
}

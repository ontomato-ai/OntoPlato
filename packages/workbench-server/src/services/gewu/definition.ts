import { z } from "zod";

export const GEWU_KIND = "gewu-modeling";
export const GEWU_ENTRY = {
  applicationId: "gewu",
  useId: "gewu-modeling",
  panelId: "builtin-product-gewu-modeling",
} as const;

const id = z.number().int().positive().max(2147483647);
const scope = { project_id: id, ontology_id: id };
const source = { ...scope, datasource_id: id };
const draft = { ...scope, draft_id: z.string().uuid() };

// Keep the named operation contract closed. No forwarded URL, credentials or actor fields.
export const modelingOperation = z.discriminatedUnion("operation", [
  z.object({ operation: z.literal("modeling_context") }).strict(),
  z.object({ operation: z.literal("read_graph_layout"), ...scope,
    view_key: z.string().max(200).regex(/^(?:default|gewu-working|manual-union-v1-[^\s/]+)$/) }).strict(),
  z.object({ operation: z.literal("read_composition_drafts"), ...scope }).strict(),
  z.object({ operation: z.literal("read_ontology_model"), ...scope }).strict(),
  z.object({ operation: z.literal("read_field_mappings"), ...scope }).strict(),
  z.object({ operation: z.literal("manual_modeling_draft"), ...source }).strict(),
  z.object({ operation: z.literal("direct_mapping_proposal"), ...source }).strict(),
  z.object({ operation: z.literal("read_modeling_draft"), ...draft }).strict(),
  z.object({ operation: z.literal("preview_modeling_draft"), ...draft }).strict(),
  z.object({
    operation: z.literal("save_modeling_draft"),
    ...draft,
    expected_revision: z.number().int().min(0).max(2147483646),
    confirmed: z.literal(true),
    payload: z.object({
      objects: z.array(z.record(z.string(), z.unknown())).min(1).max(500),
      domains: z.array(z.record(z.string(), z.unknown())).optional(),
      include_relationships: z.boolean().optional(),
      scope_hash: z.string().max(256).optional(),
    }).strict(),
  }).strict(),
]);

export type ModelingOperation = z.infer<typeof modelingOperation>;
// The callback, not tool input, binds the session and run to an isolated project.
export const agentOperation = z.discriminatedUnion("operation", [
  z.object({ operation: z.literal("modeling_context") }).strict(),
  z.object({ operation: z.literal("read_session_draft") }).strict(),
  z.object({ operation: z.literal("preview_session_draft") }).strict(),
  z.object({
    operation: z.literal("generate_session_draft"),
    datasource_id: id,
    table_names: z.array(z.string().trim().min(1).max(255)).min(1).max(20),
    decision: z.enum(["core_object", "event_or_fact_object"]),
    reason: z.string().trim().min(1).max(1000),
    scope_hash: z.string().min(1).max(256),
    expected_revision: z.number().int().min(0).max(2147483646),
  }).strict(),
]);
export type AgentOperation = z.infer<typeof agentOperation>;

const registeredFunctions = [
  "modeling_context", "read_graph_layout", "read_composition_drafts", "read_ontology_model",
  "read_field_mappings", "manual_modeling_draft", "direct_mapping_proposal", "read_modeling_draft",
  "preview_modeling_draft", "read_session_draft", "preview_session_draft",
] as const;
const registeredActions = ["save_modeling_draft", "generate_session_draft"] as const;
type RegisteredOperationName = (ModelingOperation | AgentOperation)["operation"];

/** The named Workbench Function/Action registry used by both the panel and agent callback routes. */
export const modelingOperationRegistry = Object.freeze({
  ...Object.fromEntries(registeredFunctions.map(name => [name, { kind: "Function" as const }])),
  ...Object.fromEntries(registeredActions.map(name => [name, { kind: "Action" as const }])),
}) as Readonly<Record<RegisteredOperationName, { kind: "Function" | "Action" }>>;

export const modelingCapabilities = Object.freeze(Object.fromEntries(
  Object.entries(modelingOperationRegistry).map(([name, definition]) => [name, definition.kind]),
)) as Readonly<Record<RegisteredOperationName, "Function" | "Action">>;

export function registeredModelingOperation(name: string) {
  return Object.hasOwn(modelingOperationRegistry, name)
    ? modelingOperationRegistry[name as RegisteredOperationName]
    : undefined;
}

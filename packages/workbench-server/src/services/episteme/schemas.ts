import { z } from "zod";
const object = z.record(z.unknown());
export const epistemeSearchSchema = z.object({
  query: z.string().trim().min(1).max(4000), space_id: z.string().min(1),
  mode: z.enum(["keyword", "vector", "hybrid"]).default("hybrid"), limit: z.number().int().min(1).max(50).default(10),
  object_ids: z.array(z.string()).max(10000).optional(), object_type: z.string().optional(),
  state: z.enum(["active", "draft", "offline"]).default("active"),
  definitionId: z.string().optional(), parameters: object.optional(),
  document_type: z.string().optional(), from: z.string().datetime().optional(), to: z.string().datetime().optional(),
}).strict();
export const epistemeMetadataSchema = z.object({ space_id: z.string().min(1), title: z.string().min(1).max(500), document_id: z.string().optional(),
  activate: z.boolean().default(true),
  owner_id: z.string().min(1).optional(),
  document_type: z.string().max(100).optional(), labels: z.array(z.string().max(100)).max(30).default([]),
  effective_from: z.string().datetime().optional(), effective_to: z.string().datetime().optional(), review_at: z.string().datetime().optional(),
}).strict();

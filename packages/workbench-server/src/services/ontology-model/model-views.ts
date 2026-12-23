import { z } from "zod";
import { formFieldErrorSchema } from "@ontomato/contracts/form-fields";

/** The owner's typed views of the three model objects, as `OntologyModelController` answers them. */
export const objectTypeViewSchema = z.object({
  className: z.string(),
  showName: z.string(),
  displayLabel: z.string().min(1),
  classDesc: z.string(),
  attributeCount: z.number(),
  businessKeyCount: z.number(),
  relationshipCount: z.number(),
  primaryKey: z.object({
    status: z.string(),
    count: z.number().int().nonnegative(),
    name: z.string().optional(),
    showName: z.string().optional(),
  }).strict(),
  searchableAttributes: z.array(z.string()).optional(),
  owner: z.string().optional(),
  synonyms: z.string().optional(),
  modelTier: z.string().optional(),
  coreLocked: z.boolean().optional(),
  capabilityTags: z.string().optional(),
  lifecycleNotes: z.string().optional(),
  designDecisions: z.string().optional(),
}).strict();

/** One declared option value: the value itself, the name shown for it, and its semantic tone when it has one. */
export const attributeOptionSchema = z.object({
  value: z.union([z.string(), z.number()]),
  label: z.string().min(1),
  tone: z.enum(["default", "info", "success", "warning", "danger"]).optional(),
}).strict();
export type AttributeOption = z.infer<typeof attributeOptionSchema>;

export const attributeViewSchema = z.object({
  className: z.string(),
  name: z.string(),
  showName: z.string(),
  type: z.string(),
  attrDesc: z.string(),
  enable: z.boolean(),
  businessKey: z.boolean(),
  primaryKey: z.boolean(),
  /** Omitted when the attribute declares no option values. */
  options: z.array(attributeOptionSchema).optional(),
}).strict();

export type ObjectTypeView = z.infer<typeof objectTypeViewSchema>;
export type AttributeView = z.infer<typeof attributeViewSchema>;

/** The owner's answer for a refused request, as the controller's error handler shapes it. */
export const modelErrorSchema = z.object({
  error: z.object({
    code: z.string(),
    message: z.string(),
    fields: z.array(formFieldErrorSchema).optional(),
  }).passthrough(),
});

/** The owner's label of each field of the three model objects in the reader's language, by field key. */
export const fieldLabelsSchema = z.object({
  objectType: z.record(z.string()),
  attribute: z.record(z.string()),
  relationship: z.record(z.string()),
}).strict();
export type FieldLabels = z.infer<typeof fieldLabelsSchema>;

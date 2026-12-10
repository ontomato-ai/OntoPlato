import { z } from "zod";

/** Who may use a definition on first publication across the six unified kinds. Default is "self". */
export const firstPublicationAccessSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("self") }).strict(),
  z.object({ kind: z.literal("domain") }).strict(),
  z.object({ kind: z.literal("policy"), policyId: z.string().trim().min(1) }).strict(),
]);
export type FirstPublicationAccess = z.infer<typeof firstPublicationAccessSchema>;

export const firstPublicationOptionSchema = z.object({
  kind: z.enum(["self", "domain", "policy"]),
  label: z.string(),
  description: z.string().nullable().optional(),
  disabled: z.boolean(),
  disabledReason: z.string().nullable().optional(),
});

export const firstPublicationOptionsSchema = z.object({
  defaultKind: z.enum(["self", "domain", "policy"]),
  fieldLabel: z.string(),
  fieldHelp: z.string(),
  policyFieldLabel: z.string(),
  noPoliciesHelp: z.string(),
  canSelectPolicy: z.boolean(),
  options: z.array(firstPublicationOptionSchema),
  policies: z.array(z.object({ id: z.string().min(1), name: z.string() })),
});
export type FirstPublicationOptions = z.infer<typeof firstPublicationOptionsSchema>;

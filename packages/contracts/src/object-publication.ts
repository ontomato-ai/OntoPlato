import { z } from "zod";

export const objectPublicationAccessSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("domain") }).strict(),
  z.object({ kind: z.literal("policy"), policyId: z.string().trim().min(1) }).strict(),
]);
export type ObjectPublicationAccess = z.infer<typeof objectPublicationAccessSchema>;

/** Who may use a panel, projection, or agent when it is first published: only its author or every domain member. */
export const initialPublicationAccessSchema = z.object({ kind: z.enum(["private", "domain"]) }).strict();
export type InitialPublicationAccess = z.infer<typeof initialPublicationAccessSchema>;

import { z } from "zod";

/** The host and the installed editor share a bounded, file-in/file-out contract. */
export function knowledgeEditorFileLimit(filename: string): number | null {
  if (/\.(md|markdown|txt)$/i.test(filename)) return 2 * 1024 * 1024;
  if (/\.docx$/i.test(filename)) return 10 * 1024 * 1024;
  return null;
}

export const knowledgeEditBaseSchema = z.object({
  version_id: z.string().min(1).max(200),
  revision: z.number().int().nonnegative(),
  current_version_id: z.string().max(200),
}).strict();
export type KnowledgeEditBase = z.infer<typeof knowledgeEditBaseSchema>;
export const knowledgeEditorStatusSchema = z.object({
  state: z.enum(["loading", "ready", "preview", "dirty", "error"]),
  message: z.string().optional(), request: z.string().optional(),
});

import { z } from "zod";
import { runtimeKeySchema } from "./agent-runtime-values";

/** Files a user attaches to a message are written to this directory of the conversation's workspace. */
export const USER_ATTACHMENT_DIRECTORY = "inputs";
export const USER_ATTACHMENT_MAX_BYTES = 20 * 1024 * 1024;
export const USER_ATTACHMENT_MAX_COUNT = 10;
/** Image types a vision model is shown directly; every other file only lands in the workspace. */
export const USER_ATTACHMENT_IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"] as const;
/** The longest side, in pixels, the browser scales an image down to before uploading it. */
export const USER_ATTACHMENT_IMAGE_MAX_SIDE = 2048;

const segment = (value: string) => value.length > 0 && value !== "." && value !== ".." && !/[/\\\0]/.test(value);

/** One uploaded file as it is stored with the user message that carried it. */
export const userAttachmentSchema = z
  .object({
    /** Where the file sits in the workspace: always `inputs/<one segment>`. */
    path: z.string().refine(
      (value) => value.startsWith(`${USER_ATTACHMENT_DIRECTORY}/`) && segment(value.slice(USER_ATTACHMENT_DIRECTORY.length + 1)),
      "Expected a file directly under inputs/",
    ),
    /** The name the user's file had, shown on the card; the stored name may carry a de-duplicating suffix. */
    name: z.string().min(1),
    size: z.number().int().nonnegative().max(USER_ATTACHMENT_MAX_BYTES),
    mediaType: runtimeKeySchema,
  })
  .strict();
export const userAttachmentsSchema = z.array(userAttachmentSchema).min(1).max(USER_ATTACHMENT_MAX_COUNT);
export type UserAttachment = z.infer<typeof userAttachmentSchema>;

/** What the current agent can use an attachment for; the composer offers only those. */
export const agentAttachmentSupportSchema = z
  .object({
    /** The agent has a conversation workspace, so any file can be handed to it there. */
    files: z.boolean(),
    /** The agent's model has the vision capability, so images are shown to it directly. */
    images: z.boolean(),
  })
  .strict();
export type AgentAttachmentSupport = z.infer<typeof agentAttachmentSupportSchema>;

export const isUserAttachmentImage = (mediaType: string) =>
  (USER_ATTACHMENT_IMAGE_TYPES as readonly string[]).includes(mediaType);

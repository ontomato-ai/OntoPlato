import { constants } from "node:fs";
import { chmod, lstat, open, writeFile } from "node:fs/promises";
import path from "node:path";
import type { RuntimeImage, RuntimeMessage, RuntimeText } from "@ontomato/contracts/agent-runtime-messages";
import {
  USER_ATTACHMENT_DIRECTORY,
  isUserAttachmentImage,
  type UserAttachment,
} from "@ontomato/contracts/user-attachments";
import { RuntimeError } from "./errors";
import { mediaType } from "./files";
import { hostOwnedDirectory, isHostOwnedDirectory } from "./session-file";

const invalidName = () => new RuntimeError(400, "INVALID_ATTACHMENT_NAME", "Expected a relative file name without '..'");

/** The last segment of an uploaded file's name; an absolute path or any `..` segment is refused, not stripped. */
export function attachmentName(raw: string) {
  const segments = raw.split(/[/\\]/);
  if (raw.includes("\0") || raw.startsWith("/") || raw.startsWith("\\") || /^[A-Za-z]:/.test(raw) || segments.includes(".."))
    throw invalidName();
  const name = segments.at(-1)!;
  if (name === "" || name === "." || Buffer.byteLength(name) > 255) throw invalidName();
  return name;
}

/** `report.xlsx`, then `report (1).xlsx`, `report (2).xlsx`, ... */
function numbered(name: string, index: number) {
  if (index === 0) return name;
  const extension = path.extname(name);
  return `${name.slice(0, name.length - extension.length)} (${index})${extension}`;
}

/** Writes an uploaded file read-only into `inputs/`, never over an existing one. The caller holds the session lock. */
export async function writeUserAttachment(workspace: string, rawName: string, bytes: Buffer): Promise<UserAttachment> {
  const name = attachmentName(rawName);
  const directory = await hostOwnedDirectory(workspace, USER_ATTACHMENT_DIRECTORY, "USER_ATTACHMENT_DIRECTORY_UNAVAILABLE");
  for (let index = 0; ; index++) {
    const stored = numbered(name, index);
    const file = path.join(directory, stored);
    try {
      await writeFile(file, bytes, { flag: "wx", mode: 0o444 });
    } catch (error) {
      if ((error as { code?: string }).code === "EEXIST") continue;
      throw error;
    }
    await chmod(file, 0o444);
    return { path: `${USER_ATTACHMENT_DIRECTORY}/${stored}`, name, size: bytes.length, mediaType: mediaType(stored) };
  }
}

/** Opens a regular file directly under the host-owned `inputs/`, without following links; null when there is none. */
async function openUserAttachment(workspace: string, relative: string) {
  const directory = await lstat(path.join(workspace, USER_ATTACHMENT_DIRECTORY)).catch(notFound);
  if (!directory || !isHostOwnedDirectory(directory)) return null;
  const handle = await open(path.join(workspace, relative), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    .catch(notFound);
  if (!handle) return null;
  if ((await handle.stat()).isFile()) return handle;
  await handle.close();
  return null;
}

function notFound(error: { code?: string }): null {
  if (error.code === "ENOENT" || error.code === "ELOOP") return null;
  throw error;
}

/** The bytes of one uploaded file; `relative` is an already validated `inputs/<name>`. */
export async function readUserAttachment(workspace: string, relative: string) {
  const handle = await openUserAttachment(workspace, relative);
  if (!handle) throw new RuntimeError(404, "NOT_FOUND", "Attachment not found");
  try {
    return { bytes: await handle.readFile(), mediaType: mediaType(relative) };
  } finally {
    await handle.close();
  }
}

/** Refuses a message whose attachments are not, as described, files this session's `inputs/` holds. */
export async function assertUserAttachments(workspace: string, attachments: readonly UserAttachment[]) {
  for (const attachment of attachments) {
    const handle = await openUserAttachment(workspace, attachment.path);
    const size = handle && (await handle.stat()).size;
    await handle?.close();
    if (size !== attachment.size || attachment.mediaType !== mediaType(attachment.path))
      throw new RuntimeError(400, "ATTACHMENT_NOT_FOUND", `${attachment.path} is not a file uploaded to this conversation`);
  }
}

function attachmentNote(attachments: readonly UserAttachment[], vision: boolean) {
  const lines = attachments.map(({ path: relative, name, size, mediaType: type }) => {
    const file = `- ${relative}: ${JSON.stringify(name)}, ${size} bytes`;
    if (!isUserAttachmentImage(type)) return file;
    return vision
      ? `${file}, image shown below`
      : `${file}, an image you cannot see because the current model has no vision. Handle it only as a file and never describe its content as if you had seen it.`;
  });
  return `[Attachments: the user's files, saved in your workspace. Read them with your own tools.]\n${lines.join("\n")}`;
}

/**
 * The only place a user message's attachments become model content: the message text, a note on each
 * file, and, for a vision model, the images themselves. History keeps the stored message unchanged.
 */
export async function attachmentModelMessage(workspace: string, message: RuntimeMessage, vision: boolean): Promise<RuntimeMessage> {
  if (message.role !== "user" || !message.attachments) return message;
  const { attachments, ...rest } = message;
  const content: (RuntimeText | RuntimeImage)[] = typeof rest.content === "string" ? [{ type: "text", text: rest.content }] : rest.content;
  const images: RuntimeImage[] = [];
  if (vision)
    for (const attachment of attachments.filter(({ mediaType: type }) => isUserAttachmentImage(type)))
      images.push({ type: "image", data: (await readUserAttachment(workspace, attachment.path)).bytes.toString("base64"), mimeType: attachment.mediaType });
  return { ...rest, content: [...content, { type: "text", text: attachmentNote(attachments, vision) }, ...images] };
}

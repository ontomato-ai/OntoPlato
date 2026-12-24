import { computed, shallowReactive, shallowRef, type ComputedRef } from "vue";
import {
  USER_ATTACHMENT_IMAGE_MAX_SIDE,
  USER_ATTACHMENT_MAX_BYTES,
  USER_ATTACHMENT_MAX_COUNT,
  isUserAttachmentImage,
  type AgentAttachmentSupport,
  type UserAttachment,
} from "@ontomato/contracts/user-attachments";
import { randomId } from "@ontomato/contracts/random-id";
import { ATTACHMENT_THUMBNAIL_SIZE, cacheAttachmentThumbnail, renderImageThumbnail } from "./image-thumbnail";

/**
 * The files the reader attaches to the message being written (requirement "files and images in a conversation"): picked,
 * pasted or dropped into the composer, shown as cards above the input, and put into the conversation's inputs/ just
 * before the message that carries them is sent.
 */

/** Why a picked file does not join the message; the composer says it at once and sends nothing. */
export type AttachmentRefusalReason = "unsupported" | "images-only" | "too-large" | "too-many" | "unreadable";
export interface AttachmentRefusal { name: string; reason: AttachmentRefusalReason }

export interface PendingAttachment {
  id: string;
  /** What is uploaded: the reader's file, or an image scaled down for the model. */
  file: Blob;
  name: string;
  /** An image type: it shows a thumbnail, and the model sees it when its agent's model can. */
  image: boolean;
  /** The small image also powers the sent message's preview while it remains in the page cache. */
  thumbnail: Blob | null;
  /** The thumbnail's object URL, for an image. */
  preview: string | null;
  status: "ready" | "uploading" | "failed";
  /** Where it was put in the conversation, once uploaded; a retry in the same upload scope reuses it. */
  uploaded: UserAttachment | null;
  /** Identifies the conversation (sessionId) that holds `uploaded`; a different scope uploads afresh. */
  uploadedScope?: string;
}

type Picked = Pick<File, "name" | "size" | "type">;

/** Which picked files may join a message already holding `held`: what the agent can use, the size and the count. */
export function admitAttachments<T extends Picked>(files: readonly T[], held: number, support: AgentAttachmentSupport) {
  const accepted: T[] = [];
  const refused: AttachmentRefusal[] = [];
  for (const file of files) {
    const reason: AttachmentRefusalReason | null =
      !support.files && !support.images ? "unsupported"
        : !support.files && !isUserAttachmentImage(file.type) ? "images-only"
          : file.size > USER_ATTACHMENT_MAX_BYTES ? "too-large"
            : held + accepted.length >= USER_ATTACHMENT_MAX_COUNT ? "too-many"
              : null;
    if (reason) refused.push({ name: file.name, reason });
    else accepted.push(file);
  }
  return { accepted, refused };
}

/** The size an image is drawn at so its longest side is at most `max`, its proportions kept; a small one keeps its own. */
export function fitImageSide(width: number, height: number, max = USER_ATTACHMENT_IMAGE_MAX_SIDE) {
  const scale = Math.min(1, max / Math.max(width, height));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

const pasteExtension = (type: string) =>
  type === "image/jpeg" ? ".jpg" : type === "image/webp" ? ".webp" : type === "image/gif" ? ".gif" : ".png";

/** A pasted image has no meaningful name of its own, so it is named in the reader's words with a filename-safe local time. */
export function pastedImageFile(file: File, pastedImageName: (time: string) => string, now = new Date()) {
  const part = (value: number) => String(value).padStart(2, "0");
  const time = [
    `${now.getFullYear()}-${part(now.getMonth() + 1)}-${part(now.getDate())}`,
    `${part(now.getHours())}-${part(now.getMinutes())}-${part(now.getSeconds())}`,
  ].join("-");
  return new File([file], `${pastedImageName(time)}${pasteExtension(file.type)}`, {
    type: file.type,
    lastModified: file.lastModified,
  });
}

/**
 * An image the model will see, scaled in the browser so its longest side fits the limit, in its own format; a GIF is
 * drawn as one PNG frame. An image that already fits is sent as it is.
 */
async function scaledImage(file: File): Promise<{ file: Blob; name: string }> {
  const bitmap = await createImageBitmap(file);
  const size = fitImageSide(bitmap.width, bitmap.height);
  if (size.width === bitmap.width && size.height === bitmap.height) {
    bitmap.close();
    return { file, name: file.name };
  }
  const canvas = document.createElement("canvas");
  canvas.width = size.width;
  canvas.height = size.height;
  canvas.getContext("2d")!.drawImage(bitmap, 0, 0, size.width, size.height);
  bitmap.close();
  const gif = file.type === "image/gif";
  const type = gif ? "image/png" : file.type;
  const blob = await new Promise<Blob>((resolve, reject) =>
    canvas.toBlob((value) => (value ? resolve(value) : reject(new Error(`Could not encode ${file.name}`))), type, 0.92));
  return { file: blob, name: gif ? file.name.replace(/\.gif$/i, "") + ".png" : file.name };
}

export interface AttachmentTray {
  /** What the current agent can use; null while no agent is chosen, which offers nothing. */
  readonly support: ComputedRef<AgentAttachmentSupport | null>;
  readonly items: readonly PendingAttachment[];
  /** What the last pick refused, and why. */
  readonly refusals: readonly AttachmentRefusal[];
  add(files: readonly File[]): Promise<void>;
  remove(id: string): void;
  /**
   * Puts every attachment not yet uploaded into `scope` (the target sessionId when known), showing each one's
   * progress, and returns them all in order. An item already uploaded to a different scope is uploaded again so
   * a retry in a new session never references a file missing from its workspace. A failed upload marks its card
   * and rejects; the cards stay for the next send.
   */
  upload(
    put: (file: Blob, name: string) => Promise<UserAttachment>,
    scope?: string,
    onlyIds?: ReadonlySet<string>,
  ): Promise<UserAttachment[]>;
  /** Clears every item, or only the snapshotted `onlyIds` that belonged to the accepted submission. */
  clear(onlyIds?: ReadonlySet<string>): void;
}

export function createAttachmentTray(support: () => AgentAttachmentSupport | null): AttachmentTray {
  const items = shallowReactive<PendingAttachment[]>([]);
  const refusals = shallowRef<AttachmentRefusal[]>([]);
  /** Files admitted but still being prepared: they count against the limit already. */
  let preparing = 0;
  let uploadGeneration = 0;
  const itemAttempt = new WeakMap<PendingAttachment, number>();

  async function prepare(file: File, images: boolean): Promise<PendingAttachment | AttachmentRefusal> {
    const image = isUserAttachmentImage(file.type);
    let ready: { file: Blob; name: string } = { file, name: file.name };
    if (image && images) {
      // A file the browser cannot decode as the image it claims to be is refused here, not sent to the model.
      try {
        ready = await scaledImage(file);
      } catch {
        return { name: file.name, reason: "unreadable" };
      }
    }
    let thumbnail: Blob | null = null;
    let preview: string | null = null;
    if (image) {
      // The thumbnail is only a card image: a file the browser cannot draw here still goes to the agent as a file.
      try {
        thumbnail = await renderImageThumbnail(ready.file, ATTACHMENT_THUMBNAIL_SIZE);
        preview = URL.createObjectURL(thumbnail);
      } catch {
        preview = null;
      }
    }
    return shallowReactive({
      id: randomId(), file: ready.file, name: ready.name, image,
      thumbnail, preview, status: "ready" as const, uploaded: null,
    });
  }

  function release(item: PendingAttachment) {
    itemAttempt.delete(item);
    if (item.preview) URL.revokeObjectURL(item.preview);
    item.thumbnail = null;
  }

  return {
    support: computed(() => support()),
    items,
    get refusals() { return refusals.value; },
    async add(files) {
      const current = support() ?? { files: false, images: false };
      const { accepted, refused } = admitAttachments(files, items.length + preparing, current);
      preparing += accepted.length;
      const prepared = await Promise.all(accepted.map((file) => prepare(file, current.images)))
        .finally(() => { preparing -= accepted.length; });
      const unreadable = prepared.filter((entry): entry is AttachmentRefusal => "reason" in entry);
      refusals.value = [...refused, ...unreadable];
      items.push(...prepared.filter((entry): entry is PendingAttachment => !("reason" in entry)));
    },
    remove(id) {
      const index = items.findIndex((item) => item.id === id);
      release(items[index]!);
      items.splice(index, 1);
      refusals.value = [];
    },
    async upload(put, scope, onlyIds) {
      const generation = ++uploadGeneration;
      const batch = onlyIds ? items.filter((item) => onlyIds.has(item.id)) : [...items];
      return Promise.all(
        batch.map(async (item) => {
          if (item.uploaded && (scope === undefined || item.uploadedScope === scope)) {
            if (scope && item.thumbnail) cacheAttachmentThumbnail(scope, item.uploaded.path, item.thumbnail);
            return item.uploaded;
          }
          itemAttempt.set(item, generation);
          item.uploaded = null;
          item.uploadedScope = undefined;
          item.status = "uploading";
          try {
            const uploaded = await put(item.file, item.name);
            if (itemAttempt.get(item) === generation) {
              item.uploaded = uploaded;
              item.uploadedScope = scope;
              item.status = "ready";
              if (scope && item.thumbnail) cacheAttachmentThumbnail(scope, uploaded.path, item.thumbnail);
            }
            return uploaded;
          } catch (error) {
            if (itemAttempt.get(item) === generation) {
              item.status = "failed";
            }
            throw error;
          }
        }),
      );
    },
    clear(onlyIds) {
      if (!onlyIds) {
        uploadGeneration++;
        items.forEach(release);
        items.splice(0);
        refusals.value = [];
        return;
      }
      for (let index = items.length - 1; index >= 0; index--) {
        const item = items[index]!;
        if (!onlyIds.has(item.id)) continue;
        release(item);
        items.splice(index, 1);
      }
      if (items.length === 0) refusals.value = [];
    },
  };
}

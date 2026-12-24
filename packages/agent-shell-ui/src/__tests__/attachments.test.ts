import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, ref } from "vue";
import type { AgentSessionMessageRecord } from "@ontomato/contracts/agent-session-read-values";
import { USER_ATTACHMENT_MAX_BYTES, USER_ATTACHMENT_MAX_COUNT, type UserAttachment } from "@ontomato/contracts/user-attachments";
import ShellComposer from "../components/ShellComposer.vue";
import MessageAttachments from "../components/MessageAttachments.vue";
import { admitAttachments, createAttachmentTray, fitImageSide } from "../composer-attachments";
import { shellContextKey, type ShellContext } from "../context";
import { createAgentHostClient } from "../host";
import { getAttachmentThumbnail } from "../image-thumbnail";
import type { AttachmentLabels, OpenArtifact } from "../types";
import type { UserItem } from "../view";
import { viewSnapshot } from "./registered-view";

/*
 * Requirement "files and images in a conversation": what the composer refuses as it is picked, what it offers by the
 * agent's capability, the size images are scaled to, what goes up with the message, and the cards a sent message keeps.
 */

const sessionId = "22222222-2222-4222-8222-222222222222";
const runId = "11111111-1111-4111-8111-111111111111";
const userId = "44444444-4444-4444-8444-444444444444";
const file = (name: string, type: string, size = 10) => ({ name, type, size });
const both = { files: true, images: true };

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("what a picked file may join", () => {
  it("refuses a file over the size limit and every one past the count limit, saying which and why", () => {
    const big = file("big.xlsx", "application/vnd.ms-excel", USER_ATTACHMENT_MAX_BYTES + 1);
    const { accepted, refused } = admitAttachments([big, file("a.pdf", "application/pdf"), file("b.pdf", "application/pdf")],
      USER_ATTACHMENT_MAX_COUNT - 1, both);
    expect(accepted.map((entry) => entry.name)).toEqual(["a.pdf"]);
    expect(refused).toEqual([{ name: "big.xlsx", reason: "too-large" }, { name: "b.pdf", reason: "too-many" }]);
  });

  it("follows what the agent can use: nothing, images only, or an image as a plain file", () => {
    const picked = [file("shot.png", "image/png"), file("notes.docx", "application/msword")];
    expect(admitAttachments(picked, 0, { files: false, images: false }).refused.map((entry) => entry.reason))
      .toEqual(["unsupported", "unsupported"]);
    expect(admitAttachments(picked, 0, { files: false, images: true })).toEqual({
      accepted: [picked[0]], refused: [{ name: "notes.docx", reason: "images-only" }],
    });
    expect(admitAttachments(picked, 0, { files: true, images: false }).accepted).toEqual(picked);
  });
});

it("scales an image so its longest side fits the limit, keeping its proportions, and leaves a small one alone", () => {
  expect(fitImageSide(4096, 1024)).toEqual({ width: 2048, height: 512 });
  expect(fitImageSide(1500, 3000)).toEqual({ width: 1024, height: 2048 });
  expect(fitImageSide(1000, 800)).toEqual({ width: 1000, height: 800 });
});

describe("what the browser uploads for an image", () => {
  it("scales an oversized PNG only for a model that can see it, keeping it PNG", async () => {
    const { canvases, encodes } = stubImageCanvas({ width: 4096, height: 1024 });
    const tray = createAttachmentTray(() => ({ files: true, images: true }));
    const source = new File(["png"], "shot.png", { type: "image/png" });
    await tray.add([source]);
    const item = tray.items[0]!;
    expect(item.file).not.toBe(source);
    expect(item.file.type).toBe("image/png");
    expect(item.name).toBe("shot.png");
    expect(canvases.some((canvas) => canvas.width === 2048 && canvas.height === 512)).toBe(true);
    const encode = encodes.find(({ canvas }) => canvas.width === 2048 && canvas.height === 512);
    expect(encode?.type).toBe("image/png");
  });

  it("compresses an oversized JPEG no lower than 0.9", async () => {
    const { encodes } = stubImageCanvas({ width: 4096, height: 1024 });
    const tray = createAttachmentTray(() => ({ files: true, images: true }));
    await tray.add([new File(["jpeg"], "shot.jpg", { type: "image/jpeg" })]);
    const encode = encodes.find(({ canvas }) => canvas.width === 2048 && canvas.height === 512);
    expect(encode?.type).toBe("image/jpeg");
    expect(encode?.quality).toBeGreaterThanOrEqual(0.9);
  });

  it("keeps the original bytes of an image already inside the limit", async () => {
    stubImageCanvas({ width: 1000, height: 800 });
    const vision = createAttachmentTray(() => ({ files: true, images: true }));
    const small = new File(["png"], "small.png", { type: "image/png" });
    await vision.add([small]);
    expect(vision.items[0]!.file).toBe(small);
  });

  it("keeps the original bytes of an oversized image the model only receives as a file", async () => {
    stubImageCanvas({ width: 4096, height: 1024 });
    const filesOnly = createAttachmentTray(() => ({ files: true, images: false }));
    const large = new File(["png"], "large.png", { type: "image/png" });
    await filesOnly.add([large]);
    expect(filesOnly.items[0]!.file).toBe(large);
  });
});

const labels: AttachmentLabels = {
  add: "Attach files or images", addImages: "Attach images", unavailable: "This agent can't use files or images",
  imageAsFile: "Given to the agent as a file", pastedImageName: (time) => `Pasted image ${time}`,
  remove: "Remove", uploading: "Uploading", failed: "Upload failed",
  refused: {
    unsupported: (name) => `${name}: unsupported`, "images-only": (name) => `${name}: images only`,
    "too-large": (name) => `${name}: too large`, "too-many": (name) => `${name}: too many`, unreadable: (name) => `${name}: unreadable`,
  },
};

function composer(
  support: { files: boolean; images: boolean },
  options: { attachmentLabels?: AttachmentLabels; floating?: boolean } = {},
) {
  const root = document.createElement("div");
  document.body.append(root);
  const tray = createAttachmentTray(() => support);
  const sent: string[] = [];
  const app = createApp({ render: () => h(ShellComposer, {
    busy: false,
    floating: options.floating,
    labels: { placeholder: "Ask", send: "Send", stop: "Stop", attachments: options.attachmentLabels ?? labels },
    tray,
    onSend: (text: string) => sent.push(text),
  }) });
  app.mount(root);
  return { root, tray, sent, app };
}

/** The browser image decode and canvas calls thumbnail drawing and model-bound scaling share in these tests. */
function stubImageCanvas(bitmapSize = { width: 400, height: 200 }) {
  const bitmap = { ...bitmapSize, close: vi.fn() } as ImageBitmap;
  const decode = vi.fn(async () => bitmap);
  vi.spyOn(window, "createImageBitmap").mockImplementation(decode as typeof window.createImageBitmap);
  const canvases: HTMLCanvasElement[] = [];
  const contexts: CanvasRenderingContext2D[] = [];
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement) {
    const context = {
      imageSmoothingEnabled: false,
      imageSmoothingQuality: "low",
      drawImage: vi.fn(),
    } as unknown as CanvasRenderingContext2D;
    canvases.push(this);
    contexts.push(context);
    return context;
  });
  const encodes: Array<{ canvas: HTMLCanvasElement; type?: string; quality?: number }> = [];
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(function (this: HTMLCanvasElement, callback, type, quality) {
    encodes.push({ canvas: this, type, quality });
    callback(new Blob(["image"], { type: type || "image/png" }));
  });
  return { bitmap, decode, canvases, contexts, encodes };
}

function useDevicePixelRatio(value: number) {
  const original = window.devicePixelRatio;
  Object.defineProperty(window, "devicePixelRatio", { configurable: true, value });
  return () => Object.defineProperty(window, "devicePixelRatio", { configurable: true, value: original });
}

describe("the composer's attach button", () => {
  it("is off with its reason when the agent can use neither files nor images, and says so when tried", async () => {
    const { root } = composer({ files: false, images: false });
    const button = root.querySelector<HTMLButtonElement>(".composer-attach")!;
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(button.title).toBe(labels.unavailable);
    button.click();
    await nextTick();
    expect(root.querySelector(".attachment-notice")?.textContent).toContain(labels.unavailable);
  });

  it("offers only images when the agent takes only images", () => {
    const { root } = composer({ files: false, images: true });
    expect(root.querySelector<HTMLButtonElement>(".composer-attach")!.title).toBe(labels.addImages);
    expect(root.querySelector<HTMLInputElement>("input[type=file]")!.accept).toBe("image/png,image/jpeg,image/webp,image/gif");
  });

  it("shows a picked file as a card and the refusal of the one too large", async () => {
    const { root, tray } = composer(both);
    const picked = [new File(["a,b"], "rows.csv", { type: "text/csv" })];
    const big = new File(["x"], "huge.pdf", { type: "application/pdf" });
    Object.defineProperty(big, "size", { value: USER_ATTACHMENT_MAX_BYTES + 1 });
    await tray.add([...picked, big]);
    await nextTick();
    expect([...root.querySelectorAll(".attachment-name")].map((node) => node.textContent)).toEqual(["rows.csv"]);
    expect(root.querySelector(".attachment-notice")?.textContent).toContain("huge.pdf: too large");
  });
});

describe("pasted and picked images in the composer tray", () => {
  it("names pasted images with a timestamp, keeps the name on the thumbnail alt, and hides filename and size", async () => {
    stubImageCanvas();
    const { root, tray } = composer({ files: true, images: true });
    const event = new Event("paste", { bubbles: true, cancelable: true });
    const pastedFile = new File(["jpeg"], "image.png", { type: "image/jpeg" });
    Object.defineProperty(event, "clipboardData", { value: { files: [pastedFile] as unknown as FileList } });
    root.querySelector("textarea")!.dispatchEvent(event);

    await vi.waitFor(() => expect(tray.items).toHaveLength(1));
    const expectedName = /^Pasted image \d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}\.jpg$/;
    expect(tray.items[0]!.name).toMatch(expectedName);
    await nextTick();

    const thumb = root.querySelector<HTMLImageElement>(".attachment-card.image .attachment-thumbnail img");
    expect(thumb).not.toBeNull();
    expect(thumb!.alt).toBe(tray.items[0]!.name);
    expect(root.querySelector(".attachment-card.image .attachment-name")).toBeNull();
    expect(root.querySelector(".attachment-card.image .attachment-meta")).toBeNull();
    expect(root.querySelector<HTMLButtonElement>(".attachment-card.image .attachment-remove")?.getAttribute("aria-label"))
      .toBe(`Remove ${tray.items[0]!.name}`);
  });

  it("shows images as thumbnails with remove buttons and non-image files with name and size, in both standard and floating composers", async () => {
    stubImageCanvas();
    for (const floating of [false, true]) {
      const { root, tray, app } = composer(both, { floating });
      await tray.add([
        new File(["png"], "chart.png", { type: "image/png" }),
        new File(["a,b"], "rows.csv", { type: "text/csv" }),
      ]);
      await nextTick();

      const cards = [...root.querySelectorAll(".attachment-card")];
      expect(cards).toHaveLength(2);
      expect(cards[0]!.classList.contains("image")).toBe(true);
      expect(cards[0]!.querySelector<HTMLImageElement>(".attachment-thumbnail img")?.alt).toBe("chart.png");
      expect(cards[0]!.querySelector(".attachment-name")).toBeNull();
      expect(cards[0]!.querySelector(".attachment-meta")).toBeNull();

      expect(cards[1]!.classList.contains("image")).toBe(false);
      expect(cards[1]!.querySelector(".attachment-name")?.textContent).toBe("rows.csv");
      expect(cards[1]!.querySelector(".attachment-meta")?.textContent).toBe("3 B");

      // Removing the image leaves the non-image card intact.
      cards[0]!.querySelector<HTMLButtonElement>(".attachment-remove")!.click();
      await nextTick();
      expect(root.querySelectorAll(".attachment-card")).toHaveLength(1);
      expect(root.querySelector(".attachment-name")?.textContent).toBe("rows.csv");
      app.unmount();
    }
  });

  it("shows the non-vision image-as-file notice alongside thumbnail-only image cards and clears it once images are removed", async () => {
    stubImageCanvas();
    const { root, tray } = composer({ files: true, images: false });
    await tray.add([new File(["png"], "diagram.png", { type: "image/png" })]);
    await nextTick();

    expect(root.querySelector<HTMLImageElement>(".attachment-card.image .attachment-thumbnail img")?.alt).toBe("diagram.png");
    expect(root.querySelector(".attachment-card.image .attachment-name")).toBeNull();
    expect(root.querySelector(".attachment-hint")?.textContent).toContain(labels.imageAsFile);

    root.querySelector<HTMLButtonElement>(".attachment-card.image .attachment-remove")!.click();
    await nextTick();
    expect(root.querySelector(".attachment-hint")).toBeNull();
  });

  it("shows failed upload state on an image thumbnail while keeping the remove button usable", async () => {
    stubImageCanvas();
    const { root, tray } = composer(both);
    await tray.add([new File(["png"], "broken.png", { type: "image/png" })]);
    await expect(tray.upload(async () => { throw new Error("network"); })).rejects.toThrow("network");
    await nextTick();

    expect(root.querySelector(".attachment-card.image.failed .attachment-thumb-status.failed")?.textContent).toContain(labels.failed);
    const remove = root.querySelector<HTMLButtonElement>(".attachment-card.image .attachment-remove")!;
    expect(remove.disabled).toBe(false);
    remove.click();
    await nextTick();
    expect(tray.items).toHaveLength(0);
  });

  it("draws the composer's thumbnail at the same 96px pixel-ratio size as sent messages", async () => {
    const { bitmap, canvases, contexts } = stubImageCanvas({ width: 400, height: 200 });
    const restorePixelRatio = useDevicePixelRatio(2);
    try {
      const tray = createAttachmentTray(() => ({ files: true, images: false }));
      await tray.add([new File(["png"], "shot.png", { type: "image/png" })]);
      expect(canvases[0]?.width).toBe(192);
      expect(canvases[0]?.height).toBe(192);
      expect(contexts[0]?.imageSmoothingEnabled).toBe(true);
      expect(contexts[0]?.imageSmoothingQuality).toBe("high");
      expect(contexts[0]?.drawImage).toHaveBeenCalledWith(bitmap, -96, 0, 384, 192);
    } finally {
      restorePixelRatio();
    }
  });
});

describe("what goes up with the message", () => {
  it("uploads every attachment once, in order, and a failed one again on the next send", async () => {
    const tray = createAttachmentTray(() => ({ files: true, images: false }));
    await tray.add([new File(["1"], "one.txt", { type: "text/plain" }), new File(["2"], "two.png", { type: "image/png" })]);
    const stored = (name: string): UserAttachment => ({ path: `inputs/${name}`, name, size: 1, mediaType: "text/plain" });
    let fail = true;
    const put = vi.fn(async (_file: Blob, name: string) => {
      if (name === "two.png" && fail) throw new Error("offline");
      return stored(name);
    });
    await expect(tray.upload(put)).rejects.toThrow("offline");
    expect(tray.items.map((item) => item.status)).toEqual(["ready", "failed"]);
    fail = false;
    await expect(tray.upload(put)).resolves.toEqual([stored("one.txt"), stored("two.png")]);
    expect(put.mock.calls.map(([, name]) => name)).toEqual(["one.txt", "two.png", "two.png"]);
  });

  it("reuses uploaded references within the same session scope and uploads afresh for a new session scope", async () => {
    const tray = createAttachmentTray(() => ({ files: true, images: false }));
    await tray.add([new File(["1"], "one.txt", { type: "text/plain" })]);
    let seq = 0;
    const put = vi.fn(async (_file: Blob, name: string): Promise<UserAttachment> => ({
      path: `inputs/${++seq}-${name}`, name, size: 1, mediaType: "text/plain",
    }));

    const first = await tray.upload(put, "session-1");
    expect(first[0]?.path).toBe("inputs/1-one.txt");
    // Retry within the same session reuses the uploaded reference without uploading twice.
    await expect(tray.upload(put, "session-1")).resolves.toEqual(first);
    expect(put).toHaveBeenCalledTimes(1);

    // Switching to another session (e.g. page counter retry creating a fresh session) uploads into the new workspace.
    const second = await tray.upload(put, "session-2");
    expect(second[0]?.path).toBe("inputs/2-one.txt");
    expect(put).toHaveBeenCalledTimes(2);
  });

  it("reuses the composer's thumbnail for a sent image", async () => {
    stubImageCanvas({ width: 400, height: 200 });
    const tray = createAttachmentTray(() => ({ files: true, images: false }));
    await tray.add([new File(["png"], "shot.png", { type: "image/png" })]);
    const stored: UserAttachment = { path: "inputs/shot.png", name: "shot.png", size: 3, mediaType: "image/png" };

    await tray.upload(async () => stored, sessionId);
    const thumbnail = getAttachmentThumbnail(sessionId, stored.path);
    expect(thumbnail).toBeInstanceOf(Blob);
    expect((await thumbnail!.arrayBuffer()).byteLength).toBeGreaterThan(0);

    tray.clear();
    expect(getAttachmentThumbnail(sessionId, stored.path)).toBe(thumbnail);
  });

  it("ignores a late upload settlement from a previous session so a retry never sends stale file references", async () => {
    const tray = createAttachmentTray(() => ({ files: true, images: false }));
    await tray.add([
      new File(["1"], "first.txt", { type: "text/plain" }),
      new File(["2"], "second.txt", { type: "text/plain" }),
    ]);

    let resolveLateSessionASecond!: (value: UserAttachment) => void;
    let resolveSessionBFirst!: (value: UserAttachment) => void;
    const refA2: UserAttachment = { path: "inputs/session-a-second.txt", name: "second.txt", size: 1, mediaType: "text/plain" };
    const refB1: UserAttachment = { path: "inputs/session-b-first.txt", name: "first.txt", size: 1, mediaType: "text/plain" };
    const refB2: UserAttachment = { path: "inputs/session-b-second.txt", name: "second.txt", size: 1, mediaType: "text/plain" };

    // Session A: first file fails fast while second stays pending.
    await expect(tray.upload(async (_file, name) => {
      if (name === "first.txt") throw new Error("502 on session A");
      return new Promise<UserAttachment>((resolve) => { resolveLateSessionASecond = resolve; });
    }, "session-a")).rejects.toThrow("502 on session A");

    // Session B retry: second finishes first, then session A's late second settles while B's first is still uploading.
    const retryPromise = tray.upload(async (_file, name) => {
      if (name === "second.txt") return refB2;
      return new Promise<UserAttachment>((resolve) => { resolveSessionBFirst = resolve; });
    }, "session-b");
    await Promise.resolve();
    resolveLateSessionASecond(refA2);
    await Promise.resolve();
    resolveSessionBFirst(refB1);

    const uploaded = await retryPromise;
    expect(uploaded).toEqual([refB1, refB2]);
    expect(tray.items.map((item) => item.uploaded)).toEqual([refB1, refB2]);
    expect(tray.items.map((item) => item.uploadedScope)).toEqual(["session-b", "session-b"]);
  });

  it("puts a file into the conversation's inputs as raw bytes, its name in a header", async () => {
    const attachment: UserAttachment = { path: "inputs/报表.xlsx", name: "报表.xlsx", size: 3, mediaType: "application/vnd.ms-excel" };
    const request = vi.fn(async () => new Response(JSON.stringify(attachment)));
    const bytes = new Blob(["abc"]);
    await expect(createAgentHostClient({ request }).uploadInput(sessionId, bytes, "报表.xlsx")).resolves.toEqual(attachment);
    expect(request).toHaveBeenLastCalledWith(`/sessions/${sessionId}/inputs`, {
      method: "POST", headers: { "Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent("报表.xlsx") }, body: bytes,
    });
  });
});

describe("a sent message's attachments", () => {
  const attachments: UserAttachment[] = [
    { path: "inputs/rows.csv", name: "rows.csv", size: 2048, mediaType: "text/csv" },
    { path: "inputs/shot (1).png", name: "shot.png", size: 10, mediaType: "image/png" },
  ];
  const items = () => viewSnapshot(sessionId, {
    messages: [{ contextSeq: 0, id: userId, runId, messageSeq: 0, message: { role: "user", content: "Look", attachments, timestamp: 0 } as AgentSessionMessageRecord["message"] }],
    pendingMessages: [], pendingQuestions: [], artifacts: [],
  });

  it("are read from the conversation's history, each as a file of that conversation", () => {
    expect(items()[0]).toMatchObject({
      kind: "user",
      attachments: [
        { name: "rows.csv", artifact: { sessionId, runId, path: "inputs/rows.csv", mediaType: "text/csv", size: 2048 } },
        { name: "shot.png", artifact: { sessionId, runId, path: "inputs/shot (1).png", mediaType: "image/png" } },
      ],
    });
  });

  it("show as a card and a pixel-ratio thumbnail read from the conversation, and open in the file preview under their own name", async () => {
    vi.stubGlobal("IntersectionObserver", undefined);
    const { canvases } = stubImageCanvas({ width: 400, height: 200 });
    const restorePixelRatio = useDevicePixelRatio(2);
    let app: ReturnType<typeof createApp> | null = null;
    try {
      const opened: OpenArtifact[] = [];
      const readArtifact = vi.fn(async () => new Blob(["png"], { type: "image/png" }));
      const request = vi.fn(async () => new Response("png"));
      const client = createAgentHostClient({ request });
      const shell = {
        readArtifact, openArtifact: (open: OpenArtifact) => opened.push(open), openArtifactKey: ref(null),
      } as unknown as ShellContext;
      const root = document.createElement("div");
      document.body.append(root);
      const files = (items()[0] as UserItem).attachments!;
      app = createApp({ render: () => h(MessageAttachments, { files }) });
      app.provide(shellContextKey, shell);
      app.mount(root);
      await vi.waitFor(() => expect(root.querySelector(".attachment-thumbnail img")).not.toBeNull());
      expect(root.querySelector<HTMLImageElement>(".attachment-thumbnail img")?.alt).toBe("shot.png");
      expect(canvases[0]?.width).toBe(192);
      expect(canvases[0]?.height).toBe(192);
      expect(root.querySelector(".message-attachment-name")?.textContent).toBe("rows.csv");
      expect(root.querySelector(".message-attachment-meta")?.textContent).toBe("2.0 KB");
      (root.querySelector(".message-attachment") as HTMLButtonElement).click();
      expect(opened[0]).toMatchObject({ title: "rows.csv", artifact: { path: "inputs/rows.csv" } });
      // The preview reads an attached file from the conversation's inputs, not as a delivered artifact.
      await client.readArtifact(opened[0]!.artifact);
      expect(request).toHaveBeenLastCalledWith(`/sessions/${sessionId}/inputs/content?path=inputs%2Frows.csv`, expect.anything());
    } finally {
      app?.unmount();
      restorePixelRatio();
    }
  });

});

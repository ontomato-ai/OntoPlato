import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, ref } from "vue";
import type { AgentSessionMessageRecord } from "@ontomato/contracts/agent-session-read-values";
import { USER_ATTACHMENT_MAX_BYTES, USER_ATTACHMENT_MAX_COUNT, type UserAttachment } from "@ontomato/contracts/user-attachments";
import ShellComposer from "../components/ShellComposer.vue";
import MessageAttachments from "../components/MessageAttachments.vue";
import { admitAttachments, createAttachmentTray, fitImageSide } from "../composer-attachments";
import { shellContextKey, type ShellContext } from "../context";
import { createAgentHostClient } from "../host";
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

afterEach(() => { document.body.innerHTML = ""; });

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

const labels: AttachmentLabels = {
  add: "Attach files or images", addImages: "Attach images", unavailable: "This agent can't use files or images",
  imageAsFile: "Given to the agent as a file", remove: "Remove", uploading: "Uploading", failed: "Upload failed",
  refused: {
    unsupported: (name) => `${name}: unsupported`, "images-only": (name) => `${name}: images only`,
    "too-large": (name) => `${name}: too large`, "too-many": (name) => `${name}: too many`, unreadable: (name) => `${name}: unreadable`,
  },
};

function composer(support: { files: boolean; images: boolean }) {
  const root = document.createElement("div");
  document.body.append(root);
  const tray = createAttachmentTray(() => support);
  const sent: string[] = [];
  const app = createApp({ render: () => h(ShellComposer, {
    busy: false, labels: { placeholder: "Ask", send: "Send", stop: "Stop", attachments: labels }, tray,
    onSend: (text: string) => sent.push(text),
  }) });
  app.mount(root);
  return { root, tray, sent, app };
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

  it("show as a card and a thumbnail read from the conversation, and open in the file preview under their own name", async () => {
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
    const app = createApp({ render: () => h(MessageAttachments, { files }) });
    app.provide(shellContextKey, shell);
    app.mount(root);
    await vi.waitFor(() => expect(root.querySelector("img")).not.toBeNull());
    expect(root.querySelector(".message-attachment-name")?.textContent).toBe("rows.csv");
    expect(root.querySelector(".message-attachment-meta")?.textContent).toBe("2.0 KB");
    (root.querySelector(".message-attachment") as HTMLButtonElement).click();
    expect(opened[0]).toMatchObject({ title: "rows.csv", artifact: { path: "inputs/rows.csv" } });
    // The preview reads an attached file from the conversation's inputs, not as a delivered artifact.
    await client.readArtifact(opened[0]!.artifact);
    expect(request).toHaveBeenLastCalledWith(`/sessions/${sessionId}/inputs/content?path=inputs%2Frows.csv`, expect.anything());
    app.unmount();
  });
});

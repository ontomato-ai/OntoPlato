import { afterEach, expect, it, vi } from "vitest";
import { createApp, h, ref } from "vue";
import { userAttachmentArtifact } from "../artifacts";
import { shellContextKey, type ShellContext } from "../context";
import MessageAttachments from "../components/MessageAttachments.vue";
import type { SentAttachment } from "../view";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

it("waits until a sent image is near the viewport before reading its original file", async () => {
  let observerCallback: IntersectionObserverCallback | null = null;
  let observedElement: Element | null = null;
  class ControlledIntersectionObserver {
    constructor(callback: IntersectionObserverCallback) {
      observerCallback = callback;
    }
    observe(element: Element) { observedElement = element; }
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("IntersectionObserver", ControlledIntersectionObserver);

  const sessionId = "22222222-2222-4222-8222-222222222222";
  const runId = "11111111-1111-4111-8111-111111111111";
  const files: SentAttachment[] = [{
    name: "lazy.png",
    artifact: userAttachmentArtifact(sessionId, runId, {
      path: "inputs/lazy.png", size: 3, mediaType: "image/png",
    }, new Date(0).toISOString()),
  }];
  const readArtifact = vi.fn(async () => new Blob(["png"], { type: "image/png" }));
  const shell = {
    readArtifact, openArtifact: vi.fn(), openArtifactKey: ref(null),
  } as unknown as ShellContext;
  const root = document.createElement("div");
  document.body.append(root);
  const app = createApp({ render: () => h(MessageAttachments, { files }) });
  app.provide(shellContextKey, shell);

  try {
    app.mount(root);
    expect(readArtifact).not.toHaveBeenCalled();
    expect(observedElement).toBe(root.querySelector("li"));

    observerCallback!([{ target: observedElement!, isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver);
    await vi.waitFor(() => expect(readArtifact).toHaveBeenCalledTimes(1));
  } finally {
    app.unmount();
  }
});

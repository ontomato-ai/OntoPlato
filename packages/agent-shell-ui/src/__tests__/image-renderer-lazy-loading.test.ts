import { afterEach, expect, it, vi } from "vitest";
import { createApp, h } from "vue";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import ImageRenderer from "../renderers/ImageRenderer.vue";
import type { ArtifactRendererProps } from "../types";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

it("defers assistant image bytes until the image approaches the viewport", async () => {
  let observerCallback: IntersectionObserverCallback | null = null;
  let observedElement: Element | null = null;
  class ControlledIntersectionObserver {
    readonly rootMargin: string;
    constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
      observerCallback = callback;
      this.rootMargin = options?.rootMargin ?? "";
    }
    observe(element: Element) { observedElement = element; }
    disconnect() {}
  }
  vi.stubGlobal("IntersectionObserver", ControlledIntersectionObserver);

  const read = vi.fn(async () => new Blob(["image"], { type: "image/png" }));
  const props: ArtifactRendererProps = {
    artifact: { id: "image-artifact" } as RuntimeArtifact,
    referenceRunId: "run-1",
    title: "Graph preview",
    presentation: "inline",
    read,
  };
  const root = document.createElement("div");
  document.body.append(root);
  const app = createApp({ render: () => h(ImageRenderer, props) });

  try {
    app.mount(root);
    expect(read).not.toHaveBeenCalled();
    expect(observedElement).toBe(root.querySelector(".image-artifact"));
    expect((observerCallback as IntersectionObserverCallback | null)).not.toBeNull();

    observerCallback!([{ target: observedElement!, isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver);
    await vi.waitFor(() => expect(root.querySelector(".image-artifact img")).not.toBeNull());

    expect(read).toHaveBeenCalledTimes(1);
    expect(root.querySelector("img")?.getAttribute("loading")).toBe("lazy");
    expect(root.querySelector("img")?.getAttribute("decoding")).toBe("async");
  } finally {
    app.unmount();
  }
});

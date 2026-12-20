import { createApp, h, nextTick, ref } from "vue";
import { beforeEach, expect, it, vi } from "vitest";
import { saveBlob } from "../artifacts";
import ShellSidePanel from "../components/ShellSidePanel.vue";
import { shellContextKey, type ShellContext } from "../context";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";

vi.mock("../components/ArtifactView.vue", () => ({ default: { template: '<input class="preview-page" type="number" value="1" />' } }));
vi.mock("../artifacts", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../artifacts")>();
  return { ...actual, saveBlob: vi.fn() };
});

const saveBlobMock = vi.mocked(saveBlob);

function artifact(overrides: Partial<RuntimeArtifact> = {}): RuntimeArtifact {
  return {
    id: "a1",
    sessionId: "s1",
    runId: "r1",
    toolCallId: null,
    path: "outputs/deck.pptx",
    sha256: "a".repeat(64),
    size: 128,
    mediaType: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    createdAt: "2026-11-28T01:02:03.000Z",
    seq: 1,
    ...overrides,
  };
}

function mountPanel(options: {
  readArtifact: (artifact: RuntimeArtifact) => Promise<Blob>;
  showHeader?: boolean;
  active?: ReturnType<typeof ref<boolean>>;
}) {
  const root = document.createElement("div");
  document.body.append(root);
  const file = artifact();
  const closed = vi.fn();
  const app = createApp({
    render: () => h(ShellSidePanel, {
      open: { key: "k", artifact: file, referenceRunId: file.runId, title: "Deck" },
      showHeader: options.showHeader ?? true,
      active: options.active?.value ?? true,
      onClose: closed,
    }),
  });
  app.provide(shellContextKey, {
    labels: ref({ download: "Download", close: "Close", loading: "Loading", downloadFailed: "Download failed", expand: "Expand", collapse: "Collapse" }),
    slots: {},
    readArtifact: options.readArtifact,
  } as unknown as ShellContext);
  app.mount(root);
  return { app, root, file, closed };
}

beforeEach(() => {
  saveBlobMock.mockClear();
});

it.each([true, false])("expands the existing preview globally and returns it without losing page state (header %s)", async (showHeader) => {
  const mounted = mountPanel({ readArtifact: vi.fn(async () => new Blob(["pptx"])), showHeader });
  try {
    const preview = mounted.root.querySelector<HTMLInputElement>(".preview-page")!;
    const parent = preview.parentElement;
    preview.value = "4";
    mounted.root.querySelector<HTMLButtonElement>(".panel-expand-button")!.click();
    await vi.waitFor(() => {
      expect(preview.closest('[role="dialog"]')).not.toBeNull();
      expect(mounted.root.contains(preview)).toBe(true);
      expect(preview.closest("dialog")?.hasAttribute("open")).toBe(true);
    });
    const dialog = preview.closest('[role="dialog"]')!;
    dialog.querySelector<HTMLButtonElement>(".panel-download-button")!.click();
    await vi.waitFor(() => expect(saveBlobMock).toHaveBeenCalledWith(expect.any(Blob), "deck.pptx"));
    dialog.querySelector<HTMLButtonElement>('button[aria-label="Close"]')!.click();
    await vi.waitFor(() => expect(preview.closest('[role="dialog"]')).toBeNull());
    expect(mounted.root.querySelector(".preview-page")).toBe(preview);
    expect(preview.value).toBe("4");
    expect(preview.parentElement).toBe(parent);
    expect(preview.closest("dialog")?.hasAttribute("open")).toBe(false);
    expect(mounted.closed).not.toHaveBeenCalled();

    mounted.root.querySelector<HTMLButtonElement>(".panel-expand-button")!.click();
    await vi.waitFor(() => expect(preview.closest('[role="dialog"]')).not.toBeNull());
    preview.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.waitFor(() => expect(preview.closest('[role="dialog"]')).toBeNull());
    expect(mounted.root.contains(preview)).toBe(true);
    expect(mounted.closed).not.toHaveBeenCalled();
  } finally {
    mounted.app.unmount();
    mounted.root.remove();
  }
});

it("returns a floating preview when navigation hides its trail entry", async () => {
  const active = ref(true);
  const mounted = mountPanel({ readArtifact: vi.fn(async () => new Blob(["pptx"])), active });
  try {
    const preview = mounted.root.querySelector<HTMLInputElement>(".preview-page")!;
    mounted.root.querySelector<HTMLButtonElement>(".panel-expand-button")!.click();
    await vi.waitFor(() => expect(preview.closest('[role="dialog"]')).not.toBeNull());
    active.value = false;
    await vi.waitFor(() => expect(preview.closest('[role="dialog"]')).toBeNull());
    expect(mounted.root.contains(preview)).toBe(true);
  } finally {
    mounted.app.unmount();
    mounted.root.remove();
  }
});

it("downloads under the artifact file name and disables the frame entry while saving", async () => {
  let finish!: (blob: Blob) => void;
  const mounted = mountPanel({
    readArtifact: vi.fn(async () => new Promise<Blob>((resolve) => { finish = resolve; })),
  });
  try {
    const button = mounted.root.querySelector<HTMLButtonElement>(".panel-download-button")!;
    button.click();
    await nextTick();
    expect(button.disabled).toBe(true);

    finish(new Blob(["pptx"]));
    await vi.waitFor(() => expect(saveBlobMock).toHaveBeenCalledTimes(1));
    expect(saveBlobMock.mock.calls[0]?.[1]).toBe("deck.pptx");
    await vi.waitFor(() => expect(button.disabled).toBe(false));
  } finally {
    mounted.app.unmount();
    mounted.root.remove();
  }
});

it("shows download failure in the panel frame", async () => {
  const mounted = mountPanel({ readArtifact: vi.fn(async () => { throw new Error("read failed"); }) });
  try {
    mounted.root.querySelector<HTMLButtonElement>(".panel-download-button")!.click();
    await vi.waitFor(() => expect(mounted.root.querySelector(".panel-download-error")?.textContent).toBe("Download failed"));
  } finally {
    mounted.app.unmount();
    mounted.root.remove();
  }
});

it("keeps one frame download strip when the header is hidden", async () => {
  const mounted = mountPanel({
    readArtifact: vi.fn(async () => new Blob(["pptx"])),
    showHeader: false,
  });
  try {
    await nextTick();
    expect(mounted.root.querySelector(".panel-header")).toBeNull();
    const strip = mounted.root.querySelector(".panel-download-strip");
    expect(strip).not.toBeNull();
    expect(strip?.nextElementSibling?.classList.contains("panel-body")).toBe(true);
    expect(mounted.root.querySelectorAll(".panel-download-button")).toHaveLength(1);
  } finally {
    mounted.app.unmount();
    mounted.root.remove();
  }
});

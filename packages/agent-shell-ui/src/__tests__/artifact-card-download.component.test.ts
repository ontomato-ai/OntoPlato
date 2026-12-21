import { createApp, h, nextTick, ref } from "vue";
import { expect, it, vi } from "vitest";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { saveBlob } from "../artifacts";
import ArtifactCard from "../components/ArtifactCard.vue";
import { panelArtifactContentKey, shellContextKey, type ShellContext } from "../context";

vi.mock("../artifacts", async (original) => ({ ...await original<typeof import("../artifacts")>(), saveBlob: vi.fn() }));

// Download must save the original file without selecting its preview, even after a failed attempt.
it("downloads directly from a conversation card and allows retry after a read failure", async () => {
  const artifact = { id: "pdf", path: "outputs/table.pdf", runId: "run", sessionId: "session", size: 20 } as RuntimeArtifact;
  let finish!: (blob: Blob) => void;
  const readArtifact = vi.fn()
    .mockRejectedValueOnce(new Error("offline"))
    .mockImplementationOnce(() => new Promise<Blob>((resolve) => { finish = resolve; }));
  const openArtifact = vi.fn();
  const root = document.createElement("div");
  const app = createApp(() => h(ArtifactCard, { runId: "run", path: artifact.path, title: "Table" }));
  app.provide(shellContextKey, {
    labels: ref({ download: "Download", downloadFailed: "Unavailable" }),
    resolveArtifact: async () => artifact, readArtifact, openArtifact, openArtifactKey: ref(null),
    artifactRevision: ref(0), nameOpenArtifact: vi.fn(),
  } as unknown as ShellContext);
  const panelContent = ref(false);
  app.provide(panelArtifactContentKey, panelContent);
  app.mount(root);
  try {
    const button = root.querySelector<HTMLButtonElement>(".artifact-card__download")!;
    await vi.waitFor(() => expect(button.disabled).toBe(false));
    button.click();
    await vi.waitFor(() => expect(root.querySelector('[role="alert"]')).not.toBeNull());
    expect(openArtifact).not.toHaveBeenCalled();
    button.click();
    await nextTick();
    expect(button.disabled).toBe(true);
    finish(new Blob(["pdf"]));
    await vi.waitFor(() => expect(saveBlob).toHaveBeenCalledWith(expect.any(Blob), "table.pdf"));
    expect(root.querySelector('[role="alert"]')).toBeNull();
    expect(openArtifact).not.toHaveBeenCalled();
    root.querySelector<HTMLButtonElement>(".artifact-card")!.click();
    expect(openArtifact).toHaveBeenCalledWith(expect.objectContaining({ artifact }));

    panelContent.value = true;
    await nextTick();
    expect(root.querySelector(".artifact-card__download")).toBeNull();
  } finally { app.unmount(); }
});

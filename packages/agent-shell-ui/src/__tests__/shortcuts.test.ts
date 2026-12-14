import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick } from "vue";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import ShellComposer from "../components/ShellComposer.vue";

const mounted: Array<() => void> = [];

afterEach(() => {
  for (const unmount of mounted.splice(0)) unmount();
});

function mountComposer(props: InstanceType<typeof ShellComposer>["$props"]) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const app = createApp({ render: () => h(ShellComposer, props) });
  app.mount(host);
  mounted.push(() => {
    app.unmount();
    host.remove();
  });
  return host;
}

describe("report path detection and generic composer shortcuts", () => {
  it("matches only outputs/reports/<name>/report.md paths", () => {
    expect(isReportArtifactPath("outputs/reports/q4-sales/report.md")).toBe(true);
    expect(isReportArtifactPath("outputs/reports/nested/dir/report.md")).toBe(true);
    expect(isReportArtifactPath("outputs/reports/summary.md")).toBe(false);
    expect(isReportArtifactPath("outputs/notes.md")).toBe(false);
    expect(isReportArtifactPath("inputs/reports/a/report.md")).toBe(false);
    expect(isReportArtifactPath("outputs/chart.chart.json")).toBe(false);
  });

  it("renders shortcut menu only when shortcuts are present and prefills prompt without sending", async () => {
    const labels = { placeholder: "Ask...", send: "Send", stop: "Stop", shortcuts: "Shortcuts" };
    const withoutShortcuts = mountComposer({ busy: false, labels });
    expect(withoutShortcuts.querySelector(".composer-shortcuts-trigger")).toBeNull();

    const onSend = vi.fn();
    const withShortcuts = mountComposer({
      busy: false,
      labels,
      shortcuts: [{
        id: "skill:ppt",
        label: "Create PPT",
        prompt: "Make PPT from the latest report in this conversation.",
      }],
      onSend,
    });
    const trigger = withShortcuts.querySelector(".composer-shortcuts-trigger") as HTMLButtonElement;
    expect(trigger).not.toBeNull();
    trigger.click();
    await nextTick();
    const item = withShortcuts.querySelector(".composer-shortcut-item") as HTMLButtonElement;
    expect(item.textContent?.trim()).toBe("Create PPT");
    item.click();
    await nextTick();
    expect((withShortcuts.querySelector("textarea") as HTMLTextAreaElement).value).toBe(
      "Make PPT from the latest report in this conversation.",
    );
    expect(onSend).not.toHaveBeenCalled();
    expect(withShortcuts.querySelector(".composer-shortcuts-menu")).toBeNull();
  });
});

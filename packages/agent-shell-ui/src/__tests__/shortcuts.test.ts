import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick } from "vue";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import type { AgentSessionMessageRecord } from "@ontomato/contracts/agent-session-read-values";
import { latestReportPathInConversation, resolveShortcutPrompt } from "../shortcuts";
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

const artifact = (path: string, runId = "r1", seq = 1, createdAt = "2026-12-10T00:00:00.000Z"): RuntimeArtifact => ({
  id: `${runId}:${path}`,
  sessionId: "s1",
  runId,
  toolCallId: null,
  path,
  size: 10,
  sha256: "a".repeat(64),
  mediaType: "text/markdown",
  seq,
  createdAt,
});

const assistantMsg = (id: string, runId: string, text: string): AgentSessionMessageRecord => ({
  id,
  runId,
  messageSeq: 1,
  contextSeq: 1,
  message: { role: "assistant", content: [{ type: "text", text }], timestamp: 1, stopReason: "stop" },
});

describe("report path detection and skill shortcut resolution", () => {
  it("matches only outputs/reports/<name>/report.md paths", () => {
    expect(isReportArtifactPath("outputs/reports/q4-sales/report.md")).toBe(true);
    expect(isReportArtifactPath("outputs/reports/nested/dir/report.md")).toBe(true);
    expect(isReportArtifactPath("outputs/reports/summary.md")).toBe(false);
    expect(isReportArtifactPath("outputs/notes.md")).toBe(false);
    expect(isReportArtifactPath("inputs/reports/a/report.md")).toBe(false);
    expect(isReportArtifactPath("outputs/chart.chart.json")).toBe(false);
  });

  it("finds the latest report path from messages and artifacts", () => {
    expect(latestReportPathInConversation([], [])).toBeNull();
    expect(
      latestReportPathInConversation(
        [
          assistantMsg("m1", "r1", "[Old](outputs/reports/old/report.md)"),
          assistantMsg("m2", "r2", "Follow-up without a new report"),
        ],
        [],
      ),
    ).toBe("outputs/reports/old/report.md");
    expect(
      latestReportPathInConversation(
        [assistantMsg("m1", "r1", "[First](outputs/reports/first/report.md)")],
        [artifact("outputs/reports/second/report.md", "r2", 2, "2026-12-10T01:00:00.000Z")],
      ),
    ).toBe("outputs/reports/first/report.md");
    expect(
      latestReportPathInConversation(
        [],
        [
          artifact("outputs/reports/a/report.md", "r1", 1, "2026-12-10T01:00:00.000Z"),
          artifact("outputs/reports/b/report.md", "r2", 2, "2026-12-10T02:00:00.000Z"),
        ],
      ),
    ).toBe("outputs/reports/b/report.md");
  });

  it("substitutes latestReportPath only when a report exists", () => {
    const shortcut = {
      prompt: "Create a PPT from the report.",
      promptWithLatestReport: "Create a PPT for {{latestReportPath}}.",
    };
    expect(resolveShortcutPrompt(shortcut, null)).toBe("Create a PPT from the report.");
    expect(resolveShortcutPrompt(shortcut, "outputs/reports/q4/report.md")).toBe(
      "Create a PPT for outputs/reports/q4/report.md.",
    );
  });

  it("renders shortcut menu only when shortcuts are present and prefills without sending", async () => {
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
        prompt: "Make PPT.",
        promptWithLatestReport: "Make PPT for {{latestReportPath}}.",
      }],
      latestReportPath: "outputs/reports/q4/report.md",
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
      "Make PPT for outputs/reports/q4/report.md.",
    );
    expect(onSend).not.toHaveBeenCalled();
    expect(withShortcuts.querySelector(".composer-shortcuts-menu")).toBeNull();
  });
});

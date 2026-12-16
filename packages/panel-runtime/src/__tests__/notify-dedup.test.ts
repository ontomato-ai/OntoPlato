import { afterEach, describe, expect, it, vi } from "vitest";
import { ref } from "vue";
import { ElMessage } from "element-plus/es/components/message/index";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import { createDirectPanelInstance } from "../core/direct";
import { createNotifyDeduplicator, DEFAULT_NOTIFY_DEDUP_WINDOW_MS } from "../core/notify-dedup";
import { createPanelText } from "../core/text";

afterEach(() => {
  ElMessage.closeAll();
  document.body.innerHTML = "";
  vi.useRealTimers();
});

describe("createNotifyDeduplicator", () => {
  it("suppresses duplicate kind + trimmed text within the dedup window", () => {
    let now = 1000;
    const emit = vi.fn();
    const notify = createNotifyDeduplicator(emit, { windowMs: DEFAULT_NOTIFY_DEDUP_WINDOW_MS, now: () => now });

    notify({ kind: "success", text: "Saved" });
    now += 500;
    notify({ kind: "success", text: "  Saved  " });
    now += 2499;
    notify({ kind: "success", text: "Saved" });

    expect(emit).toHaveBeenCalledTimes(1);
    expect(emit).toHaveBeenCalledWith({ kind: "success", text: "Saved" });
  });

  it("allows different text or different kind within the same window", () => {
    let now = 1000;
    const emit = vi.fn();
    const notify = createNotifyDeduplicator(emit, { windowMs: 3000, now: () => now });

    notify({ kind: "success", text: "Saved" });
    now += 100;
    notify({ kind: "info", text: "Saved" });
    now += 100;
    notify({ kind: "success", text: "Deleted" });

    expect(emit).toHaveBeenCalledTimes(3);
  });

  it("shows the same notification again once the dedup window has elapsed", () => {
    let now = 1000;
    const emit = vi.fn();
    const notify = createNotifyDeduplicator(emit, { windowMs: 3000, now: () => now });

    notify({ kind: "warning", text: "Rate limited" });
    now += 3000;
    notify({ kind: "warning", text: "Rate limited" });

    expect(emit).toHaveBeenCalledTimes(2);
  });
});

describe("direct panel notify without Element Plus grouping", () => {
  function makeInstance() {
    return createDirectPanelInstance(definePanel({ state: {}, members: {} }), {
      pageKey: "notify-dedup-test",
      url: () => "/notify-dedup-test",
      label: () => "Notify dedup test",
      initial: {},
      text: createPanelText({}, ref("en"), "en"),
      operations: {
        describe: async () => { throw new Error("unused"); },
        read: async () => { throw new Error("unused"); },
        upload: async () => { throw new Error("unused"); },
        prepare: async () => { throw new Error("unused"); },
      },
      confirmOperation: async () => ({ decision: "cancel", named: {} }),
      expandPageComposer: async () => undefined,
      navigate: async () => undefined,
      read: async () => { throw new Error("unused"); },
      readProjection: async () => { throw new Error("unused"); },
      readComponentPackage: {
        resolve: async () => { throw new Error("unused"); },
        asset: async () => { throw new Error("unused"); },
      },
      nested: async () => { throw new Error("unused"); },
    });
  }

  it("renders a single toast without .el-message__badge on rapid duplicate calls", async () => {
    vi.useFakeTimers();
    const instance = makeInstance();

    instance.notify({ kind: "success", text: "Saved successfully" });
    instance.notify({ kind: "success", text: "  Saved successfully " });

    const messages = document.querySelectorAll(".el-message");
    expect(messages).toHaveLength(1);
    expect(messages[0]?.querySelector(".el-message__content")?.textContent?.trim()).toBe("Saved successfully");
    expect(messages[0]?.querySelector(".el-message__badge")).toBeNull();

    // Distinct text still renders normally without a badge.
    instance.notify({ kind: "info", text: "Another update" });
    expect(document.querySelectorAll(".el-message")).toHaveLength(2);
    expect(document.querySelector(".el-message__badge")).toBeNull();

    // After the dedup window expires, the same message can be shown again.
    vi.advanceTimersByTime(DEFAULT_NOTIFY_DEDUP_WINDOW_MS + 10);
    instance.notify({ kind: "success", text: "Saved successfully" });
    expect(document.querySelectorAll(".el-message")).toHaveLength(3);
    expect(document.querySelector(".el-message__badge")).toBeNull();
  });
});

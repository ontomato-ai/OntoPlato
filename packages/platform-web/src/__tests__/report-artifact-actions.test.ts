import { describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import en from "@ontomato/platform-core/locales/base/en";
import ReportArtifactActions from "../../../apps-sdk/src/chat/ReportArtifactActions.vue";
import { panelContextKey } from "@ontomato/panel-runtime/core/context";

const i18n = createI18n({ legacy: false, locale: "en", messages: { en } });

const artifact = (path: string): RuntimeArtifact => ({
  id: "art-1",
  sessionId: "sess-1",
  runId: "run-1",
  toolCallId: null,
  path,
  size: 120,
  sha256: "a".repeat(64),
  mediaType: "text/markdown",
  seq: 1,
  createdAt: "2026-12-10T00:00:00.000Z",
});

const pinned = { panelId: "board-99", groupId: "g1", projectionIds: ["p1"], createdBoard: false };

const OperationButtonStub = defineComponent({
  name: "OperationButton",
  props: {
    operation: { type: String, required: true },
    label: { type: String, default: "" },
    parameters: { type: Object, default: undefined },
  },
  emits: ["done", "error"],
  setup(props, { emit }) {
    return () => h("button", {
      "data-op": props.operation,
      "data-parameters": JSON.stringify(props.parameters ?? null),
      type: "button",
      onClick: () => emit("done", { kind: "success", data: pinned }),
    }, props.label);
  },
});

describe("ReportArtifactActions", () => {
  it("offers PDF for reports and Pin to board for reports, charts and datasets, then opens the board in panel mode", async () => {
    const navigate = vi.fn(async () => undefined);
    const notify = vi.fn();
    const provide = { [panelContextKey as symbol]: { navigate, notify } };
    const mountFor = (path: string) => mount(ReportArtifactActions, {
      props: { artifact: artifact(path), title: "Q4 Sales", pdfOperation: true, pinOperation: true },
      global: { plugins: [i18n], provide, stubs: { OperationButton: OperationButtonStub } },
    });

    expect(mountFor("outputs/notes.md").findAll("button")).toHaveLength(0);
    expect(mountFor("outputs/data.dataset.json").findAll("button").map((b) => b.attributes("data-op"))).toEqual(["pinToBoard"]);
    const chart = mountFor("outputs/sales.chart.json").find("button");
    expect(JSON.parse(chart.attributes("data-parameters")!)).toEqual({
      sessionId: "sess-1", runId: "run-1", artifactId: "art-1", kind: "chart", title: "Q4 Sales",
    });

    const report = mountFor("outputs/reports/q4/report.md");
    const buttons = report.findAll("button");
    expect(buttons.map((b) => b.attributes("data-op"))).toEqual(["downloadReportPdf", "pinToBoard"]);
    expect(JSON.parse(buttons[1]!.attributes("data-parameters")!)).toMatchObject({ kind: "report", artifactId: "art-1" });

    await buttons[1]!.trigger("click");
    await vi.waitFor(() => expect(navigate).toHaveBeenCalledWith("/home?board=board-99"));
    expect(notify).toHaveBeenCalledWith({ kind: "success", text: en.conversationResults.pinnedToBoard });
  });

  it("supports host-shell callback mode including Create PPT only for reports when createPpt is supplied", async () => {
    const downloadPdf = vi.fn(async () => undefined);
    const pinToBoard = vi.fn(async () => ({ ...pinned, skipped: 1 }));
    const createPpt = vi.fn(async () => undefined);

    const nonReport = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/notes.md"), title: "Notes", downloadPdf, pinToBoard, createPpt },
      global: { plugins: [i18n] },
    });
    expect(nonReport.findAll("button")).toHaveLength(0);

    const withoutPpt = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/reports/q4/report.md"), title: "Q4 Sales", downloadPdf, pinToBoard },
      global: { plugins: [i18n] },
    });
    expect(withoutPpt.findAll("button").map((b) => b.attributes("aria-label"))).toEqual([
      en.conversationResults.pdf,
      en.conversationResults.pinToBoard,
    ]);

    const report = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/reports/q4/report.md"), title: "Q4 Sales", downloadPdf, pinToBoard, createPpt },
      global: { plugins: [i18n] },
    });
    const buttons = report.findAll("button");
    expect(buttons.map((b) => b.attributes("aria-label"))).toEqual([
      en.conversationResults.pdf,
      en.conversationResults.pinToBoard,
      en.conversationResults.ppt,
    ]);
    for (const button of buttons) {
      expect(button.text().trim()).toBe("");
      expect(button.attributes("title")).toBeUndefined();
      expect(button.attributes("data-tooltip")).toBe(button.attributes("aria-label"));
    }

    await buttons[0]!.trigger("click");
    expect(downloadPdf).toHaveBeenCalledWith("art-1");

    await buttons[1]!.trigger("click");
    await vi.waitFor(() => expect(report.emitted("openBoard")).toEqual([["board-99"]]));
    expect(pinToBoard).toHaveBeenCalledWith({ sessionId: "sess-1", runId: "run-1", artifactId: "art-1", kind: "report", title: "Q4 Sales" });

    await buttons[2]!.trigger("click");
    expect(createPpt).toHaveBeenCalledWith(
      en.conversationResults.pptRequest.replace("{source}", "outputs/reports/q4/report.md"),
      artifact("outputs/reports/q4/report.md"),
    );
  });

  it("surfaces pre-send working rejections and localizes standalone network rejections without rendering a duplicate toolbar error", async () => {
    const notify = vi.fn();
    const createPpt = vi.fn()
      .mockRejectedValueOnce(new Error("Working"))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const report = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/reports/q4/report.md"), title: "Q4 Sales", createPpt },
      global: {
        plugins: [i18n],
        provide: { [panelContextKey as symbol]: { notify } },
      },
    });

    const pptButton = report.findAll("button").at(-1)!;
    await pptButton.trigger("click");
    await vi.waitFor(() => expect(notify).toHaveBeenCalledWith({ kind: "error", text: "Working" }));

    await pptButton.trigger("click");
    await vi.waitFor(() => expect(notify).toHaveBeenCalledWith({ kind: "error", text: en.assistant.sendNetworkUnreachable }));

    expect(report.findAll("[data-error-display]")).toHaveLength(0);
    expect(report.text()).not.toContain("Failed to fetch");
  });

});

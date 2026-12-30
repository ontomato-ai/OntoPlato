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
      type: "button",
      onClick: () => emit("done", { kind: "success", data: { id: "dash-99", name: "Q4" } }),
    }, props.label);
  },
});

describe("ReportArtifactActions", () => {
  it("renders report operations only for report.md files and opens the created dashboard in panel mode", async () => {
    const navigate = vi.fn(async () => undefined);
    const notify = vi.fn();
    const provide = {
      [panelContextKey as symbol]: {
        navigate,
        notify,
        entryMenu: { value: { panelUses: [{ panelId: "builtin-product-dashboards", path: "/dashboards" }] } },
      },
    };

    const nonReport = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/data.dataset.json"), title: "Data", pdfOperation: true, dashboardOperation: true },
      global: { plugins: [i18n], provide, stubs: { OperationButton: OperationButtonStub } },
    });
    expect(nonReport.findAll("button")).toHaveLength(0);

    const report = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/reports/q4/report.md"), title: "Q4 Sales", pdfOperation: true, dashboardOperation: true },
      global: { plugins: [i18n], provide, stubs: { OperationButton: OperationButtonStub } },
    });
    const buttons = report.findAll("button");
    expect(buttons.map((b) => b.attributes("data-op"))).toEqual(["downloadReportPdf", "createReportDashboard"]);

    await buttons[1]!.trigger("click");
    expect(notify).toHaveBeenCalledWith({ kind: "success", text: en.conversationResults.dashboardSaved });
    expect(navigate).toHaveBeenCalledWith("/dashboards?dashboardId=dash-99");
  });

  it("supports host-shell callback mode including Create PPT only for reports when createPpt is supplied", async () => {
    const downloadPdf = vi.fn(async () => undefined);
    const createDashboard = vi.fn(async () => ({ id: "dash-42" }));
    const createPpt = vi.fn(async () => undefined);

    const nonReport = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/notes.md"), title: "Notes", downloadPdf, createDashboard, createPpt },
      global: { plugins: [i18n] },
    });
    expect(nonReport.findAll("button")).toHaveLength(0);

    const withoutPpt = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/reports/q4/report.md"), title: "Q4 Sales", downloadPdf, createDashboard },
      global: { plugins: [i18n] },
    });
    expect(withoutPpt.findAll("button").map((b) => b.attributes("aria-label"))).toEqual([
      en.conversationResults.pdf,
      en.conversationResults.dashboard,
    ]);

    const report = mount(ReportArtifactActions, {
      props: { artifact: artifact("outputs/reports/q4/report.md"), title: "Q4 Sales", downloadPdf, createDashboard, createPpt },
      global: { plugins: [i18n] },
    });
    const buttons = report.findAll("button");
    expect(buttons.map((b) => b.attributes("aria-label"))).toEqual([
      en.conversationResults.pdf,
      en.conversationResults.dashboard,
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
    await vi.waitFor(() => expect(report.emitted("openDashboard")).toEqual([["dash-42"]]));
    expect(createDashboard).toHaveBeenCalledWith("art-1", "Q4 Sales");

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

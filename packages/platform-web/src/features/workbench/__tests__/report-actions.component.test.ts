import { describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import en from "@ontomato/platform-core/locales/base/en";
import ReportActions from "../components/ReportActions.vue";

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

describe("ReportActions", () => {
  it("renders Download PDF and Create dashboard only for report.md paths", async () => {
    const downloadPdf = vi.fn(async () => undefined);
    const createDashboard = vi.fn(async () => ({ id: "dash-42" }));

    const nonReport = mount(ReportActions, {
      props: { artifact: artifact("outputs/notes.md"), title: "Notes", downloadPdf, createDashboard },
      global: { plugins: [i18n] },
    });
    expect(nonReport.findAll("button")).toHaveLength(0);

    const chart = mount(ReportActions, {
      props: { artifact: artifact("outputs/chart.chart.json"), title: "Chart", downloadPdf, createDashboard },
      global: { plugins: [i18n] },
    });
    expect(chart.findAll("button")).toHaveLength(0);

    const report = mount(ReportActions, {
      props: { artifact: artifact("outputs/reports/q4/report.md"), title: "Q4 Sales", downloadPdf, createDashboard },
      global: { plugins: [i18n] },
    });
    const buttons = report.findAll("button");
    expect(buttons.map((b) => b.text())).toEqual([en.conversationResults.pdf, en.conversationResults.dashboard]);

    await buttons[0]!.trigger("click");
    expect(downloadPdf).toHaveBeenCalledWith("art-1");

    await buttons[1]!.trigger("click");
    await vi.waitFor(() => expect(report.emitted("openDashboard")).toEqual([["dash-42"]]));
    expect(createDashboard).toHaveBeenCalledWith("art-1", "Q4 Sales");
  });
});

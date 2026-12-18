import { afterEach, expect, it, vi } from "vitest";
import { computed, createApp, defineComponent, h, shallowRef } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import publicEn from "@ontomato/platform-core/locales/en";
import { englishMessages, managerMessageTree } from "@ontomato/platform-core/ontology-i18n";
import { storedChartFileSchema, type ChartFile } from "@ontomato/contracts/chart-data";
import type { DirectProjection } from "@ontomato/contracts/product-panels";
import { projectionKey } from "@ontomato/panel-runtime/core/context";
import { panelMemberKey, type PanelMemberContext } from "@ontomato/panel-runtime/core/member";
import type { MemberDataState } from "@ontomato/panel-runtime/core/direct";
import MetricChart from "../../../../../packages/apps-sdk/src/base/MetricChart.vue";

/*
 * MetricChart as a member of a directly rendered panel: the projection's stored chart file (`config.chartFile`) is the
 * drawing, and the platform supplies its `result` (the MetricView's output). The chart draws the file filled with that
 * output, or shows the state of the output when it is not ready, in the product's one presentation. It sends no request
 * of its own and never draws a chart without both.
 *
 * The mistakes this catches: the member reading anything but its `result`; a chart drawn from an earlier output once the
 * output is not ready, or with no chart file; an owner's empty answer, refusal or reason shown as anything but its one
 * presentation.
 */

// The platform's ECharts instance is the chart element's own; here it shows what it was asked to draw.
vi.mock("../../../../../packages/foundation-ui/src/chart/EChart.vue", () => ({
  default: defineComponent({ props: ["option"], setup: (props) => () => h("div", { class: "drawn", "data-rows": JSON.stringify(props.option.dataset?.[0]?.source ?? []) }) }),
}));

const chartFile: ChartFile = storedChartFileSchema.parse({
  dataset: [{ id: "metric", dimensions: ["term", "students"], source: [] }],
  xAxis: { type: "category" },
  yAxis: { type: "value" },
  series: [{ id: "series-0", type: "bar", datasetId: "metric", encode: { x: "term", y: "students" } }],
  ontomato: { display: { formats: { students: { kind: "number" } } } },
});
const output = {
  columns: [{ key: "term", label: "Term", type: "string" }, { key: "students", label: "Students", type: "number" }],
  rows: [{ term: "2025 autumn", students: 31 }, { term: "2026 spring", students: 28 }],
  truncation: null,
};

function mounted(file: ChartFile | null = chartFile, extra: Record<string, unknown> = {}) {
  const result = shallowRef<MemberDataState>({ status: "loading" });
  const used: string[] = [];
  const projection = { id: "enrolment-chart", componentId: "@ontomato/sdk:MetricChart" } as unknown as DirectProjection;
  const member: PanelMemberContext = {
    key: "chart",
    projection,
    inputs: computed(() => ({})),
    // A chart offers no operation.
    operations: computed(() => ({ status: "ready" as const, value: {} })),
    data: {
      use(name) {
        used.push(name);
        if (name === "result") return computed(() => result.value);
        throw new Error(`MetricChart reads no datum '${name}'`);
      },
      observe: (name) => { throw new Error(`Unexpected member observation: ${name}`); },
      follow: () => {},
      read: () => { throw new Error("MetricChart asks for no read of its own"); },
    },
  };
  const element = document.createElement("div");
  document.body.append(element);
  createApp({
    setup() {
      return () => h(MetricChart, { chartFile: file, ...extra });
    },
  })
    .provide(projectionKey, { slot: "chart", projection: projection as never, inputs: {} })
    .provide(panelMemberKey, () => member)
    .use(createI18n({ legacy: false, locale: "en", messages: { en } }))
    .use(ElementPlus)
    .mount(element);
  return { element, result, used };
}

/** The page's words as the shell gives them: the platform's and the manager's, in one tree. */
const en = { ...publicEn, ...managerMessageTree(englishMessages) };

const drawnRows = (element: HTMLElement) => JSON.parse(element.querySelector(".drawn")?.getAttribute("data-rows") ?? "null");

afterEach(() => {
  document.body.innerHTML = "";
});

it("draws the stored chart file with the output the platform supplies, once it is ready", async () => {
  const { element, result, used } = mounted();
  expect(used).toEqual(["result"]);
  await vi.waitFor(() => expect(element.querySelector('[aria-busy="true"]')).not.toBeNull());
  expect(element.querySelector(".drawn")).toBeNull();

  result.value = { status: "ready", value: output };
  await vi.waitFor(() => expect(drawnRows(element)).toEqual(output.rows));

  // A new output on its way: the earlier one is not drawn meanwhile.
  result.value = { status: "loading" };
  await vi.waitFor(() => expect(element.querySelector(".drawn")).toBeNull());
});

it("shows the owner's empty answer, a refusal and a reason in the product's one presentation, never a chart", async () => {
  const { element, result } = mounted();

  result.value = { status: "empty" };
  await vi.waitFor(() => expect(element.querySelector('[data-state="empty"]')?.textContent).toBe(englishMessages.ontology.ovNoChartData));
  expect(element.querySelector(".drawn")).toBeNull();

  result.value = { status: "error", error: { code: "PANEL_READ_FAILED", message: "Parameter term is required" } };
  await vi.waitFor(() => expect(element.querySelector('[role="alert"]')?.textContent).toBe("Parameter term is required"));

  result.value = { status: "forbidden" };
  await vi.waitFor(() => expect(element.querySelector('[data-state="forbidden"]')?.textContent).toBe(publicEn.platform.dataForbidden));
  expect(element.querySelector(".drawn")).toBeNull();
});

it("draws nothing without a chart file, whatever the output is", async () => {
  const { element, result } = mounted(null);
  result.value = { status: "ready", value: output };
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(element.querySelector(".drawn")).toBeNull();
});

it("draws a cut output with the owner's note", async () => {
  const { element, result } = mounted();
  result.value = { status: "ready", value: { ...output, truncation: { truncated: true, rowLimit: 2, truncationHint: "Only the first 2 rows are shown" } } };
  await vi.waitFor(() => expect(element.querySelector('[role="note"]')?.textContent).toBe("Only the first 2 rows are shown"));
  expect(drawnRows(element)).toEqual(output.rows);
});

it("draws only from its result: no static metric passed beside it masks a failed or pending read", async () => {
  expect(Object.keys((MetricChart as { props?: Record<string, unknown> }).props ?? {})).not.toContain("metricOverride");
  const { element, result, used } = mounted(chartFile, { metricOverride: output });
  expect(used).toEqual(["result"]);
  await vi.waitFor(() => expect(element.querySelector('[aria-busy="true"]')).not.toBeNull());
  expect(element.querySelector(".drawn")).toBeNull();

  result.value = { status: "error", error: { code: "PANEL_READ_FAILED", message: "Metric read failed" } };
  await vi.waitFor(() => expect(element.querySelector('[role="alert"]')?.textContent).toBe("Metric read failed"));
  expect(element.querySelector(".drawn")).toBeNull();
});

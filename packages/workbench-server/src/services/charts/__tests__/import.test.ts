import { beforeEach, expect, it, vi } from "vitest";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({ artifact: vi.fn(), content: vi.fn(), resolve: vi.fn(), dataset: vi.fn(), describe: vi.fn() }));
vi.mock("../../assistant/service", () => ({ assistantService: mocks }));
vi.mock("../../personal-board/metric-client", () => ({ BoardMetricClient: class { describe = mocks.describe; } }));
import { prepareChartImport } from "../import";

const owner = { domainId: "domain", userId: "caller" };
const source = { sessionId: "session", runId: "run", artifactId: "chart" };
const artifact = { id: "chart", sessionId: source.sessionId, runId: source.runId, path: "outputs/chart.chart.json" };
const metric = {
  id: "metric", name: "Current metric", status: "PUBLISHED", revision: "r1", outputColumns: [{ key: "name" }, { key: "value" }],
};

function chart(reference: Record<string, unknown>) {
  return {
    dataset: [{ id: "metric", dimensions: ["name", "value"], source: [{ name: "Archived", value: 999 }] }],
    series: [{ id: "main", type: "bar", datasetId: "metric", encode: { x: "name", y: "value" } }], ontomato: reference,
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.artifact.mockResolvedValue(artifact);
  mocks.content.mockResolvedValue(Buffer.from(JSON.stringify(chart({ metric: { metricId: "metric", parameters: { year: 2026 } } }))));
  mocks.describe.mockResolvedValue({ metric });
});

it("returns the stored drawing and executable metric reference", async () => {
  const result = await prepareChartImport(owner, { token: "caller" }, source);
  expect(result.query).toEqual({ metricId: "metric", parameters: { year: 2026 } });
  expect(result.chartFile.dataset[0].source).toEqual([]);
  expect(result.chartFile.ontomato).not.toHaveProperty("metric");
  expect(result.metric).toEqual({ name: metric.name, status: metric.status, revision: metric.revision });
  expect(mocks.artifact).toHaveBeenCalledWith(source.sessionId, source.artifactId, owner);
});

it("resolves a dataset's named metric binding within the chart's run", async () => {
  const path = "outputs/accepted.dataset.json";
  mocks.content.mockResolvedValue(Buffer.from(JSON.stringify(chart({ dataset: { path } }))));
  mocks.resolve.mockResolvedValue({ artifact: { ...artifact, id: "accepted", path } });
  mocks.dataset.mockResolvedValue({ payload: {
    title: "Accepted", execution: { receiptId: "receipt" }, recipe: { kind: "metric", metricId: "metric", revision: "r1", bindingId: "quarter", parameters: {} },
  } });
  mocks.describe.mockResolvedValue({ metric, parameters: { quarter: 4 } });
  expect((await prepareChartImport(owner, {}, source)).query).toEqual({ metricId: "metric", parameters: { quarter: 4 } });
  expect(mocks.describe).toHaveBeenCalledWith("metric", "quarter");
  expect(mocks.resolve).toHaveBeenCalledWith(source.sessionId, source.runId, path, owner);
});

it("refuses a chart whose columns do not match the metric", async () => {
  mocks.describe.mockResolvedValue({ metric: { ...metric, outputColumns: [{ key: "name" }] } });
  await expect(prepareChartImport(owner, {}, source)).rejects.toMatchObject({ status: 422, details: { missingColumns: ["value"] } });
});

it("does not read an artifact from another run", async () => {
  mocks.artifact.mockResolvedValue({ ...artifact, runId: "other" });
  await expect(prepareChartImport(owner, {}, source)).rejects.toMatchObject({ status: 404 });
  expect(mocks.content).not.toHaveBeenCalled();
});

it("propagates capability denial", async () => {
  mocks.describe.mockRejectedValue(new HttpError(403, "Denied", "FORBIDDEN"));
  await expect(prepareChartImport(owner, {}, source)).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
});

it("reports malformed JSON as a chart file boundary error", async () => {
  mocks.content.mockResolvedValue(Buffer.from("{invalid"));
  await expect(prepareChartImport(owner, {}, source)).rejects.toMatchObject({ status: 422, code: "INVALID_CHART_FILE" });
});

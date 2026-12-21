import type { ChartImportRequest, ChartImportResponse } from "@ontomato/contracts/chart-import";
import type { AssistantOwner } from "../assistant/store";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { boardArtifact, prepareBoardChart } from "../personal-board/artifacts";
import { BoardMetricClient } from "../personal-board/metric-client";

export async function prepareChartImport(
  owner: AssistantOwner, credentials: AssistantCredentials, source: ChartImportRequest,
): Promise<ChartImportResponse> {
  const artifact = await boardArtifact(owner, source);
  const { name, chartFile, query, metric } = await prepareBoardChart(owner, artifact, new BoardMetricClient(owner.domainId, credentials));
  if (!metric) throw new HttpError(422, "Chart requires an existing executable metric", "METRIC_REFERENCE_REQUIRED");
  return { name, chartFile, query: { ...query, metricId: metric.id }, metric: { name: metric.name, status: metric.status, revision: metric.revision }, source };
}

import { posix } from "node:path";
import { splitChartFileForStorage, type ChartFile, type ChartMetricReference } from "@ontomato/contracts/chart-data";
import type { PersonalBoardPinInput } from "@ontomato/contracts/platform-home";
import { personalMetricPlaceholder, type PersonalMetricSettlement } from "@ontomato/contracts/java-product-storage";
import type { MetricDescription } from "@ontomato/contracts/metric-view";
import { assistantService } from "../assistant/service";
import type { AssistantOwner } from "../assistant/store";
import { HttpError } from "../../utils/errors";
import { BoardMetricClient } from "./metric-client";
import { reportBoardReferences } from "./reference-planning";
import { validateChartOutput } from "./validation";

type Artifact = Awaited<ReturnType<typeof assistantService.artifact>>;
type ArtifactRun = Pick<PersonalBoardPinInput, "sessionId" | "runId">;
export type PreparedBoardItem = {
  name: string;
  chartFile?: ChartFile;
  query: ChartMetricReference;
  settlement?: PersonalMetricSettlement;
  metric?: MetricDescription;
};

async function resolvePath(owner: AssistantOwner, source: ArtifactRun, path: string) {
  const { artifact } = await assistantService.resolve(source.sessionId, source.runId, path, owner);
  if (!artifact) throw new HttpError(404, "Conversation artifact not found", "NOT_FOUND");
  return requireRunArtifact(artifact, source);
}

function requireRunArtifact(artifact: Artifact, source: ArtifactRun) {
  if (artifact.runId !== source.runId || artifact.sessionId !== source.sessionId || !artifact.path.startsWith("outputs/"))
    throw new HttpError(404, "Conversation artifact not found", "NOT_FOUND");
  return artifact;
}

export async function boardArtifact(owner: AssistantOwner, source: ArtifactRun & Pick<PersonalBoardPinInput, "artifactId" | "artifactPath">) {
  if (source.artifactId !== undefined) {
    return requireRunArtifact(await assistantService.artifact(source.sessionId, source.artifactId, owner), source);
  }
  return resolvePath(owner, source, source.artifactPath!);
}

async function datasetQuery(owner: AssistantOwner, artifact: Artifact, metrics: BoardMetricClient) {
  if (!artifact.path.endsWith(".dataset.json"))
    throw new HttpError(422, "Expected a dataset artifact", "INVALID_BOARD_ARTIFACT");
  const { payload } = await assistantService.dataset(artifact.sessionId, artifact.id, owner);
  const { recipe } = payload;
  if (recipe.kind !== "files" && recipe.kind !== "metric")
    throw new HttpError(422, "Dataset recipe cannot be settled", "DATASET_SOURCE_UNAVAILABLE");
  const descriptor = recipe.kind === "metric" ? await metrics.describe(recipe.metricId, recipe.bindingId) : undefined;
  if (recipe.kind === "metric" && descriptor?.metric.revision !== recipe.revision)
    throw new HttpError(409, "Metric revision changed since the dataset was produced", "METRIC_SPEC_CHANGED");
  const settlement = {
    metricRefKey: artifact.id,
    source: { sessionId: artifact.sessionId, runId: artifact.runId, artifactId: artifact.id },
    question: payload.question,
    recipe,
    receiptId: payload.execution.receiptId,
    title: payload.title.slice(0, 200),
  };
  const metricId = personalMetricPlaceholder(artifact.id);
  return {
    name: payload.title.slice(0, 200),
    query: { metricId, parameters: descriptor?.parameters ?? recipe.parameters },
    settlement,
    metric: descriptor?.metric,
    columns: descriptor?.metric.outputColumns ?? payload.columns,
  };
}

export async function prepareBoardChart(owner: AssistantOwner, artifact: Artifact, metrics: BoardMetricClient): Promise<PreparedBoardItem & { chartFile: ChartFile }> {
  if (!artifact.path.endsWith(".chart.json"))
    throw new HttpError(422, "Expected a chart artifact", "INVALID_BOARD_ARTIFACT");
  let raw: unknown;
  try {
    raw = JSON.parse((await assistantService.content(artifact.sessionId, artifact.id, owner)).toString("utf8"));
  } catch (error) {
    if (error instanceof SyntaxError) throw new HttpError(422, "Chart file is not valid JSON", "INVALID_CHART_FILE");
    throw error;
  }
  const split = splitChartFileForStorage(raw);
  if (!split.ok) throw new HttpError(422, "Invalid chart file", split.code, split);
  const name = posix.basename(artifact.path).slice(0, 200);
  if (split.metric) {
    const { metric } = await metrics.describe(split.metric.metricId);
    const { metricId, parameters } = split.metric;
    const settlement: PersonalMetricSettlement = {
      metricRefKey: artifact.id,
      source: { sessionId: artifact.sessionId, runId: artifact.runId, artifactId: artifact.id },
      question: name,
      title: name,
      recipe: { kind: "metric", metricId, revision: metric.revision, parameters },
    };
    return { name, chartFile: validateChartOutput(split.file, metric.outputColumns),
      query: { metricId: personalMetricPlaceholder(artifact.id), parameters }, settlement, metric };
  }
  if (!split.dataset)
    throw new HttpError(422, "Chart requires a metric or dataset reference", "METRIC_REFERENCE_REQUIRED");
  const dataset = await resolvePath(owner, artifact, split.dataset.path);
  const { query, settlement, metric, columns } = await datasetQuery(owner, dataset, metrics);
  return { name, chartFile: validateChartOutput(split.file, columns), query, settlement, metric };
}

export async function prepareBoardItems(owner: AssistantOwner, input: PersonalBoardPinInput, metrics: BoardMetricClient): Promise<PreparedBoardItem[]> {
  const artifact = await boardArtifact(owner, input);
  if (input.kind === "chart") return [await prepareBoardChart(owner, artifact, metrics)];
  if (input.kind === "dataset") return [await datasetQuery(owner, artifact, metrics)];
  if (!artifact.path.endsWith(".md")) throw new HttpError(422, "Expected a report artifact", "INVALID_BOARD_ARTIFACT");
  const markdown = (await assistantService.content(artifact.sessionId, artifact.id, owner)).toString("utf8");
  const paths = reportBoardReferences(markdown, artifact.path);
  if (!paths.length) throw new HttpError(422, "Report has no chart or dataset references", "PERSONAL_BOARD_NO_REPORT_ITEMS");
  return Promise.all(paths.map(async path => {
    const part = await resolvePath(owner, artifact, path);
    return path.endsWith(".chart.json") ? prepareBoardChart(owner, part, metrics) : datasetQuery(owner, part, metrics);
  }));
}

import { z } from "zod";
import type { ChartFile, ChartMetricReference } from "./chart-data";
import type { MetricDescription } from "./metric-view";

/** A chart artifact of the caller's own conversation run; the server reads and verifies it, never the client. */
export const chartImportSourceSchema = z.object({
  sessionId: z.string().uuid(), runId: z.string().uuid(), artifactId: z.string().uuid(),
}).strict();
export type ChartImportRequest = z.infer<typeof chartImportSourceSchema>;
/** A verified chart artifact ready to become a `MetricChart` projection: `config.chartFile` plus its metric reference. */
export type ChartImportResponse = {
  /** The artifact's file name, used as the default title. */
  name: string;
  chartFile: ChartFile;
  query: ChartMetricReference;
  metric: Pick<MetricDescription, "name" | "status" | "revision">;
  source: ChartImportRequest;
};

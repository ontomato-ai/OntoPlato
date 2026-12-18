import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { metricResultParameters } from "@ontomato/contracts/metric-view";
import type { ChartMetricReference } from "@ontomato/contracts/chart-data";
import { METRIC_VIEW } from "@ontomato/contracts/platform-object-types";
import type { JavaPanelRead } from "../product-panels/java-panel-reads";
import { ownerReadRegistration, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";

export function metricCall({ metricId, parameters }: Pick<ChartMetricReference, "metricId" | "parameters">): NonNullable<JavaPanelRead["call"]> {
  return { type: METRIC_VIEW, name: "result", parameters: { primaryKey: metricId, parameters } };
}

export const metricDataReadRegistrations: RegisteredDataReadRegistration[] = [
  ownerReadRegistration(METRIC_VIEW, "result", ({ selection, params }) => ({
    call: metricCall({ metricId: selection.primaryKey!, parameters: metricResultParameters(runtimeJsonObjectSchema.parse(params)) }),
    present: payload => payload,
  }),
    { messageOnlyCodes: ["ONTOLOGY_QUERY_FAILED", "METRIC_VIEW_NOT_FOUND", "METRIC_VIEW_NOT_EXECUTABLE"] }),
];

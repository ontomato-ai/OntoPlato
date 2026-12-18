import { storedChartFileSchema, validateStoredChartFile } from "@ontomato/contracts/chart-data";
import { productProjectionInputSchema } from "@ontomato/contracts/product-panels";
import type { MetricColumn } from "@ontomato/contracts/metric-view";
import { HttpError } from "../../utils/errors";

export function validateChartOutput(file: unknown, columns: readonly Pick<MetricColumn, "key">[]) {
  const chart = storedChartFileSchema.parse(file);
  const checked = validateStoredChartFile(chart, columns);
  if (!checked.ok) throw new HttpError(422, "Chart does not match MetricView output", checked.code, checked);
  return chart;
}

export function validateBoardProjection(input: unknown) {
  const checked = productProjectionInputSchema.safeParse(input);
  if (!checked.success)
    throw new HttpError(422, "Invalid personal board projection", "PERSONAL_BOARD_INVALID_PROJECTION", { issues: checked.error.issues });
  return checked.data;
}

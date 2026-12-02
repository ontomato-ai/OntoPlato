import { describe, expect, it } from "vitest";

import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const monorepoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../../../../../..");
const chartSkillEntry = join(monorepoRoot, "skills/en/ontoplato-chart/scripts/index.mjs");
if (!existsSync(chartSkillEntry)) {
  execFileSync(process.execPath, [join(monorepoRoot, "ontomato/packages/skill-scripts/build.mjs"), "--no-binaries"], { stdio: "inherit" });
}
const { chartFile } = await import(pathToFileURL(chartSkillEntry).href);

const rows = [
  { equipment_type: "A", temperature: 30 },
  { equipment_type: "B", temperature: 35 },
];

describe("echarts chart file skill", () => {
  it("writes a chart file from rows with the columns it uses", async () => {
    const file = await chartFile({
      chartType: "bar",
      name: "equipment-temperature",
      data: rows,
      fields: { xAxis: "equipment_type", yAxis: "temperature" },
      source: { metric: { metricId: "equipment-health", parameters: { line: "A" } } },
    });
    expect(file.dataset[0].source).toEqual(rows);
    expect(file.series[0]).toMatchObject({
      type: "bar",
      datasetId: "metric",
      encode: { x: "equipment_type", y: "temperature" },
    });
    expect(file.ontomato.metric).toEqual({ metricId: "equipment-health", parameters: { line: "A" } });
  });

  it("rejects a role whose column is absent from the rows", async () => {
    await expect(chartFile({
      chartType: "bar",
      name: "broken",
      data: [{ equipment_type: "A" }],
      fields: { xAxis: "equipment_type", yAxis: "temperature" },
    })).rejects.toThrow(/temperature/);
  });
});

import { pathToFileURL } from "node:url";
import { chartFile as create, main } from "./chart.mjs";
import { assertRegions } from "./regions.mjs";

export const chartFile = (input, skill = "ontoplato-chart") =>
  create(input, skill, assertRegions);

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await main("ontoplato-chart", assertRegions);
}

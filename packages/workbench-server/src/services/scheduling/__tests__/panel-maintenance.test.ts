import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { builtinPanelFile } from "../../../../../builtin-panels/index.mjs";

const source = (file: string) =>
  readFileSync(builtinPanelFile("schedules", file), "utf8");

it("keeps ontology Trigger maintenance read-only while preserving the enabled switch", () => {
  const html = source("panel.html");
  const module = source("panel.mjs");

  expect(html).toMatch(/<sdk-button\s+v-if="inline"\s+ref="createButton"/s);
  expect(html).toContain(':values="taskValues"');
  expect(html).not.toMatch(/<sdk-button\s+v-if="!inline"\s+ref="createButton"/s);
  expect(html).not.toMatch(/v-if="detailPauseCode === 'definition_changed'"/);
  expect(module).toContain("rowActions: { maxVisible: 0, items: [] }");
});

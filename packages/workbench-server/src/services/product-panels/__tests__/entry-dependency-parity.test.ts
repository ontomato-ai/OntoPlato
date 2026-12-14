import type { PoolClient } from "pg";
import { applicationPanelInputsSchema } from "@ontomato/contracts/product-catalogue-values";
import { expect, test, vi } from "vitest";
import fixture from "../../../../../../scripts/workbench/fixtures/entry-dependencies.json";
import { findCurrentProduct } from "../../../infrastructure/product-current";
import { agentDependency, entryDependencyCompiler, mergeDependencies } from "../entry-dependency-compiler";

vi.mock("../../../infrastructure/product-current", () => ({ findCurrentProduct: vi.fn() }));

test.each(fixture.entries)("compiles the shared $use.id entry fixture in Workbench", async ({ use, expected }) => {
  vi.mocked(findCurrentProduct).mockImplementation(async (domainId, kind, id) => {
    const record = fixture.definitions.find(record => record.id === id && record.kind === kind.toUpperCase());
    return record && { id, domainId, ownerId: null, definition: record.definition, revision: 1,
      createdAt: new Date(0), updatedAt: new Date(0) };
  });

  const compile = entryDependencyCompiler({} as PoolClient, fixture.domainId);
  const roots = new Set([use.panelId, fixture.application.panelSettings.framePanelId]);
  const inputs = applicationPanelInputsSchema.optional().parse(use.inputs);
  if (inputs && use.panelId !== fixture.application.panelSettings.framePanelId) roots.delete(use.panelId);
  const panels = await Promise.all([...roots].map(id => compile(id)));
  if (inputs) panels.push(await compile(use.panelId, inputs));
  const agents = use.defaultAgent ? [agentDependency(use.defaultAgent.id)] : [];
  expect(mergeDependencies(agents, ...panels.map(panel => panel.dependencies))).toEqual(expected);
});

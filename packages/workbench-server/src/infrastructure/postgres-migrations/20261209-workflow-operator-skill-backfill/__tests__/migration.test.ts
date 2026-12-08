import { beforeEach, expect, it, vi } from "vitest";
import { platformSkillRef, type RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";
import type { QueryableClient } from "../../helpers";
import { migrateWorkflowOperatorSkill } from "../migration";

const query = vi.fn();
vi.mock("../../../postgres", () => ({ qualifiedTable: (name: string) => `"${name}"` }));

const analyst: RuntimeSkillSelection = { ...platformSkillRef("ontoplato-analyst"), preload: true };
const pageOperator: RuntimeSkillSelection = platformSkillRef("ontoplato-page-operator");
const workflowOperator: RuntimeSkillSelection = platformSkillRef("ontoplato-workflow-operator");
const customSkill: RuntimeSkillSelection = { namespace: { kind: "domain", domainId: "d1" }, name: "custom-ops" };
const client = () => ({ query }) as unknown as QueryableClient;
const updatePayload = (call: unknown[]) => JSON.parse((call[1] as unknown[])[1] as string) as RuntimeSkillSelection[];

beforeEach(() => query.mockReset());

it("appends ontoplato-workflow-operator to existing regular presets while preserving custom skills", async () => {
  query.mockResolvedValueOnce({
    rows: [
      { id: "regular-default", kind: "regular", skills: [analyst, pageOperator] },
      { id: "regular-custom", kind: "regular", skills: [analyst, customSkill] },
    ],
  }).mockResolvedValue({ rowCount: 1 });

  expect(await migrateWorkflowOperatorSkill(client())).toEqual({ updated: 2 });
  const updates = new Map(query.mock.calls.slice(1).map(call => [(call[1] as unknown[])[0], updatePayload(call)]));
  expect(updates.get("regular-default")).toEqual([analyst, pageOperator, workflowOperator]);
  expect(updates.get("regular-custom")).toEqual([analyst, customSkill, workflowOperator]);
});

it("skips regular presets that already have ontoplato-workflow-operator and ignores other agent kinds", async () => {
  query.mockResolvedValueOnce({
    rows: [
      { id: "regular-ready", kind: "regular", skills: [analyst, workflowOperator] },
      { id: "analysis-preset", kind: "analysis", skills: [analyst] },
      { id: "custom-agent", kind: "custom", skills: [analyst] },
    ],
  });

  expect(await migrateWorkflowOperatorSkill(client())).toEqual({ updated: 0 });
  expect(query).toHaveBeenCalledTimes(1);
});

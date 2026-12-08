import { platformSkillRef, runtimeSkillKey, type RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";
import { qualifiedTable as t } from "../../postgres";
import type { QueryableClient } from "../helpers";

export const WORKFLOW_OPERATOR_SKILL_VERSION = "20261209_workflow_operator_skill_backfill_v1";
export const WORKFLOW_OPERATOR_SKILL_NAME = "regular assistant workflow operator skill backfill";

const WORKFLOW_OPERATOR_SKILL: RuntimeSkillSelection = platformSkillRef("ontoplato-workflow-operator");
const workflowOperatorKey = runtimeSkillKey(WORKFLOW_OPERATOR_SKILL);

type Row = { id: string; kind: string; skills: RuntimeSkillSelection[] };

/** Ensure existing default Assistant presets include workflow-operator for Praxis inbox and approvals. */
export async function migrateWorkflowOperatorSkill(client: QueryableClient) {
  const rows = (await client.query(
    `SELECT id,kind,skills FROM ${t("assistant_agents")} WHERE kind='regular'`,
  )).rows as Row[];
  let updated = 0;
  for (const row of rows) {
    if (row.kind !== "regular") continue;
    const keys = row.skills.map(runtimeSkillKey);
    if (keys.includes(workflowOperatorKey)) continue;
    const next = [...row.skills, WORKFLOW_OPERATOR_SKILL];
    await client.query(`UPDATE ${t("assistant_agents")} SET skills=$2::jsonb WHERE id=$1`, [row.id, JSON.stringify(next)]);
    updated++;
  }
  return { updated };
}

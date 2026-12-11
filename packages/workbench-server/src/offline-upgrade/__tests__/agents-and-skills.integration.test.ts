import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { randomUUID } from "node:crypto";
import pg from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { overrideContentPaths } from "../../content/layout";
import { SkillScanner } from "../../core/skills/discovery/scanner";
import { REPORT_PPT_SKILL_VERSION } from "../../infrastructure/postgres-migrations/20261112-report-ppt-skill/migration";
import { SKILL_ENABLE_RETIREMENT_VERSION } from "../../infrastructure/postgres-migrations/20261112-skill-enable-retirement/migration";
import { presetAgents } from "../../services/assistant/preset-definitions";

const state = vi.hoisted(() => ({ pool: undefined as pg.Pool | undefined, schema: "" }));
vi.mock("../../infrastructure/postgres", () => ({
  getPostgresPool: () => state.pool,
  qualifiedTable: (name: string) => `"${state.schema}"."${name}"`,
}));

import { runOfflineAgentsAndSkillsUpgrade } from "../agents-and-skills";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");

function writeFile(filePath: string, content: string): void {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, content, "utf8");
}

describe("runOfflineAgentsAndSkillsUpgrade (PostgreSQL integration)", () => {
  let tempRoot: string;
  let domainSkillsRoot: string;

  beforeAll(async () => {
    state.schema = "offline_agents_upgrade_" + randomUUID().replaceAll("-", "");
    state.pool = new pg.Pool({ connectionString: database });
    await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
    // Populate only a 4.1.9 table shape; none of the 5.0 workbench tables (including assistant_agents) exist yet.
    await state.pool.query(`
      CREATE TABLE "${state.schema}"."analysis_agents" (
        id text PRIMARY KEY,
        domain_id text NOT NULL,
        name text NOT NULL
      )
    `);

    tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ontomato-offline-agents-pg-"));
    domainSkillsRoot = path.join(tempRoot, "data", "domain-skills");
    const promptsRoot = path.join(tempRoot, "prompts");
    const publicSkills = path.join(tempRoot, "public-skills");

    writeFile(
      path.join(promptsRoot, "assistant", "analysis", "system.md"),
      "You are the 5.0 default business analyst.",
    );
    writeFile(
      path.join(publicSkills, "en", "ontoplato-chart", "SKILL.md"),
      "---\nname: ontoplato-chart\ndescription: Chart builder\n---\n# Chart\nBody\n",
    );
    writeFile(
      path.join(publicSkills, "en", "ontoplato-report", "SKILL.md"),
      "---\nname: ontoplato-report\ndescription: Report generator\n---\n# Report\nBody\n",
    );
    writeFile(
      path.join(publicSkills, "en", "ontoplato-query", "SKILL.md"),
      "---\nname: ontoplato-query\ndescription: Query ontology\n---\n# Query\nBody\n",
    );

    overrideContentPaths({
      runtimeRoot: tempRoot,
      prompts: [{ from: promptsRoot, to: "." }],
      skillsRoot: publicSkills,
      knowledgeRoot: path.join(tempRoot, "knowledge"),
      runtimeResources: [],
    });
  });

  afterAll(async () => {
    if (tempRoot) fs.rmSync(tempRoot, { recursive: true, force: true });
    if (state.pool) {
      await state.pool.query(`DROP SCHEMA IF EXISTS "${state.schema}" CASCADE`);
      await state.pool.end();
    }
  });

  it("creates legacy assistant_agents schema and migrates a 4.1.9 agent and skill on a fresh 4.1.9 schema", async () => {
    const domainId = "d1";
    const legacyAgentId = "22222222-2222-4222-8222-222222222222";
    const domainDir = path.join(domainSkillsRoot, domainId);

    writeFile(
      path.join(domainDir, "knowledge", "analysis", "sales-playbook", "SKILL.md"),
      [
        "---",
        "name: sales-playbook",
        "description: Sales KPI definitions for domain d1",
        "type: knowledge",
        "category: analysis",
        "---",
        "# Sales Playbook",
        "Always exclude cancelled orders.",
      ].join("\n"),
    );

    const input = {
      domains: [domainId],
      domainSkillsRoot,
      defaultLocale: "en",
      domainDefaultModels: { [domainId]: "chat-default" },
      legacyAgents: [
        {
          id: legacyAgentId,
          domain_id: domainId,
          name: "Sales Loop Assistant",
          description: "Migrated from 4.1.9",
          execution_mode: "loop" as const,
          loop_prompt: "Focus on quarterly sales KPIs.",
          enabled_skill_ids: ["sales-playbook"],
          enabled_visualization_skill_ids: ["echarts"],
          enabled_mcp_service_names: [],
          enabled_action_ids: [],
          enabled_metric_view_ids: [],
          class_names: ["Order"],
          graph_scope: { mode: "panorama" as const },
          is_enabled: true,
          sort_order: 1,
          report_deliverable_enabled: true,
          created_at: 1000,
        },
      ],
    };

    const client = await state.pool!.connect();
    try {
      const firstRun = await runOfflineAgentsAndSkillsUpgrade(client, input);
      expect(firstRun.skills).toEqual([
        expect.objectContaining({
          domainId,
          skillId: "sales-playbook",
          status: "converted",
        }),
      ]);
      expect(firstRun.agents).toEqual([
        expect.objectContaining({
          domainId,
          sourceId: legacyAgentId,
          targetId: legacyAgentId,
          status: "converted",
          enabled: true,
        }),
      ]);

      // Verify assistant_agents DDL and rows directly in PostgreSQL.
      const rows = (
        await client.query<{
          id: string;
          kind: string;
          name: string;
          enabled: boolean;
          system_prompt: string | null;
          skills: unknown[];
          class_names: string[];
          execution_user_id: string | null;
          owner_id: string | null;
          model_reference_migrated: boolean;
        }>(
          `SELECT id::text AS id, kind, name, enabled, system_prompt, skills, class_names,
                  execution_user_id, owner_id, model_reference_migrated
             FROM "${state.schema}"."assistant_agents"
            WHERE domain_id = $1
            ORDER BY sort_order ASC`,
          [domainId],
        )
      ).rows;

      expect(rows).toHaveLength(presetAgents.length + 1);

      const presetRows = rows.filter((row) => presetAgents.some((preset) => preset.kind === row.kind));
      expect(presetRows).toHaveLength(presetAgents.length);
      for (const presetRow of presetRows) {
        expect(presetRow.system_prompt).toBeNull();
        expect(presetRow.owner_id).toBeNull();
        expect(presetRow.execution_user_id).toBeNull();
        expect(presetRow.model_reference_migrated).toBe(true);
      }

      const customRow = rows.find((row) => row.id === legacyAgentId);
      expect(customRow).toBeDefined();
      expect(customRow).toMatchObject({
        id: legacyAgentId,
        kind: legacyAgentId,
        name: "Sales Loop Assistant",
        enabled: true,
        class_names: ["Order"],
        execution_user_id: null,
        owner_id: null,
        model_reference_migrated: true,
      });
      expect(customRow!.system_prompt).toContain("Focus on quarterly sales KPIs.");
      expect(customRow!.skills).toEqual(
        expect.arrayContaining([
          expect.objectContaining({
            namespace: { kind: "domain", domainId },
            name: "sales-playbook",
          }),
        ]),
      );

      // Verify retired migrations were recorded in schema_migrations.
      const migrations = (
        await client.query<{ version: string }>(
          `SELECT version FROM "${state.schema}"."schema_migrations" ORDER BY version ASC`,
        )
      ).rows.map((row) => row.version);
      expect(migrations).toEqual(
        expect.arrayContaining([SKILL_ENABLE_RETIREMENT_VERSION, REPORT_PPT_SKILL_VERSION]),
      );

      // Verify converted 5.0 domain skill passes SkillScanner.
      const scanned = await new SkillScanner(domainDir).scan();
      expect(scanned.map((s) => s.id)).toEqual(["sales-playbook"]);

      // Re-running on the same PostgreSQL schema must be idempotent.
      const secondRun = await runOfflineAgentsAndSkillsUpgrade(client, input);
      expect(secondRun.agents).toEqual([
        expect.objectContaining({
          sourceId: legacyAgentId,
          status: "preserved",
        }),
      ]);
      const countAfterRerun = (
        await client.query<{ count: string }>(
          `SELECT count(*)::text AS count FROM "${state.schema}"."assistant_agents" WHERE domain_id = $1`,
          [domainId],
        )
      ).rows[0]?.count;
      expect(Number(countAfterRerun)).toBe(presetAgents.length + 1);
    } finally {
      client.release();
    }
  });
});

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { randomUUID } from "node:crypto";
import pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { overrideContentPaths } from "../../content/layout";
import { presetAgents } from "../../services/assistant/preset-definitions";
import type { StoredAgentDefinition } from "../../services/assistant/store";
import { runOfflineAgentsAndSkillsUpgrade } from "../agents-and-skills";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");

function writeFile(filePath: string, content: string | Buffer): void {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, content);
}

describe("runOfflineAgentsAndSkillsUpgrade (PostgreSQL integration)", () => {
  let pool: pg.Pool;
  let schema: string;
  let tempRoot: string;
  let domainSkillsRoot: string;

  beforeAll(async () => {
    schema = "offline_agents_upgrade_" + randomUUID().replaceAll("-", "");
    pool = new pg.Pool({ connectionString: database });
    await pool.query(`CREATE SCHEMA "${schema}"`);
    await pool.query(`
      CREATE TABLE "${schema}"."model_settings" (
        domain_id text PRIMARY KEY,
        settings jsonb NOT NULL
      )
    `);
    await pool.query(
      `INSERT INTO "${schema}"."model_settings" (domain_id, settings) VALUES ($1, $2::jsonb)`,
      ["d1", JSON.stringify({ defaultModel: "chat-default" })],
    );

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
    if (pool) {
      await pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
      await pool.end();
    }
  });

  it("reads runtime default models without creating assistant_agents or mutating domain-skills on disk", async () => {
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
    const binaryTemplate = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0xff, 0xfe, 0x00]);
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "sales-playbook", "assets", "template.docx"),
      binaryTemplate,
    );

    const prevRuntimeSchema = process.env.AGENT_RUNTIME_SCHEMA;
    process.env.AGENT_RUNTIME_SCHEMA = schema;
    const client = await pool.connect();
    try {
      const input = {
        domains: [domainId],
        domainSkillsRoot,
        defaultLocale: "en",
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

      // Confirm no legacy assistant_agents table was created in PostgreSQL.
      const legacyTable = await client.query<{ present: boolean }>(
        `SELECT to_regclass('public.assistant_agents') IS NOT NULL AS present`,
      );
      expect(legacyTable.rows[0]?.present).toBe(false);

      // Verify staged storageItems include the domain skill, all 5 presets, and the custom agent with edges.
      const skillItems = firstRun.storageItems.filter((item) => item.kind === "SKILL");
      expect(skillItems).toHaveLength(1);
      expect(skillItems[0]).toMatchObject({
        domainId,
        kind: "SKILL",
        id: "sales-playbook",
        ownerId: null,
        name: "Sales Playbook",
        status: "ACTIVE",
        references: [],
      });
      const skillFiles = (skillItems[0].definition as { files: { path: string; content: string }[] }).files;
      expect(skillFiles.map((f) => f.path)).toEqual(["SKILL.md", "assets/template.docx"]);
      expect(Buffer.from(skillFiles.find((f) => f.path === "assets/template.docx")!.content, "base64"))
        .toEqual(binaryTemplate);

      const agentItems = firstRun.storageItems.filter((item) => item.kind === "AGENT");
      expect(agentItems).toHaveLength(presetAgents.length + 1);
      for (const item of agentItems) {
        expect("modelReferenceMigrated" in item.definition).toBe(false);
      }

      const customItem = agentItems.find((item) => item.id === legacyAgentId)!;
      const customDef = customItem.definition as unknown as StoredAgentDefinition;
      expect(customDef).toMatchObject({
        kind: legacyAgentId,
        name: "Sales Loop Assistant",
        enabled: true,
        classNames: ["Order"],
        executionUserId: null,
      });
      expect(customDef.systemPrompt).toContain("Focus on quarterly sales KPIs.");
      expect(customItem.references).toEqual([
        { targetKind: "SKILL", targetId: "sales-playbook", usage: "agent.skill" },
      ]);

      // Rerun with existingAgents & existingSkills from Java unified storage produces zero new writes.
      const secondRun = await runOfflineAgentsAndSkillsUpgrade(client, {
        ...input,
        existingAgents: {
          [domainId]: agentItems.map((item) => ({ id: item.id, kind: String(item.definition.kind) })),
        },
        existingSkills: {
          [domainId]: skillItems.map((item) => item.id),
        },
      });
      expect(secondRun.agents).toEqual([
        expect.objectContaining({
          sourceId: legacyAgentId,
          status: "preserved",
        }),
      ]);
      expect(secondRun.storageItems).toEqual([]);
    } finally {
      if (prevRuntimeSchema === undefined) {
        delete process.env.AGENT_RUNTIME_SCHEMA;
      } else {
        process.env.AGENT_RUNTIME_SCHEMA = prevRuntimeSchema;
      }
      client.release();
    }
  });
});

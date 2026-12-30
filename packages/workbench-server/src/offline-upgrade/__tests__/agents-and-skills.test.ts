import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";
import { DOMAIN_SKILL_MAX_PACKAGE_BYTES } from "@ontomato/contracts/skills";
import { overrideContentPaths } from "../../content/layout";
import type { QueryableClient } from "../../infrastructure/postgres-migrations/helpers";
import type { StoredAgentDefinition } from "../../services/assistant/store";
import { presetAgents } from "../../services/assistant/preset-definitions";
import { runOfflineAgentsAndSkillsUpgrade, type OfflineStorageItem } from "../agents-and-skills";

/** Read-only fake client exposing only `agent_runtime.model_settings` and rejecting any writes. */
class ReadOnlyRuntimeModelClient {
  readonly runtimeDefaultModels = new Map<string, string | null>();

  readonly query: QueryableClient["query"] = (async (sql: string) => {
    const text = sql.replace(/\s+/g, " ").trim();
    if (text.startsWith("SELECT to_regclass('agent_runtime.model_settings')")) {
      return { rows: [{ present: this.runtimeDefaultModels.size > 0 }], rowCount: 1 };
    }
    if (text.startsWith("SELECT domain_id, settings->>'defaultModel'")) {
      const rows = [...this.runtimeDefaultModels.entries()].map(([domain_id, default_model]) => ({
        domain_id,
        default_model,
      }));
      return { rows, rowCount: rows.length };
    }
    throw new Error(`Unexpected SQL in ReadOnlyRuntimeModelClient: ${text}`);
  }) as unknown as QueryableClient["query"];
}

function writeFile(filePath: string, content: string | Buffer): void {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, content);
}

function findAgentItem(items: readonly OfflineStorageItem[], predicate: (item: OfflineStorageItem, def: StoredAgentDefinition) => boolean) {
  return items.find((item) => item.kind === "AGENT" && predicate(item, item.definition as unknown as StoredAgentDefinition));
}

describe("runOfflineAgentsAndSkillsUpgrade", () => {
  let tempRoot: string;
  let domainSkillsRoot: string;

  beforeEach(() => {
    tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ontomato-offline-agents-"));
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

  afterEach(() => {
    fs.rmSync(tempRoot, { recursive: true, force: true });
  });

  it("packages valid skills into unified storage items, rejects non-compliant skills, and leaves source disk read-only", async () => {
    const domainDir = path.join(domainSkillsRoot, "d1");

    // 1. Valid 4.1.9 knowledge skill with extra UTF-8 reference file.
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "sales-playbook", "SKILL.md"),
      [
        "---",
        "name: sales-playbook",
        "description: Sales KPI definitions for domain d1",
        "type: knowledge",
        "category: analysis",
        "title: Sales Playbook",
        "version: 1.2.0",
        "defaultEnabled: true",
        "tags:",
        "  - sales",
        "---",
        "# Sales Playbook",
        "Always exclude cancelled orders.",
      ].join("\n"),
    );
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "sales-playbook", "references", "rules.md"),
      "Cancelled orders have status = CANCELLED.\n",
    );

    // 2. 4.1.9 executable skill -> skipped for offline archive.
    writeFile(
      path.join(domainDir, "executable", "analysis", "custom-calc", "SKILL.md"),
      [
        "---",
        "name: custom-calc",
        "description: Legacy in-process calculator",
        "type: executable",
        "category: analysis",
        "entries:",
        "  - scripts/index.mjs",
        "---",
        "Runs execute(input).",
      ].join("\n"),
    );
    writeFile(
      path.join(domainDir, "executable", "analysis", "custom-calc", "scripts", "index.mjs"),
      "export async function execute(input) { return { json: input }; }\n",
    );

    // 3. Knowledge skill with binary asset -> converted with binary bytes preserved as Base64.
    const binaryAsset = Buffer.from([0xff, 0xfe, 0x00, 0x80]);
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "binary-skill", "SKILL.md"),
      "---\nname: binary-skill\ndescription: Has binary\ntype: knowledge\ncategory: analysis\n---\nBody\n",
    );
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "binary-skill", "assets", "bad.bin"),
      binaryAsset,
    );

    // 4. Legacy copy colliding with a 5.0 built-in skill -> superseded.
    writeFile(
      path.join(domainDir, "knowledge", "visualization", "ontoplato-chart", "SKILL.md"),
      "---\nname: ontoplato-chart\ndescription: Old copy\ntype: knowledge\ncategory: visualization\n---\n",
    );

    // 5. Symlink inside domain directory -> reported as skipped.
    fs.symlinkSync(path.join(domainDir, "knowledge"), path.join(domainDir, "bad-link"));

    // 6. Already-flat valid 5.0 skill -> preserved and staged into unified storage.
    writeFile(
      path.join(domainDir, "already-v5", "SKILL.md"),
      "---\nname: already-v5\ndescription: Already standard 5.0 package\n---\n# Existing Skill\nKeep me untouched.\n",
    );

    // 7. Skill declaring forbidden system-only scope -> skipped offline.
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "sys-only-skill", "SKILL.md"),
      "---\nname: sys-only-skill\ndescription: Forbidden scope\ntype: knowledge\ncategory: analysis\n---\nBody\n",
    );
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "sys-only-skill", "ontoplato.json"),
      JSON.stringify({ selectionScope: "system-only" }),
    );

    // 7b. Skill with non-UTF-8 ontoplato.json -> structurally invalid config, skipped offline.
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "bad-config-skill", "SKILL.md"),
      "---\nname: bad-config-skill\ndescription: Broken config\ntype: knowledge\ncategory: analysis\n---\nBody\n",
    );
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "bad-config-skill", "ontoplato.json"),
      Buffer.from([0xff, 0xfe, 0x00]),
    );

    // 8. Oversized skill (>20 MiB raw bytes) -> skipped offline.
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "huge-skill", "SKILL.md"),
      "---\nname: huge-skill\ndescription: Exceeds limit\ntype: knowledge\ncategory: analysis\n---\nBody\n",
    );
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "huge-skill", "big.txt"),
      "a".repeat(DOMAIN_SKILL_MAX_PACKAGE_BYTES + 1),
    );

    // 9. Unknown domain directory -> skipped.
    writeFile(
      path.join(domainSkillsRoot, "ghost-domain", "knowledge", "analysis", "orphan-skill", "SKILL.md"),
      "---\nname: orphan-skill\ndescription: Orphan\ntype: knowledge\ncategory: analysis\n---\nBody\n",
    );

    const db = new ReadOnlyRuntimeModelClient();
    const result = await runOfflineAgentsAndSkillsUpgrade(db, {
      domains: ["d1"],
      domainSkillsRoot,
    });

    const bySkill = new Map(result.skills.map((s) => [`${s.domainId}:${s.skillId}`, s]));
    expect(bySkill.get("d1:sales-playbook")?.status).toBe("converted");
    expect(bySkill.get("d1:already-v5")?.status).toBe("preserved");
    expect(bySkill.get("d1:custom-calc")).toMatchObject({ status: "skipped", reasonCode: "executable-not-auto-migrated" });
    expect(bySkill.get("d1:binary-skill")).toMatchObject({ status: "converted" });
    expect(bySkill.get("d1:ontoplato-chart")).toMatchObject({ status: "superseded", reasonCode: "builtin-skill-superseded" });
    expect(bySkill.get("d1:bad-link")).toMatchObject({ status: "skipped", reasonCode: "symlink-removed" });
    expect(bySkill.get("d1:sys-only-skill")).toMatchObject({ status: "skipped", reasonCode: "system-only-forbidden" });
    expect(bySkill.get("d1:bad-config-skill")).toMatchObject({ status: "skipped", reasonCode: "invalid-skill-config" });
    expect(bySkill.get("d1:huge-skill")).toMatchObject({ status: "skipped", reasonCode: "package-too-large" });
    expect(bySkill.get("ghost-domain:orphan-skill")).toMatchObject({ status: "skipped", reasonCode: "unknown-domain" });

    const skillItems = result.storageItems.filter((item) => item.kind === "SKILL");
    expect(skillItems.map((item) => item.id).sort()).toEqual(["already-v5", "binary-skill", "sales-playbook"]);
    const salesItem = skillItems.find((item) => item.id === "sales-playbook")!;
    expect(salesItem).toMatchObject({
      domainId: "d1",
      kind: "SKILL",
      id: "sales-playbook",
      ownerId: null,
      name: "Sales Playbook",
      status: "ACTIVE",
      references: [],
    });
    const salesFiles = (salesItem.definition as { files: { path: string; content: string }[] }).files;
    expect(salesFiles.map((f) => f.path)).toEqual(["SKILL.md", "references/rules.md"]);
    expect(Buffer.from(salesFiles.find((f) => f.path === "references/rules.md")!.content, "base64").toString("utf8"))
      .toBe("Cancelled orders have status = CANCELLED.\n");

    const binaryItem = skillItems.find((item) => item.id === "binary-skill")!;
    const binaryFiles = (binaryItem.definition as { files: { path: string; content: string }[] }).files;
    expect(binaryFiles.map((f) => f.path)).toEqual(["SKILL.md", "assets/bad.bin"]);
    expect(Buffer.from(binaryFiles.find((f) => f.path === "assets/bad.bin")!.content, "base64")).toEqual(binaryAsset);

    const v5Item = skillItems.find((item) => item.id === "already-v5")!;
    expect(v5Item.name).toBe("Existing Skill");

    // Source directory on disk is untouched (cleanup happens only after Java commit).
    expect(fs.existsSync(path.join(domainDir, "knowledge", "analysis", "sales-playbook", "SKILL.md"))).toBe(true);
    expect(fs.existsSync(path.join(domainDir, "executable", "analysis", "custom-calc", "SKILL.md"))).toBe(true);

    // Verify identity-map records.
    expect(result.identities).toContainEqual({
      source: { kind: "skill", domainId: "d1", id: "sales-playbook" },
      target: { kind: "skill", domainId: "d1", id: "sales-playbook" },
    });
    expect(result.identities).toContainEqual({
      source: { kind: "skill", domainId: "d1", id: "custom-calc" },
      target: null,
    });
  });

  it("matches unmodified default agent to analysis preset preserving UUID, emits storage items with agent.skill references and no modelReferenceMigrated, and enforces strict is_enabled & subgraph security", async () => {
    const domainDir = path.join(domainSkillsRoot, "d1");
    writeFile(
      path.join(domainDir, "skill-states.json"),
      JSON.stringify({
        disabledSkills: ["growth-rate-calc"],
        enabledSkills: ["leaflet", "network-graph"],
      }),
    );
    writeFile(
      path.join(domainDir, "knowledge", "analysis", "biz-glossary", "SKILL.md"),
      "---\nname: biz-glossary\ndescription: Domain glossary\ntype: knowledge\ncategory: analysis\n---\nGlossary body\n",
    );
    writeFile(
      path.join(domainDir, "executable", "analysis", "exec-only", "SKILL.md"),
      "---\nname: exec-only\ndescription: Legacy script\ntype: executable\ncategory: analysis\nentries:\n  - scripts/run.mjs\n---\n",
    );

    const defaultAgentId = "11111111-1111-4111-8111-111111111111";
    const loopAgentId = "22222222-2222-4222-8222-222222222222";
    const dimAgentId = "33333333-3333-4333-8333-333333333333";
    const disabledAgentId = "44444444-4444-4444-8444-444444444444";
    const nullEnabledAgentId = "55555555-5555-4555-8555-555555555555";
    const badSubgraphAgentId = "66666666-6666-4666-8666-666666666666";
    const mcpUuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";

    const db = new ReadOnlyRuntimeModelClient();
    db.runtimeDefaultModels.set("d1", "chat-default");

    const result = await runOfflineAgentsAndSkillsUpgrade(db, {
      domains: ["d1"],
      domainSkillsRoot,
      modelRoles: {
        d1: {
          general: "chat-default",
          diagnosis: "diag-special",
          knowledgeGovernance: "gov-special",
        },
      },
      mcpServices: {
        d1: {
          "erp-mcp": mcpUuid,
          "broken-mcp": null,
        },
      },
      ontologyRules: {
        d1: {
          relationship_rule: {
            r1: { fromclass: "Order", toclass: "Customer" },
            r2: { fromclass: "Customer", toclass: "Region" },
          },
        },
      },
      qaSortOrders: { d1: 2 },
      legacyAgents: [
        {
          id: defaultAgentId,
          domain_id: "d1",
          name: "数据分析智能体",
          description: "专用于业务数据分析的智能体，能够自动拆解问题维度并生成专业分析报告",
          execution_mode: "dimension",
          enabled_skill_ids: [],
          enabled_visualization_skill_ids: ["echarts", "network-graph"],
          enabled_mcp_service_names: [],
          enabled_action_ids: [],
          enabled_metric_view_ids: [],
          class_names: [],
          graph_scope: { mode: "panorama" },
          is_enabled: true,
          sort_order: 0,
          report_deliverable_enabled: true,
          created_at: 1000,
        },
        {
          id: loopAgentId,
          domain_id: "d1",
          name: "销售循环助手",
          description: "销售域自定义",
          execution_mode: "loop",
          loop_prompt: "Focus on Q4 sales.",
          enabled_skill_ids: ["growth-rate-calc", "biz-glossary", "exec-only"],
          enabled_visualization_skill_ids: ["echarts", "leaflet", "admin-choropleth-map"],
          enabled_mcp_service_names: ["erp-mcp", "broken-mcp", "missing-mcp"],
          enabled_action_ids: ["act-1"],
          enabled_metric_view_ids: ["mv-1"],
          class_names: ["Order", "Customer", "Unrelated"],
          graph_scope: { mode: "subgraph", rootClassNames: ["Order"], maxDepth: 1 },
          is_enabled: true,
          sort_order: 1,
          report_deliverable_enabled: false,
          hot_report_enabled: false,
          summary_position: "top",
          created_at: 2000,
        },
        {
          id: dimAgentId,
          domain_id: "d1",
          name: "财务维度分析",
          execution_mode: "dimension",
          analysis_dimension_prompt: "Always split by cost center.",
          summarizer_prompt: "Summarize variance in RMB.",
          conclusion_maker_prompt: "Highlight top 3 budget risks.",
          enabled_skill_ids: ["generate-ppt"],
          enabled_visualization_skill_ids: [],
          is_enabled: true,
          sort_order: 2,
          report_deliverable_enabled: false,
          created_at: 3000,
          dimensions: [
            {
              id: "dim-2",
              agent_id: dimAgentId,
              name: "成本中心",
              dimension_type: "categorical",
              dataset_field: "cost_center",
              sub_question_template: "按{{value}}分析费用",
              order: 2,
              is_enabled: true,
              created_at: 10,
            },
            {
              id: "dim-1",
              agent_id: dimAgentId,
              name: "停用维度",
              order: 1,
              is_enabled: false,
              created_at: 5,
            },
          ],
        },
        {
          id: disabledAgentId,
          domain_id: "d1",
          name: "停用智能体",
          execution_mode: "loop",
          loop_prompt: "Disabled agent",
          is_enabled: false,
          sort_order: 3,
          created_at: 4000,
        },
        {
          id: nullEnabledAgentId,
          domain_id: "d1",
          name: "空启停智能体",
          execution_mode: "loop",
          loop_prompt: "Null enabled agent",
          is_enabled: null,
          sort_order: 4,
          created_at: 5000,
        },
        {
          id: badSubgraphAgentId,
          domain_id: "d1",
          name: "子图空交集智能体",
          execution_mode: "loop",
          loop_prompt: "Strict scope",
          class_names: ["CompletelyOutsideClass"],
          graph_scope: { mode: "subgraph", rootClassNames: ["Order"], maxDepth: 1 },
          is_enabled: true,
          sort_order: 5,
          created_at: 6000,
        },
        {
          id: "legacy-non-uuid-agent",
          domain_id: "d1",
          name: "老编号智能体",
          execution_mode: "loop",
          loop_prompt: "Legacy ID",
          is_enabled: true,
          sort_order: 6,
          created_at: 7000,
        },
      ],
    });

    const analysisItem = findAgentItem(result.storageItems, (item, def) => item.domainId === "d1" && def.kind === "analysis")!;
    const analysisDef = analysisItem.definition as unknown as StoredAgentDefinition;
    expect(analysisItem.id).toBe(defaultAgentId);
    expect(analysisItem.status).toBe("ACTIVE");
    expect(analysisDef.modelSelection).toEqual({ modelId: null });
    expect(analysisDef.systemPrompt).toBeNull();
    expect("modelReferenceMigrated" in analysisItem.definition).toBe(false);
    expect(analysisDef.skills.some((s) => s.name === "ontoplato-chart" && s.namespace.kind === "provider" && s.namespace.provider === "platform")).toBe(true);
    expect(analysisDef.skills.some((s) => s.name === "network-graph")).toBe(false);
    const analysisPresetReport = result.agents.find((a) => a.sourceId === defaultAgentId)!;
    expect(analysisPresetReport.notices.some((n) => n.includes("network-graph") && n.includes("ontoplato-chart"))).toBe(true);

    const diagItem = findAgentItem(result.storageItems, (item, def) => item.domainId === "d1" && def.kind === "ops-diagnosis")!;
    expect((diagItem.definition as unknown as StoredAgentDefinition).modelSelection).toEqual({ modelId: "diag-special" });
    expect((diagItem.definition as unknown as StoredAgentDefinition).applicationId).toBe("operations");

    const govItem = findAgentItem(result.storageItems, (item, def) => item.domainId === "d1" && def.kind === "knowledge-governance")!;
    expect((govItem.definition as unknown as StoredAgentDefinition).modelSelection).toEqual({ modelId: "gov-special" });

    // Custom loop agent checks + agent.skill reference edge extraction.
    const loopItem = findAgentItem(result.storageItems, (item) => item.id === loopAgentId)!;
    const loopDef = loopItem.definition as unknown as StoredAgentDefinition;
    expect(loopItem.ownerId).toBeNull();
    expect(loopItem.status).toBe("ACTIVE");
    expect("modelReferenceMigrated" in loopItem.definition).toBe(false);
    expect(loopDef.kind).toBe(loopAgentId);
    expect(loopDef.applicationId).toBe("agents");
    expect(loopDef.engine).toBeNull();
    expect(loopDef.executionUserId).toBeNull();
    expect(loopDef.delegationTargets).toBeNull();
    expect(loopDef.enabled).toBe(true);
    expect(loopDef.sortOrder).toBe(presetAgents.length);
    expect(loopDef.classNames).toEqual(["Order", "Customer"]);
    expect(loopDef.enabledMcpServiceIds).toEqual([mcpUuid]);
    expect(loopDef.systemPrompt).toBe("Focus on Q4 sales.");
    expect(loopDef.skills as RuntimeSkillSelection[]).toEqual([
      { namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-analyst", preload: true },
      { namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-query" },
      { namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-knowledge-submit" },
      { namespace: { kind: "domain", domainId: "d1" }, name: "biz-glossary" },
      { namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-chart" },
    ]);
    expect(loopItem.references).toEqual([
      { targetKind: "SKILL", targetId: "biz-glossary", usage: "agent.skill" },
    ]);

    const loopReport = result.agents.find((a) => a.sourceId === loopAgentId)!;
    expect(loopReport.missingMcpNames).toEqual(["broken-mcp", "missing-mcp"]);
    expect(loopReport.missingSkillIds).toEqual(["exec-only"]);
    expect(loopReport.legacyActionIds).toEqual(["act-1"]);
    expect(loopReport.legacyMetricViewIds).toEqual(["mv-1"]);
    expect(loopReport.materializedSubgraphCount).toBe(2);
    expect(loopReport.hotReportDisabled).toBe(true);
    expect(loopReport.summaryPositionTop).toBe(true);

    // Custom dimension agent checks.
    const dimItem = findAgentItem(result.storageItems, (item) => item.id === dimAgentId)!;
    const dimDef = dimItem.definition as unknown as StoredAgentDefinition;
    expect(dimDef.systemPrompt).toContain("## 5.0 Base Guidance");
    expect(dimDef.systemPrompt).toContain("## Analysis Dimension Planning (migrated from 4.1.9)\n\nAlways split by cost center.");
    expect(dimDef.systemPrompt).toContain("## Dimension Report Summary (migrated from 4.1.9)\n\nSummarize variance in RMB.");
    expect(dimDef.systemPrompt).toContain("## Cross-Dimension Conclusion (migrated from 4.1.9)\n\nHighlight top 3 budget risks.");
    expect(dimDef.systemPrompt).toContain("## Custom Analysis Dimensions (migrated from 4.1.9)");
    expect(dimDef.systemPrompt).toContain("成本中心");
    expect(dimDef.systemPrompt).not.toContain("停用维度");
    expect(dimDef.skills.some((s) => s.name === "ontoplato-report")).toBe(false);
    expect(result.agents.find((a) => a.sourceId === dimAgentId)?.mergedDimensionSections).toBe(true);

    // Strict enabled fidelity: false and NULL both become DISABLED / enabled=false.
    const disabledItem = findAgentItem(result.storageItems, (item) => item.id === disabledAgentId)!;
    const nullEnabledItem = findAgentItem(result.storageItems, (item) => item.id === nullEnabledAgentId)!;
    expect(disabledItem.status).toBe("DISABLED");
    expect((disabledItem.definition as unknown as StoredAgentDefinition).enabled).toBe(false);
    expect(nullEnabledItem.status).toBe("DISABLED");
    expect((nullEnabledItem.definition as unknown as StoredAgentDefinition).enabled).toBe(false);

    // Subgraph security hard gate: refused conversion & identity target: null.
    expect(findAgentItem(result.storageItems, (item) => item.id === badSubgraphAgentId)).toBeUndefined();
    expect(result.agents.find((a) => a.sourceId === badSubgraphAgentId)).toMatchObject({
      status: "skipped",
      reasonCode: "subgraph-empty-intersection",
      targetId: null,
    });
    expect(result.identities).toContainEqual({
      source: { kind: "agent", domainId: "d1", id: badSubgraphAgentId },
      target: null,
    });

    // Non-UUID deterministic UUIDv5 mapping.
    const nonUuidResult = result.agents.find((a) => a.sourceId === "legacy-non-uuid-agent")!;
    expect(nonUuidResult.status).toBe("converted");
    expect(nonUuidResult.targetId).toMatch(/^[0-9a-f-]{36}$/);
    expect(result.qaSortOrderNotices).toEqual([{ domainId: "d1", sortOrder: 2 }]);

    // skill-states.json left untouched on disk (deploy orchestrator removes domain-skills/ after Java commit).
    expect(fs.existsSync(path.join(domainDir, "skill-states.json"))).toBe(true);
  });

  it("applies skill-states.json enablement rules for legacy chart/PPT skills during offline conversion", async () => {
    const domainDir = path.join(domainSkillsRoot, "d1");
    writeFile(
      path.join(domainDir, "skill-states.json"),
      JSON.stringify({ disabledSkills: [], enabledSkills: ["leaflet", "admin-choropleth-map", "generate-ppt"] }),
    );
    const agentId = "77777777-7777-4777-8777-777777777777";

    const result = await runOfflineAgentsAndSkillsUpgrade(undefined, {
      domains: ["d1"],
      domainSkillsRoot,
      domainDefaultModels: {},
      legacyAgents: [
        {
          id: agentId,
          domain_id: "d1",
          name: "地图分析助手",
          execution_mode: "loop",
          loop_prompt: "Draw maps",
          enabled_skill_ids: ["generate-ppt"],
          enabled_visualization_skill_ids: ["leaflet", "admin-choropleth-map"],
          is_enabled: true,
          report_deliverable_enabled: false,
          created_at: 1000,
        },
      ],
    });

    const migrated = findAgentItem(result.storageItems, (item) => item.id === agentId)!;
    const def = migrated.definition as unknown as StoredAgentDefinition;
    expect(def.skills).toContainEqual({ namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-chart" });
    expect(def.skills).toContainEqual({ namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-report" });
    expect(def.skills.filter((s) => s.name === "ontoplato-chart")).toHaveLength(1);
  });

  it("is idempotent and preserves existing unified storage records without emitting duplicates on rerun", async () => {
    const existingCustomId = "88888888-8888-4888-8888-888888888888";
    const baseInput = {
      domains: ["d1"],
      domainSkillsRoot,
      domainDefaultModels: {},
      legacyAgents: [
        {
          id: existingCustomId,
          domain_id: "d1",
          name: "原有智能体",
          execution_mode: "loop",
          loop_prompt: "Original prompt",
          is_enabled: true,
          created_at: 1000,
        },
      ],
    };

    const first = await runOfflineAgentsAndSkillsUpgrade(undefined, baseInput);
    expect(first.agents.find((a) => a.sourceId === existingCustomId)?.status).toBe("converted");
    const existingAgents = {
      d1: first.storageItems
        .filter((item) => item.kind === "AGENT")
        .map((item) => ({ id: item.id, kind: String(item.definition.kind) })),
    };

    const second = await runOfflineAgentsAndSkillsUpgrade(undefined, {
      ...baseInput,
      existingAgents,
    });
    expect(second.agents.find((a) => a.sourceId === existingCustomId)?.status).toBe("preserved");
    expect(second.presetAgents.every((p) => p.status === "preserved")).toBe(true);
    expect(second.storageItems).toEqual([]);
  });

  it("matches v4.1.9 default agent seeded via renderPrompt with dynamic server-time trailer and strips stale trailer from custom prompts", async () => {
    const seededDefaultId = "99999999-9999-4999-8999-999999999991";
    const customWithTrailerId = "99999999-9999-4999-8999-999999999992";
    const serverTimeTrailer = [
      "## Current server time",
      "- Current server time: 2026/10/23 10:47:43",
      "- Current date: 2026-10-23",
      "- Time zone: Asia/Shanghai",
      "- ISO time: 2026-10-23T02:47:43.859Z",
      "",
      "IMPORTANT: Write the entire report in English.",
    ].join("\n");

    const renderedEnDim = [
      "# Analysis Expert Guidance",
      "",
      "You are a **senior data analysis expert**, skilled at breaking down complex business questions into concrete, executable data query requirements.",
      "",
      "## Core Principles",
      "",
      "1. **Data boundary principle**: all entities, attributes, and associations involved in the questions must genuinely exist in the dataset definition; fabricating any data field is strictly forbidden.",
      "2. **Executability principle**: each query question must be concrete, queryable, and de-duplicated, and can be directly handed to the query system for execution.",
      "3. **Coverage principle**: analysis dimensions should comprehensively cover the core concerns of the user's question, without omitting important perspectives.",
      "",
      "## Breakdown Approach",
      "",
      "- Prefer classic analysis perspectives such as **time trend**, **structural proportion**, **ranking comparison**, **anomalous fluctuation**",
      "- If the user's question explicitly specifies an analysis angle (e.g. \"by region\", \"by product line\"), follow it first",
      "- If the user's question does not explicitly specify an angle, expand from **4 analysis aspects** by default",
      "- Generate **4 to 6** query questions under each aspect",
      "- Query questions should be expressed as professional technical requirements, clearly conveying what to query and which metrics to focus on",
      "- Query questions use English",
      "",
      serverTimeTrailer,
    ].join("\n");

    const renderedEnSum = [
      "1) Structure requirements (not rigid, but must cover the major chapters):",
      "   - The report must include the following 6 level-1 chapter headings (any order allowed; each chapter may add arbitrary level-2/level-3 headings):",
      "     A) Scope and boundaries",
      "     B) Key findings",
      "     C) Structural differences and concentration points",
      "     D) Anomalies and risks",
      "     E) Management implications and recommendations",
      "     F) Data to supplement later",
      "   - You may freely organize section headings and expression within each chapter; headings may state the object/time/region/metric clearly, but quota wording such as \"at least / no fewer than / N items\" is forbidden.",
      "",
      "2) Minimum content requirements within chapters (keep delivery strength, avoid padding with empty talk):",
      "   - Key findings: recommend 3~7 items, each must be \"supported by a number excerpt\"",
      "   - Anomalies and risks: at least 2 types; if it cannot be judged, the reason and risk must be stated",
      "   - Management implications and recommendations: no fewer than 3 items, each clearly specifying \"action + target object + expected impact / verification method\"",
      "   - Data to supplement later: no fewer than 3 items (state clearly \"what to supplement, why, and which judgment it verifies\")",
      "",
      "3) A single data-source comparison table must be provided at the end of the report (mandatory):",
      "   | Analysis point | Corresponding analysis content | Data and key number excerpt | Chart location |",
      "   - \"Data and key number excerpt\" must come directly from the material, or write an auditable calculation formula (e.g.: A-B, A/B)",
      "   - \"Chart location\" writes \"see the chart immediately after this section's paragraph\" or \"no chart\"",
      "",
      "4) Output language: write the report using English.",
      "",
      serverTimeTrailer,
    ].join("\n");

    const renderedEnCon = [
      "1) Structure requirements (not rigid, but must cover the major chapters):",
      "   - The summary must include the following 5 level-1 chapter headings (any order allowed; each chapter may add arbitrary level-2/level-3 headings):",
      "     A) Cross-dimension core judgments",
      "     B) Commonalities and differences",
      "     C) Risks and uncertainties",
      "     D) Action recommendations",
      "     E) Data to supplement or verify next",
      "   - Headings may state the object/time/dimension clearly, but quota wording such as \"at least / no fewer than / N items\" is forbidden.",
      "",
      "2) Content strength (avoid empty talk):",
      "   - Cross-dimension core judgments: recommend 3~5 items (no more than 5), each supported by a number excerpt",
      "   - Risks and uncertainties: at least 3 items",
      "   - Action recommendations: no fewer than 5 items (action executable, object clear, verifiable)",
      "   - Data to supplement or verify next: at least 3 items",
      "",
      "3) A single unified data-source comparison table must be provided at the end (mandatory):",
      "   | Analysis point | Summary content covered | Data and key number excerpt | Chart location |",
      "   - Numbers and facts must come from the original text of each dimension report or a writable auditable calculation formula",
      "   - Chart location writes \"see the chart immediately after this section's paragraph\" or \"no chart\"",
      "",
      "4) Output language: write the report using English.",
      "",
      serverTimeTrailer,
    ].join("\n");

    const result = await runOfflineAgentsAndSkillsUpgrade(undefined, {
      domains: ["d1"],
      domainSkillsRoot,
      domainDefaultModels: {},
      legacyAgents: [
        {
          id: seededDefaultId,
          domain_id: "d1",
          name: "Data Analysis Agent",
          description: "An agent for business data analysis that automatically decomposes questions into analysis dimensions and generates professional reports",
          execution_mode: "dimension",
          analysis_dimension_prompt: renderedEnDim,
          summarizer_prompt: renderedEnSum,
          conclusion_maker_prompt: renderedEnCon,
          enabled_visualization_skill_ids: ["echarts"],
          is_enabled: true,
          report_deliverable_enabled: true,
          created_at: 1000,
        },
        {
          id: customWithTrailerId,
          domain_id: "d1",
          name: "Custom Dimension Agent",
          execution_mode: "dimension",
          analysis_dimension_prompt: "Focus strictly on quarterly margin variance.\n\n## 当前服务器时间\n- 当前服务器时间：2026/10/23 10:47:43\n- 当前日期：2026-10-23",
          is_enabled: true,
          created_at: 2000,
        },
      ],
    });

    expect(result.agents.find((a) => a.sourceId === seededDefaultId)).toMatchObject({
      status: "matched-preset",
      targetId: seededDefaultId,
      targetKind: "analysis",
    });
    const analysisPreset = findAgentItem(result.storageItems, (item, def) => item.domainId === "d1" && def.kind === "analysis")!;
    expect(analysisPreset.id).toBe(seededDefaultId);
    expect(result.storageItems.filter((item) => item.kind === "AGENT" && item.domainId === "d1")).toHaveLength(presetAgents.length + 1);

    const customItem = findAgentItem(result.storageItems, (item) => item.id === customWithTrailerId)!;
    const customDef = customItem.definition as unknown as StoredAgentDefinition;
    expect(customDef.systemPrompt).toContain("Focus strictly on quarterly margin variance.");
    expect(customDef.systemPrompt).not.toContain("2026/10/23");
  });
});

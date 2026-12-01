import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { installContentLayout, installWorkbenchProduct } from "@ontomato/workbench-server";
import { workbenchServerResourceRoot } from "@ontomato/workbench-server/content/resources";
import { syncRuntimeDefaultResources } from "@ontomato/workbench-server/platform/runtime-defaults";
import { syncDefaultPrompts } from "@ontomato/workbench-server/core/prompts/loader";
import { KnowledgeNotFoundError, readKnowledgeMarkdown } from "@ontomato/workbench-server/platform/diagnosis/observe/agent/knowledge-store";
import { enterpriseResourceRoot } from "@enterprise/workbench-server/resources";
import { enterpriseContentLayout } from "../content";
import { enterpriseProduct } from "../product";

let runtimeRoot: string;
const data = (...segments: string[]) => path.join(runtimeRoot, "data", ...segments);
const shared = (...segments: string[]) => fs.readFileSync(path.join(workbenchServerResourceRoot, ...segments));
const own = (...segments: string[]) => fs.readFileSync(path.join(enterpriseResourceRoot, ...segments));

function mockSkillLibraryRead() {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "runtime-content-service");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
    if (String(url).endsWith("/internal/workbench-management/require")) {
      const headers = new Headers(init?.headers);
      expect(headers.get("X-Ontomato-Query-Service-Token")).toBe("runtime-content-service");
      expect(headers.get("tk")).toBe("runtime-content-caller");
      expect(JSON.parse(String(init?.body))).toEqual({
        domainId: "unicode-data",
        operationId: workbenchManagement.skillLibraryRead.id,
      });
      return new Response(null, { status: 204 });
    }
    throw new Error(`Unexpected backend read: ${String(url)}`);
  });
}

beforeAll(() => {
  runtimeRoot = fs.mkdtempSync(path.join(os.tmpdir(), "enterprise-runtime-"));
  vi.stubEnv("DATA_AGENT_LOG_DIR", path.join(runtimeRoot, "logs"));
  installWorkbenchProduct(enterpriseProduct);
  installContentLayout(enterpriseContentLayout(runtimeRoot));
});

afterEach(() => {
  vi.restoreAllMocks();
});

afterAll(() => {
  vi.unstubAllEnvs();
  fs.rmSync(runtimeRoot, { recursive: true, force: true });
});

describe("enterprise runtime default resources", () => {
  it("reads bundled enterprise knowledge and syncs shared runtime defaults", async () => {
    fs.mkdirSync(data("knowledge"), { recursive: true });
    fs.writeFileSync(data("knowledge", "现场补充.md"), "# 现场补充\n");

    await syncRuntimeDefaultResources();

    expect(fs.readFileSync(data("echart", "echarts.min.js"))).toEqual(shared("data", "echart", "echarts.min.js"));
    expect(readKnowledgeMarkdown("index.md").content).toBe(own("data", "knowledge", "index.md").toString());
    expect(() => readKnowledgeMarkdown("现场补充.md")).toThrow(KnowledgeNotFoundError);
    expect(fs.existsSync(data("knowledge", "index.md"))).toBe(false);
  });

  it("assembles runtime prompts from every declared source", () => {
    const layout = enterpriseContentLayout(runtimeRoot);
    for (const { from, to } of layout.prompts) {
      expect(fs.existsSync(from), `prompt source missing: ${from}`).toBe(true);
      expect(path.isAbsolute(to), `prompt target must stay under data/prompts: ${to}`).toBe(false);
      expect(to.split(path.sep)).not.toContain("..");
    }
    syncDefaultPrompts();
    const rendered = (...key: string[]) => fs.readFileSync(data("prompts", ...key));
    // The shared sources stay byte-identical to the public package, private ones to the enterprise package.
    expect(rendered("assistant", "regular", "system.md")).toEqual(shared("prompts", "assistant", "regular", "system.md"));
    expect(rendered("diagnosis-agent", "main", "system.md")).toEqual(own("prompts", "diagnosis-agent", "main", "system.md"));
  });

  // The loader reads keys, not files: a public prompt key added without a shared entry fails only
  // at the first render (or at startup), so every key the public package owns must resolve here.
  it("resolves every prompt key of the public package after assembly", async () => {
    const { renderPrompt } = await import("@ontomato/workbench-server/core/prompts/loader");
    const keys: string[] = [];
    const walk = (directory: string, prefix: string[]) => {
      for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
        const segments = [...prefix, entry.name];
        if (entry.isDirectory()) walk(path.join(directory, entry.name), segments);
        else if (entry.name.endsWith(".md"))
          keys.push([...segments.slice(0, -1), entry.name.slice(0, -3)].join("."));
      }
    };
    walk(path.join(workbenchServerResourceRoot, "prompts"), []);
    expect(keys.length).toBeGreaterThan(0);
    for (const key of keys)
      expect(() => renderPrompt(key), `prompt key not assembled: ${key}`).not.toThrow();
  });

  it("attaches private labels to the shared skill catalog", async () => {
    mockSkillLibraryRead();
    const layout = enterpriseContentLayout(runtimeRoot);
    const { readSkillLabels } = await import("@ontomato/workbench-server/core/skills/manifest");
    const labels = readSkillLabels(layout.publicSkillLabelsPath!);
    const { skillManager } = await import("@ontomato/workbench-server/services/skills/skill-manager");
    const { skills: localized } = await skillManager.getAllSkills("unicode-data", { token: "runtime-content-caller", locale: "zh-CN" });
    const { skills: canonical } = await skillManager.getAllSkills("unicode-data", { token: "runtime-content-caller", locale: "en" });
    for (const [id, label] of Object.entries(labels)) {
      expect(localized.find((skill) => skill.id === id)).toMatchObject(label);
      expect(canonical.find((skill) => skill.id === id)?.skill).toEqual({
        namespace: { kind: "provider", provider: "workbench" }, name: id,
      });
    }
  });

  it("serves Chinese skill instructions while preserving the English source and portable commands", async () => {
    mockSkillLibraryRead();
    const { skillManager } = await import("@ontomato/workbench-server/services/skills/skill-manager");
    for (const id of ["growth-rate-calc", "echarts"]) {
      const chinese = await skillManager.readSkillFile("unicode-data", id, "SKILL.md", { token: "runtime-content-caller", locale: "zh-CN" });
      const english = await skillManager.readSkillFile("unicode-data", id, "SKILL.md", { token: "runtime-content-caller", locale: "en" });
      expect(chinese).toMatch(/[\u4e00-\u9fff]/);
      expect(chinese).not.toEqual(english);
      // The translated instructions sit under the package's own frontmatter, not the translation's.
      expect(chinese.split("---")[1]).toBe(english.split("---")[1]);
    }
  });

  it("switches default agent prompts and labels without converting defaults into custom content", async () => {
    const { effectiveSystemPrompt, storedSystemPrompt } = await import("@ontomato/workbench-server/services/assistant/prompts");
    const { assistantName } = await import("@ontomato/workbench-server/services/assistant/labels");
    for (const kind of ["regular", "analysis"]) {
      const agent = { kind, system_prompt: null };
      const chinese = effectiveSystemPrompt(agent, "zh-CN");
      expect(chinese).toMatch(/[\u4e00-\u9fff]/);
      expect(storedSystemPrompt(kind, chinese, "zh-CN")).toBeNull();
      expect(effectiveSystemPrompt({ ...agent, system_prompt: "My own instructions" }, "zh-CN")).toBe("My own instructions");
    }
    expect(assistantName({ kind: "regular", name: "Custom" }, "zh-CN")).toBe("Custom");
  });

  it("publishes Chinese references with enterprise skills without replacing the English package", async () => {
    const { publishSkill } = await import("@ontomato/workbench-server/services/agent-runtime/skills");
    const skill = { namespace: { kind: "provider" as const, provider: "workbench" }, name: "echarts" };
    let published: { files: { path: string; content: string }[] } | undefined;
    vi.stubEnv("AGENT_RUNTIME_SERVICE_TOKEN", "synthetic-host");
    vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
      published = JSON.parse(init.body);
      return Response.json({ skill, digest: "a".repeat(64), description: "Chart rendering" }, { status: 201 });
    }));
    try {
      await publishSkill(path.join(workbenchServerResourceRoot, "skills/executable/visualization/echarts"), skill);
      // 中文参考随企业技能发布，英文包本身不被替换。
      expect(published?.files.map((file) => file.path)).toEqual(
        expect.arrayContaining(["references/zh-CN.md", "SKILL.md"])
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

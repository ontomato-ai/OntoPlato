import path from "node:path";
import { resolveDefaultSkillsRoot, type ContentLayout } from "@ontomato/workbench-server";
import { workbenchServerResourceRoot } from "@ontomato/workbench-server/content/resources";
import { enterpriseResourceRoot } from "@enterprise/workbench-server/resources";

const shared = (...segments: string[]) => path.join(workbenchServerResourceRoot, ...segments);
const own = (...segments: string[]) => path.join(enterpriseResourceRoot, ...segments);

/** Prompts that stay byte-identical to the core package are sourced directly from it. */
const SHARED_PROMPTS = [
  "assistant/regular/system.md",
  "assistant/analysis/system.md",
  "assistant/app-builder/system.md",
  "assistant/knowledge-governance/system.md",
];

/**
 * Platform default resources = platform-specific files + shared core files (non-overlapping targets).
 */
export function enterpriseContentLayout(runtimeRoot: string): ContentLayout {
  return {
    runtimeRoot,
    prompts: [
      { from: own("prompts"), to: "." },
      ...SHARED_PROMPTS.map((file) => ({ from: shared("prompts", file), to: file })),
    ],
    skillsRoot: resolveDefaultSkillsRoot(runtimeRoot),
    knowledgeRoot: own("data", "knowledge"),
    runtimeResources: [
      { from: shared("data", "echart", "echarts.min.js"), to: "echart/echarts.min.js" },
    ],
  };
}

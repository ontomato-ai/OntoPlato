import path from "node:path";
import type { ContentLayout } from "@ontomato/workbench-server";
import { workbenchServerResourceRoot } from "@ontomato/workbench-server/content/resources";
import { enterpriseResourceRoot } from "@enterprise/workbench-server/resources";

const shared = (...segments: string[]) => path.join(workbenchServerResourceRoot, ...segments);
const own = (...segments: string[]) => path.join(enterpriseResourceRoot, ...segments);

/** 与公共包逐字节相同的提示词，企业直接使用公共来源。 */
const SHARED_PROMPTS = [
  "assistant/regular/system.md",
  "assistant/analysis/system.md",
  "assistant/app-builder/system.md",
  "assistant/knowledge-governance/system.md",
];

/**
 * 企业默认资源 = 企业包里与公共不同或私有的文件 + 与公共相同的文件（取公共来源）。
 * 两组目标路径不重叠。
 */
export function enterpriseContentLayout(runtimeRoot: string): ContentLayout {
  return {
    runtimeRoot,
    prompts: [
      { from: own("prompts"), to: "." },
      ...SHARED_PROMPTS.map((file) => ({ from: shared("prompts", file), to: file })),
    ],
    publicSkillsRoot: shared("skills"),
    publicSkillLabelsPath: own("skill-labels.zh-CN.json"),
    publicSkillTranslationsRoot: own("skill-translations"),
    knowledgeRoot: own("data", "knowledge"),
    runtimeResources: [
      { from: shared("data", "echart", "echarts.min.js"), to: "echart/echarts.min.js" },
    ],
  };
}

import path from "node:path";
import { resolveDefaultSkillsRoot, type ContentLayout } from "@ontomato/workbench-server";
import { workbenchServerResourceRoot } from "@ontomato/workbench-server/content/resources";

const shared = (...segments: string[]) => path.join(workbenchServerResourceRoot, ...segments);

/** The OSS edition uses only the shared package's built-in English default resources. */
export function ossContentLayout(runtimeRoot: string): ContentLayout {
  return {
    runtimeRoot,
    prompts: [{ from: shared("prompts"), to: "." }],
    skillsRoot: resolveDefaultSkillsRoot(runtimeRoot),
    knowledgeRoot: shared("data", "knowledge"),
    runtimeResources: [
      { from: shared("data", "echart"), to: "echart" },
    ],
  };
}

/** Shared artifact presentation rule; shell implementations consume the same contract. */
import prompt from "./agent-artifact-markdown-prompt.json" with { type: "json" };
import { platformSkillRef, type RuntimeSkillRef } from "./agent-runtime-skills";
export const ARTIFACT_MARKDOWN_PROMPT = prompt;

/** Platform agents using the shared chart instruction need the corresponding producers. */
export const ARTIFACT_CHART_SKILLS: RuntimeSkillRef[] = [platformSkillRef("ontoplato-chart")];

/**
 * Normalizes a Markdown destination to an artifact path, or null for ordinary links.
 * Accepts `outputs/...` and `./outputs/...`; rejects traversal, absolute paths and URLs.
 */
export function artifactPath(destination: string): string | null {
  let path = destination.trim();
  try {
    path = decodeURI(path);
  } catch {
    return null;
  }
  if (path.startsWith("./")) path = path.slice(2);
  if (!path.startsWith("outputs/") || path.length === "outputs/".length) return null;
  const segments = path.split("/");
  if (segments.some((segment) => segment === "" || segment === "." || segment === ".."))
    return null;
  return path;
}

/** Whether a normalized artifact path is a report document (`outputs/reports/<name>/report.md`). */
export function isReportArtifactPath(path: string): boolean {
  return /^outputs\/reports\/.+\/report\.md$/i.test(path);
}

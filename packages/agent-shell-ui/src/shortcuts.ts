import { artifactPath, isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { AgentSkillShortcut } from "@ontomato/contracts/agent-host";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import type { AgentSessionMessageRecord } from "@ontomato/contracts/agent-session-read-values";
import { markdownLinks } from "@ontomato/foundation-ui/markdown";

function assistantMessageText(record: AgentSessionMessageRecord): string {
  const { content } = record.message;
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .flatMap((part) => (part && typeof part === "object" && "type" in part && part.type === "text" && "text" in part && typeof part.text === "string"
      ? [part.text]
      : []))
    .join("\n");
}

function reportPathsInMarkdown(text: string): string[] {
  return markdownLinks(text, { includeImages: true })
    .map((link) => artifactPath(link.href))
    .filter((path): path is string => Boolean(path && isReportArtifactPath(path)));
}

/** Find the most recent report path (`outputs/reports/.../report.md`) in the conversation's messages and artifacts. */
export function latestReportPathInConversation(
  messages: readonly AgentSessionMessageRecord[],
  artifacts: readonly RuntimeArtifact[],
): string | null {
  let latestArtifact: RuntimeArtifact | null = null;
  for (const artifact of artifacts) {
    if (!isReportArtifactPath(artifact.path)) continue;
    if (
      !latestArtifact
      || artifact.createdAt > latestArtifact.createdAt
      || (artifact.createdAt === latestArtifact.createdAt && artifact.seq >= latestArtifact.seq)
    ) {
      latestArtifact = artifact;
    }
  }

  for (let index = messages.length - 1; index >= 0; index--) {
    const record = messages[index]!;
    if (record.message.role !== "assistant") continue;
    const paths = reportPathsInMarkdown(assistantMessageText(record));
    if (paths.length) return paths.at(-1)!;
    if (latestArtifact && record.runId === latestArtifact.runId) {
      return latestArtifact.path;
    }
  }

  return latestArtifact?.path ?? null;
}

/** Resolve a skill shortcut's prompt text for prefilling the composer. */
export function resolveShortcutPrompt(
  shortcut: Pick<AgentSkillShortcut, "prompt" | "promptWithLatestReport">,
  latestReportPath?: string | null,
): string {
  const report = latestReportPath?.trim() || null;
  const template = report && shortcut.promptWithLatestReport ? shortcut.promptWithLatestReport : shortcut.prompt;
  return report ? template.replaceAll("{{latestReportPath}}", report) : template;
}

import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { listBuiltinPanels } from "@ontomato/builtin-panels";
import { describe, expect, it } from "vitest";
import { presetAgents } from "../../assistant/preset-definitions";
import { workbenchApplications } from "../builtins";

interface BuiltinEntryDecl {
  id: string;
  pageKey: string;
  kind?: string;
  panelId?: string;
  pageComposer?: string;
  defaultAgent?: { kind: string; agentKind?: string; id?: string };
}

interface BuiltinApplicationDecl {
  id: string;
  declaration: {
    includePlatformAgentsInChat?: boolean;
    panelUses?: readonly BuiltinEntryDecl[];
  };
}

interface BuiltinPanelInspection {
  readonly hasEmbeddedAgentChat: boolean;
  readonly usesPageDefaultConversationEntry: boolean;
}

const javaApplicationsDir = path.resolve("../data-engine-core/src/main/resources/applications");

function allBuiltinApplications(): BuiltinApplicationDecl[] {
  const javaApps = readdirSync(javaApplicationsDir)
    .filter(name => name.endsWith(".json"))
    .map(name => JSON.parse(readFileSync(path.join(javaApplicationsDir, name), "utf8")) as BuiltinApplicationDecl);
  return [...javaApps, ...(workbenchApplications as unknown as BuiltinApplicationDecl[])];
}

function inspectBuiltinPanelsById(): Map<string, BuiltinPanelInspection> {
  const result = new Map<string, BuiltinPanelInspection>();
  for (const { dir } of listBuiltinPanels()) {
    const regPath = path.join(dir, "registration.json");
    const panelPath = path.join(dir, "panel.json");
    if (!existsSync(regPath) || !existsSync(panelPath)) continue;
    const reg = JSON.parse(readFileSync(regPath, "utf8")) as { panel?: { id?: string } };
    const panelId = reg.panel?.id;
    if (!panelId) continue;
    const panel = JSON.parse(readFileSync(panelPath, "utf8")) as {
      manifest?: {
        members?: Record<string, {
          component?: string;
          agent?: unknown;
          config?: { rowActions?: { items?: Array<{ kind?: string; target?: { kind?: string } }> } };
        }>;
      };
    };
    const members = Object.values(panel.manifest?.members ?? {});
    const projectionsPath = path.join(dir, "projections.json");
    const projections = existsSync(projectionsPath)
      ? Object.values(JSON.parse(readFileSync(projectionsPath, "utf8")) as Record<string, {
          componentId?: string;
          conversationEntry?: { target?: { kind?: string } };
          config?: { rowActions?: { items?: Array<{ kind?: string; target?: { kind?: string } }> } };
        }>)
      : [];

    const hasEmbeddedAgentChat =
      members.some(member => member.component === "AgentChat" || member.component === "@ontomato/sdk:AgentChat")
      || projections.some(proj => proj.componentId === "@ontomato/sdk:AgentChat");
    const usesPageDefaultConversationEntry =
      members.some(member =>
        (member.component === "ConversationEntry" && member.agent === "page-default")
        || member.config?.rowActions?.items?.some(item => item.kind === "conversation" && (!item.target || item.target.kind === "page-default")),
      )
      || projections.some(proj =>
        proj.conversationEntry?.target?.kind === "page-default"
        || proj.config?.rowActions?.items?.some(item => item.kind === "conversation" && (!item.target || item.target.kind === "page-default")),
      );

    result.set(panelId, { hasEmbeddedAgentChat, usesPageDefaultConversationEntry });
  }
  return result;
}

/*
 * Built-in registration self-consistency (overall design's ruling in #671 & #1225 R8):
 * 1. An entry's explicitly registered preset default agent must be admissible in the entry's own application.
 * 2. Every built-in entry that renders a footer composer or uses ConversationEntry("page-default") must resolve
 *    a non-empty default agent without relying on cross-entry implicit inheritance.
 */
describe("built-in applications register admissible preset default agents", () => {
  const allApps = allBuiltinApplications();
  const cases = allApps.flatMap(application =>
    (application.declaration.panelUses ?? [])
      .filter(entry => entry.defaultAgent?.kind === "preset")
      .map(entry => ({ application, entry })),
  );

  it("every registered preset kind is a preset the platform installs", () => {
    for (const { application, entry } of cases) {
      const agentKind = entry.defaultAgent!.agentKind!;
      expect(
        presetAgents.some(preset => preset.kind === agentKind),
        `${application.id}/${entry.id} registers unknown preset ${agentKind}`,
      ).toBe(true);
    }
  });

  it("every registered preset default is admissible in its entry's application", () => {
    for (const { application, entry } of cases) {
      const agentKind = entry.defaultAgent!.agentKind!;
      const preset = presetAgents.find(candidate => candidate.kind === agentKind)!;
      const includesPlatform = application.declaration.includePlatformAgentsInChat !== false;
      const admissible = preset.applicationId === application.id
        || (includesPlatform && preset.applicationId === "agents");
      expect(
        admissible,
        `${application.id}/${entry.id} registers ${agentKind} of application ${preset.applicationId}`
          + (includesPlatform ? "" : `, but ${application.id} excludes platform agents`),
      ).toBe(true);
    }
  });

  it("every built-in entry with a footer composer or ConversationEntry(page-default) resolves a non-empty default agent (R8)", () => {
    const panelsById = inspectBuiltinPanelsById();
    const missing: string[] = [];
    for (const application of allApps) {
      const includesPlatform = application.declaration.includePlatformAgentsInChat !== false;
      for (const entry of application.declaration.panelUses ?? []) {
        if (entry.kind === "native") continue;
        if (entry.kind === "frame-conversation") {
          const resolved = entry.defaultAgent ?? (includesPlatform ? { kind: "preset", agentKind: "regular" } : undefined);
          if (!resolved) missing.push(`${application.id}/${entry.id} (frame-conversation)`);
          continue;
        }
        if (!entry.panelId) continue;
        const inspected = panelsById.get(entry.panelId);
        const showsFooterComposer = entry.pageComposer !== "none" && !inspected?.hasEmbeddedAgentChat;
        const hasPageDefaultEntry = Boolean(inspected?.usesPageDefaultConversationEntry);
        if (!showsFooterComposer && !hasPageDefaultEntry) continue;
        const resolved = entry.defaultAgent ?? (includesPlatform ? { kind: "preset", agentKind: "regular" } : undefined);
        if (!resolved) {
          missing.push(
            `${application.id}/${entry.id} (showsFooterComposer=${showsFooterComposer}, pageDefaultConversationEntry=${hasPageDefaultEntry})`,
          );
        }
      }
    }
    expect(missing).toEqual([]);
  });
});

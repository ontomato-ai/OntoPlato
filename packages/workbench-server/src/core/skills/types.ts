import type { OntoplatoSkillConfig, RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import type { SkillWriteRestriction } from "@ontomato/contracts/skills";
import type { SkillManifest } from "./manifest";
import type { SkillPackage } from "./providers";

export type { SkillManifest } from "./manifest";

/** A package found in a file source. Its path stays inside that file source. */
export interface SkillMeta {
  id: string;
  isPublic: boolean;
  path: string;
  manifest: SkillManifest;
  displayTitle?: string;
  config: OntoplatoSkillConfig;
  skillMdPath: string;
}

/** Where a catalogue entry comes from: platform packages live on disk; domain packages live in Java storage. */
export type SkillSource =
  | { kind: "public"; path: string }
  | { kind: "domain"; revision: number };

/** One manageable skill, whatever its source. */
export interface SkillEntry {
  skill: RuntimeSkillRef;
  manifest: SkillManifest;
  /** First top-level Markdown heading from SKILL.md, falling back to the package name when omitted. */
  displayTitle?: string;
  config: OntoplatoSkillConfig;
  source: SkillSource;
  /** System-agent-only skills stay visible in the catalogue but cannot be selected for ordinary agents. */
  selectionRestricted?: boolean;
  provide(): Promise<SkillPackage>;
}

/** The single place that decides whether a skill's content may be changed here. */
export function skillWriteRestriction(entry: Pick<SkillEntry, "source">): SkillWriteRestriction {
  if (entry.source.kind === "public") return { kind: "public" };
  return null;
}

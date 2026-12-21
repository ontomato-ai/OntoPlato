import {
  agentReferencedSkillsSchema,
  runtimeSkillKey,
  type AgentAvailableSkill,
  type AgentReferencedSkills,
  type RuntimeSkillRef,
} from "@ontomato/contracts/agent-runtime-skills";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";

/** One skill chip the reader attached to a draft or a sent user message. */
export type ReferencedSkill = AgentReferencedSkills[number];

/**
 * The host's answer about one agent's skills. A list (empty included) is the service's answer and is authoritative;
 * `null` means the read failed and `undefined` that it has not answered yet. Neither of the last two is an empty list:
 * nothing may be pruned or offered from an answer the host did not get.
 */
export type AvailableSkillsState = readonly AgentAvailableSkill[] | null | undefined;

export function referencedSkillKey(skill: RuntimeSkillRef): string {
  return runtimeSkillKey(skill);
}

export function referencedSkillTitle(item: ReferencedSkill): string {
  return item.title || item.skill.name;
}

/** The runtime identity alone crosses the send boundary; titles are display data kept by the shell. */
export function runtimeSkillRefs(skills: readonly ReferencedSkill[]): RuntimeSkillRef[] {
  return skills.map(({ skill }) => skill);
}

export function sameReferencedSkills(first: readonly ReferencedSkill[], second: readonly ReferencedSkill[]): boolean {
  return first.length === second.length
    && first.every((item, index) => referencedSkillKey(item.skill) === referencedSkillKey(second[index]!.skill)
      && (item.title ?? undefined) === (second[index]!.title ?? undefined));
}

/** Admits only contract-shaped chip state crossing panel state or another boundary. */
export function referencedSkillsFromUnknown(value: unknown): AgentReferencedSkills {
  const parsed = agentReferencedSkillsSchema.safeParse(value);
  return parsed.success ? parsed.data : [];
}

/** JSON state carries no `undefined`: an untitled chip omits its title rather than storing a non-JSON value. */
export function serializeReferencedSkills(skills: readonly ReferencedSkill[]): RuntimeJsonValue[] {
  return skills.map(({ skill, title }) => JSON.parse(JSON.stringify(
    title === undefined ? { skill } : { skill, title },
  )) as RuntimeJsonValue);
}

/** Keeps only chips the agent still offers, refreshing their localized titles from the current available list. */
export function availableReferencedSkills(
  selected: readonly ReferencedSkill[],
  available: readonly AgentAvailableSkill[],
): AgentReferencedSkills {
  const byKey = new Map(available.map((item) => [referencedSkillKey(item.skill), item]));
  const seen = new Set<string>();
  const kept: AgentReferencedSkills = [];
  for (const item of selected) {
    const key = referencedSkillKey(item.skill);
    const current = byKey.get(key);
    if (!current || seen.has(key)) continue;
    seen.add(key);
    kept.push({ skill: current.skill, title: current.title });
  }
  return kept;
}

/** Display details for a runtime reference, using the current localized list when it knows the skill. */
export function titleReferencedSkills(
  skills: readonly RuntimeSkillRef[],
  available: AvailableSkillsState,
): AgentReferencedSkills {
  return displayRuntimeSkillRefs(skills, available);
}

/**
 * Display details for references crossing the send boundary as runtime identities alone. Titles already chosen in the
 * composer win over the directory snapshot so an in-flight send never loses the words the reader saw.
 */
export function displayRuntimeSkillRefs(
  skills: readonly RuntimeSkillRef[],
  available: AvailableSkillsState,
  preferred: readonly ReferencedSkill[] = [],
): AgentReferencedSkills {
  const byKey = new Map((available ?? []).map((item) => [referencedSkillKey(item.skill), item]));
  const chosen = new Map(preferred.map((item) => [referencedSkillKey(item.skill), item]));
  return skills.map((skill) => {
    const key = referencedSkillKey(skill);
    const title = chosen.get(key)?.title ?? byKey.get(key)?.title;
    return title === undefined ? { skill } : { skill, title };
  });
}

import fs from "node:fs";
import path from "node:path";
import { presetAgentDefinitions } from "./preset-definitions";
import { configuredAssistantSkills } from "./skill-selection";
import {
  platformSkillRef,
  runtimeSkillKey,
  runtimeSkillRefFromSelection,
  type AgentAvailableSkill,
  type AgentReferencedSkills,
  type OntoplatoSkillCallback,
  type RuntimeSkillRef,
  type RuntimeSkillSelection,
  type RuntimeSkillVersion,
} from "@ontomato/contracts/agent-runtime-skills";
import type { CurrentPageContext } from "@ontomato/contracts/page-context";
import { assistantSkillCatalogSchema, type AssistantSkillOption } from "@ontomato/contracts/assistant-chat";
import { skillsRoot } from "../../content/layout";
import { SkillScanner } from "../../core/skills/discovery/scanner";
import { skillRegistryManager, type SkillRegistryManager } from "../skills/registry-manager";
import type { SkillEntry } from "../../core/skills/types";
import { HttpError } from "../../utils/errors";
import { skillManager } from "../skills/skill-manager";
import { readSkillView, type SkillView } from "../skills/view";
import { publishSkill, publishSkillPackage } from "../agent-runtime/skills";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { requirePanelEntry } from "../product-panels/application-use";
import { isApplicationPanelUse } from "@ontomato/contracts/product-panels";
import { isAppBuilderKind } from "../app-builder/definition";
import { isOpsDiagnosisKind, OPS_DIAGNOSIS } from "../ops-diagnosis/definition";
import {
  isRetrievalKind,
  isSystemAgentKind,
  mergeSystemAgentSkills,
  RETRIEVAL_BUILT_IN_SKILLS,
  supportedCallbacksForAgent,
  systemAgentBuiltInSkills,
} from "./system-agent-policy";
import type { AssistantOwner } from "./store";
import { RUN_SKILL_CALLBACKS } from "./execution-callback";

/** Collect the union of runtime callbacks declared in `ontoplato.json` across resolved skill entries. */
export function collectSkillCallbacks(entries: readonly Pick<SkillEntry, "config">[]): ReadonlySet<OntoplatoSkillCallback> {
  const callbacks = new Set<OntoplatoSkillCallback>();
  for (const entry of entries) {
    for (const callback of entry.config.callbacks) callbacks.add(callback);
  }
  return callbacks;
}

const REPORT_SKILL_REF = platformSkillRef("ontoplato-report");
const REPORT_SKILL_KEY = runtimeSkillKey(REPORT_SKILL_REF);

/** Whether the agent carries the built-in report skill (`ontoplato-report`) available in the domain registry. */
export function hasReportSkill(
  agent: { kind: string; skills: readonly RuntimeSkillRef[] },
  registry: Pick<SkillRegistryManager, "getSkillByRef">,
): boolean {
  if (isAppBuilderKind(agent.kind)) {
    return Boolean(registry.getSkillByRef(REPORT_SKILL_REF));
  }
  return effectiveAssistantSkills(agent).some(
    (ref) => runtimeSkillKey(ref) === REPORT_SKILL_KEY && Boolean(registry.getSkillByRef(ref)),
  );
}

/** Check whether any configured skill in `refs` declares `callback` in the given domain skill registry. */
export function hasDeclaredSkillCallback(
  refs: readonly RuntimeSkillRef[],
  registry: Pick<SkillRegistryManager, "getSkillByRef">,
  callback: OntoplatoSkillCallback,
): boolean {
  return refs.some((ref) => registry.getSkillByRef(ref)?.config.callbacks.includes(callback) === true);
}

/** Load a domain's skill registry and test whether any referenced skill declares `callback`. */
export async function skillsDeclareCallback(
  domainId: string,
  refs: readonly RuntimeSkillRef[],
  callback: OntoplatoSkillCallback,
  locale?: string,
): Promise<boolean> {
  if (!refs.length) return false;
  const registry = await skillRegistryManager.forDomain(domainId, locale);
  return hasDeclaredSkillCallback(refs, registry, callback);
}

function assistantSkillOption(
  entry: SkillEntry,
  locale?: string,
  supportedCallbacks: ReadonlySet<OntoplatoSkillCallback> = RUN_SKILL_CALLBACKS,
): AssistantSkillOption {
  const { skill } = entry;
  const { title, description } = skillManager.describeSkill(entry, locale);
  const unavailable = entry.selectionRestricted
    ? { reason: tForLocale(locale, "assistant.skills.systemRestricted.reason") }
    : entry.config.callbacks.some(callback => !supportedCallbacks.has(callback))
      ? { reason: tForLocale(locale, "assistant.skills.unsupportedCallback.reason") }
      : undefined;
  return {
    skill, title, description,
    ...(unavailable ? { unavailable } : {}),
  };
}

/** Startup registration: scan `skills/{zh,en}` (or a flat skills root) and publish every built-in platform skill. */
export async function registerAssistantSkills() {
  const root = skillsRoot();
  const localeDirs = ["zh", "en"]
    .map((lang) => path.join(root, lang))
    .filter((dir) => fs.statSync(dir, { throwIfNoEntry: false })?.isDirectory());
  const scanRoots = localeDirs.length ? localeDirs : [root];
  for (const dir of scanRoots) {
    for (const skill of await new SkillScanner(dir, true).scan()) {
      await publishSkill(skill.path, platformSkillRef(skill.id));
    }
  }
}

export async function countAssistantSkills(domainId: string, credentials: AssistantCredentials): Promise<number> {
  return countAssistantSkillsFromView(await readSkillView(domainId, credentials));
}

export function countAssistantSkillsFromView(view: SkillView): number {
  return view.registry.getSkills().length;
}

export async function readAssistantSkillView(
  domainId: string,
  initiatorCredentials: AssistantCredentials,
  userId?: string,
  agentKind?: string,
) {
  const view = await readSkillView(domainId, initiatorCredentials, userId);
  const entries = view.registry.getSkills();
  const keys = new Map(entries.map(entry => [runtimeSkillKey(entry.skill), entry] as const));
  const supportedCallbacks = supportedCallbacksForAgent(agentKind);
  return {
    ...view,
    options: entries.map(entry => assistantSkillOption(entry, initiatorCredentials.locale, supportedCallbacks)),
    hasSkill: (ref: RuntimeSkillRef) => keys.has(runtimeSkillKey(ref)),
    isSkillSelectable: (ref: RuntimeSkillRef) => {
      const entry = keys.get(runtimeSkillKey(ref));
      return !!entry && !entry.selectionRestricted
        && entry.config.callbacks.every(callback => supportedCallbacks.has(callback));
    },
  };
}

export type AssistantSkillView = Awaited<ReturnType<typeof readAssistantSkillView>>;

export function visibleAssistantSkillRefs(refs: readonly RuntimeSkillRef[], view: AssistantSkillView): RuntimeSkillRef[] {
  return [...new Map(refs.filter(ref => view.hasSkill(ref)).map(ref => [runtimeSkillKey(ref), ref])).values()];
}

export function hasHiddenAssistantSkillRefs(refs: readonly RuntimeSkillRef[], view: AssistantSkillView): boolean {
  return visibleAssistantSkillRefs(refs, view).length !== [...new Map(refs.map(ref => [runtimeSkillKey(ref), ref])).values()].length;
}

export function effectiveAssistantSkills(
  agent: { kind: string; skills: readonly RuntimeSkillRef[] },
  view?: Pick<AssistantSkillView, "hasSkill" | "isSkillSelectable">,
): RuntimeSkillRef[] {
  const extra = view ? agent.skills.filter(view.isSkillSelectable) : agent.skills;
  const builtIn = (agent.kind === "gewu-modeling" || agent.kind === "gewu-knowledge")
    ? presetAgentDefinitions[agent.kind].builtInSkills
    : isOpsDiagnosisKind(agent.kind)
    ? OPS_DIAGNOSIS.skills
    : isRetrievalKind(agent.kind)
      ? RETRIEVAL_BUILT_IN_SKILLS
      : [];
  return configuredAssistantSkills({ kind: agent.kind, skills: [...builtIn, ...extra] });
}

export async function assistantSkillCatalog(
  domainId: string,
  credentials: AssistantCredentials,
  view?: AssistantSkillView,
  agentKind?: string,
) {
  const resolved = view ?? await readAssistantSkillView(domainId, credentials, undefined, agentKind);
  return assistantSkillCatalogSchema.parse({ skills: resolved.options });
}

function skillNotFound() {
  return new HttpError(400, "Skill is not in this domain's catalogue", "SKILL_NOT_FOUND");
}

function checkSkillSelection(
  refs: readonly RuntimeSkillRef[],
  view: AssistantSkillView,
  supportedCallbacks?: ReadonlySet<OntoplatoSkillCallback>,
) {
  const names = new Set<string>();
  for (const ref of refs) {
    if (!view.isSkillSelectable(ref)) throw skillNotFound();
    if (supportedCallbacks) {
      const entry = view.registry.getSkillByRef(ref);
      if (!entry || !entry.config.callbacks.every(callback => supportedCallbacks.has(callback))) {
        throw skillNotFound();
      }
    }
    if (names.has(ref.name)) throw new HttpError(400, "Selected skill names must be unique", "INVALID_REQUEST");
    names.add(ref.name);
  }
}

export async function validateAssistantSkills(domainId: string, refs: readonly RuntimeSkillRef[], credentials: AssistantCredentials,
  view?: AssistantSkillView, agentKind?: string,
) {
  const resolved = view ?? await readAssistantSkillView(domainId, credentials, undefined, agentKind);
  checkSkillSelection(refs, resolved, agentKind ? supportedCallbacksForAgent(agentKind) : undefined);
  return [...refs];
}

export function loadedSkillVersion(ref: RuntimeSkillRef, loaded: readonly RuntimeSkillVersion[]): RuntimeSkillVersion | null {
  const actual = loaded.find(({ skill }) => runtimeSkillKey(skill) === runtimeSkillKey(ref));
  return actual ? { skill: actual.skill, digest: actual.digest } : null;
}

type AgentSkills = { kind: string; skills: readonly RuntimeSkillSelection[] };

async function currentAssistantSkills(domainId: string, agent: AgentSkills, credentials: AssistantCredentials, userId?: string) {
  const view = await readAssistantSkillView(domainId, credentials, userId, agent.kind);
  const builtIn = isSystemAgentKind(agent.kind) ? await systemAgentBuiltInSkills(agent.kind, credentials.locale) : [];
  const selected = mergeSystemAgentSkills(builtIn, agent.skills.filter(view.isSkillSelectable));
  const supported = supportedCallbacksForAgent(agent.kind);
  return selected.flatMap(ref => {
    const entry = view.registry.getSkillByRef(ref);
    if (!entry || entry.config.callbacks.some(callback => !supported.has(callback))) return [];
    return [{ ref, entry }];
  });
}

export async function availableAssistantSkills(domainId: string, agent: AgentSkills, credentials: AssistantCredentials, userId?: string): Promise<AgentAvailableSkill[]> {
  return (await currentAssistantSkills(domainId, agent, credentials, userId)).map(({ ref, entry }) => {
    const { title, description } = skillManager.describeSkill(entry, credentials.locale);
    return { skill: entry.skill, title, description, preload: ref.preload === true, surface: entry.config.surface };
  });
}

function requireReferencedSkills<T>(references: readonly RuntimeSkillRef[], available: ReadonlyMap<string, T>, locale?: string): Map<string, T> {
  const selected = new Map<string, T>();
  for (const skill of references) {
    const key = runtimeSkillKey(skill);
    const value = available.get(key);
    if (value === undefined) throw new HttpError(403, tForLocale(locale, "assistant.skills.invalidReference"), "FORBIDDEN");
    selected.set(key, value);
  }
  return selected;
}

export async function bindReferencedSkills(domainId: string, agent: AgentSkills, credentials: AssistantCredentials,
  userId: string, references: readonly RuntimeSkillRef[],
): Promise<AgentReferencedSkills> {
  const available = await availableAssistantSkills(domainId, agent, credentials, userId);
  const selected = requireReferencedSkills(references, new Map(available.map(skill => [runtimeSkillKey(skill.skill), skill])), credentials.locale);
  return [...selected.values()].map(({ skill, title }) => ({ skill, title }));
}

async function validateCurrentPage(owner: AssistantOwner, credentials: AssistantCredentials, pageSkillContext?: CurrentPageContext) {
  if (!pageSkillContext) return null;
  const entry = await requirePanelEntry(credentials, {
    applicationId: pageSkillContext.applicationId,
    useId: pageSkillContext.useId,
  }, owner);
  if (!isApplicationPanelUse(entry.use) || entry.use.id !== pageSkillContext.useId || entry.use.pageKey !== pageSkillContext.pageKey
      || entry.use.panelId !== pageSkillContext.panelId || entry.use.path !== pageSkillContext.path)
    throw new HttpError(403, "Current page does not match its admitted entry", "FORBIDDEN");
  return pageSkillContext;
}

/** Bind the run to the current skill versions, and apply explicit preloads only to this run. */
export async function prepareAssistantSkills(domainId: string, agent: AgentSkills,
  initiatorCredentials: AssistantCredentials, pageSkillContext?: CurrentPageContext, userId?: string,
  referencedSkills: AgentReferencedSkills = [],
) {
  const selected = await currentAssistantSkills(domainId, agent, initiatorCredentials, userId);
  const explicit = requireReferencedSkills(referencedSkills.map(({ skill }) => skill),
    new Map(selected.map(item => [runtimeSkillKey(item.ref), item])), initiatorCredentials.locale);
  const currentPage = await validateCurrentPage({ domainId, userId: userId ?? "" }, initiatorCredentials, pageSkillContext);
  const skills: RuntimeSkillVersion[] = [];
  for (const { ref, entry } of selected) {
    const skill = runtimeSkillRefFromSelection(ref);
    const { digest } = entry.source.kind === "public"
      ? await publishSkill(entry.source.path, skill)
      : await publishSkillPackage(await entry.provide(), domainId);
    skills.push({
      skill, digest,
      ...(ref.preload ? { preload: true } : {}),
      ...(explicit.has(runtimeSkillKey(skill)) ? { preload: true, explicitlyReferenced: true } : {}),
    });
  }
  const callbacks = collectSkillCallbacks(selected.map(({ entry }) => entry));
  return { skills, callbacks, pageControl: callbacks.has("page-control"), currentPage };
}

/** System agents validate a page-initiated placement; their intrinsic skill list already publishes the operator. */
export async function validateCurrentPageContext(domainId: string, credentials: AssistantCredentials,
  pageSkillContext: CurrentPageContext, userId?: string,
) {
  return validateCurrentPage({ domainId, userId: userId ?? "" }, credentials, pageSkillContext);
}

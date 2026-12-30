import fs from "node:fs";
import path from "node:path";
import { presetAgentDefinitions } from "./preset-definitions";
import { configuredAssistantSkills } from "./skill-selection";
import {
  PLATFORM_SKILL_PROVIDER,
  platformSkillRef,
  runtimeSkillKey,
  runtimeSkillRefFromSelection,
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
import type { SkillEntry, SkillMeta } from "../../core/skills/types";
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
  RETRIEVAL_BUILT_IN_SKILLS,
  supportedCallbacksForAgent,
  systemAgentBuiltInSkills,
} from "./system-agent-policy";
import type { AssistantOwner } from "./store";
import { RUN_SKILL_CALLBACKS } from "./execution-callback";
import { createLogger } from "../../logging/logger";

const logger = createLogger("assistant-skills");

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

/** The callbacks a skill declares that a run prepared here cannot provide; such a skill is not loaded. */
function unservedCallbacks(config: Pick<SkillEntry["config"], "callbacks">) {
  return config.callbacks.filter(callback => !RUN_SKILL_CALLBACKS.has(callback));
}

/** Keeps the skills a run can serve, and logs each one left out for a callback the run cannot provide. */
function servedSkills<T>(items: readonly T[], describe: (item: T) => { name: string; config: Pick<SkillEntry["config"], "callbacks"> }) {
  return items.filter(item => {
    const { name, config } = describe(item);
    const missing = unservedCallbacks(config);
    if (missing.length) logger.info(`Skill ${name} not loaded: the run cannot provide its callback ${missing.join(", ")}`);
    return missing.length === 0;
  });
}

function platformSkillMeta(refs: readonly RuntimeSkillSelection[], catalog: readonly SkillMeta[]) {
  const byId = new Map(catalog.map((meta) => [meta.id, meta] as const));
  return refs.map((ref) => {
    if (ref.namespace.kind !== "provider" || ref.namespace.provider !== PLATFORM_SKILL_PROVIDER) {
      throw new HttpError(422, `System skill ${ref.name} must use the platform provider`, "SKILL_NOT_FOUND");
    }
    const meta = byId.get(ref.name);
    if (!meta) throw new HttpError(422, `Platform skill ${ref.name} is unavailable`, "SKILL_NOT_FOUND");
    return { ref, meta };
  });
}

/** The platform skills among `refs` a run prepared here loads: those whose declared callbacks it can provide. */
export async function loadablePlatformSkills(refs: readonly RuntimeSkillSelection[], locale?: string) {
  const resolved = platformSkillMeta(refs, await skillRegistryManager.publicSkills(locale));
  return resolved.filter(({ meta }) => unservedCallbacks(meta.config).length === 0).map(({ ref }) => ref);
}

/** Publish a system agent's platform skills for the caller's locale and collect their declared callbacks. */
export async function publishPlatformSkillsForLocale(
  refs: readonly RuntimeSkillSelection[],
  locale?: string,
): Promise<{ skills: RuntimeSkillVersion[]; callbacks: ReadonlySet<OntoplatoSkillCallback> }> {
  const resolved = servedSkills(platformSkillMeta(refs, await skillRegistryManager.publicSkills(locale)),
    ({ ref, meta }) => ({ name: ref.name, config: meta.config }));
  const published = await Promise.all(
    resolved.map(({ ref, meta }) => publishSkill(meta.path, runtimeSkillRefFromSelection(ref))),
  );
  const skills: RuntimeSkillVersion[] = published.map((version, index) => ({
    skill: version.skill,
    digest: version.digest,
    ...(resolved[index]!.ref.preload ? { preload: true } : {}),
  }));
  const callbacks = collectSkillCallbacks(resolved.map(({ meta }) => meta));
  return { skills, callbacks };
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

async function publishSelectedSkill(
  domainId: string,
  ref: RuntimeSkillSelection,
  view: AssistantSkillView,
): Promise<{ version: RuntimeSkillVersion; entry: SkillEntry }> {
  const entry = view.registry.getSkillByRef(ref);
  if (!entry || entry.selectionRestricted)
    throw new HttpError(422, "A selected skill is not available", "SKILL_NOT_FOUND");
  const version: RuntimeSkillVersion = entry.source.kind === "public"
    ? await publishSkill(entry.source.path, runtimeSkillRefFromSelection(ref))
    : await publishSkillPackage(await entry.provide(), domainId);
  const { description: _description, ...admitted } = version as RuntimeSkillVersion & { description?: string };
  return {
    version: { ...admitted, ...(ref.preload ? { preload: true } : {}) },
    entry,
  };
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

/** Bind one user-initiated turn to the exact versions of its selected skills and their declared callbacks. */
export async function prepareAssistantSkills(domainId: string, agent: { kind: string; skills: readonly RuntimeSkillRef[] },
  initiatorCredentials: AssistantCredentials, pageSkillContext?: CurrentPageContext, userId?: string,
) {
  if (isSystemAgentKind(agent.kind)) {
    const builtIn = await systemAgentBuiltInSkills(agent.kind, initiatorCredentials.locale);
    return prepareSystemAgentSkills(domainId, builtIn, agent.skills, initiatorCredentials, pageSkillContext, userId);
  }
  const owner = { domainId, userId: userId ?? "" };
  const currentPage = await validateCurrentPage(owner, initiatorCredentials, pageSkillContext);
  const view = await readAssistantSkillView(domainId, initiatorCredentials, userId);
  const chosen = effectiveAssistantSkills(agent, view);
  const selected = servedSkills(chosen, ref => ({ name: ref.name, config: view.registry.getSkillByRef(ref)!.config }));
  const skills: RuntimeSkillVersion[] = [];
  const entries: SkillEntry[] = [];
  for (const ref of selected) {
    const published = await publishSelectedSkill(domainId, ref, view);
    skills.push(published.version);
    entries.push(published.entry);
  }
  const callbacks = collectSkillCallbacks(entries);
  return {
    skills,
    callbacks,
    pageControl: callbacks.has("page-control"),
    currentPage,
  };
}

/** System agents publish platform built-in skills plus domain-added skills and collect all declared callbacks. */
export async function prepareSystemAgentSkills(
  domainId: string,
  builtIn: readonly RuntimeSkillSelection[],
  extra: readonly RuntimeSkillSelection[],
  initiatorCredentials: AssistantCredentials,
  pageSkillContext?: CurrentPageContext,
  userId?: string,
) {
  const owner = { domainId, userId: userId ?? "" };
  const [currentPage, publishedBuiltIn, view] = await Promise.all([
    pageSkillContext ? validateCurrentPage(owner, initiatorCredentials, pageSkillContext) : Promise.resolve(null),
    publishPlatformSkillsForLocale(builtIn, initiatorCredentials.locale),
    extra.length ? readAssistantSkillView(domainId, initiatorCredentials, userId) : Promise.resolve(undefined),
  ]);
  const skills: RuntimeSkillVersion[] = [...publishedBuiltIn.skills];
  const callbacks = new Set<OntoplatoSkillCallback>(publishedBuiltIn.callbacks);
  if (extra.length && view) {
    const builtInKeys = new Set(builtIn.map(runtimeSkillKey));
    const uniqueExtra = extra.filter(ref => !builtInKeys.has(runtimeSkillKey(ref)));
    const selectable = uniqueExtra.filter(view.isSkillSelectable);
    const selected = servedSkills(selectable, ref => ({ name: ref.name, config: view.registry.getSkillByRef(ref)!.config }));
    for (const ref of selected) {
      const published = await publishSelectedSkill(domainId, ref, view);
      skills.push(published.version);
      for (const callback of published.entry.config.callbacks) callbacks.add(callback);
    }
  }
  return {
    skills,
    callbacks,
    pageControl: callbacks.has("page-control"),
    currentPage,
  };
}

/** System agents validate a page-initiated placement; their intrinsic skill list already publishes the operator. */
export async function validateCurrentPageContext(domainId: string, credentials: AssistantCredentials,
  pageSkillContext: CurrentPageContext, userId?: string,
) {
  return validateCurrentPage({ domainId, userId: userId ?? "" }, credentials, pageSkillContext);
}

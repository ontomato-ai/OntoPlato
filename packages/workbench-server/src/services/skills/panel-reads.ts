import { z } from "zod";
import { runtimeSkillKey, runtimeSkillSelectionSchema, type RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";
import {
  panelReadParameterSchemas,
  type PanelOption,
  type PanelOptionList,
  type PanelRecord,
  type PanelRecordQuery,
} from "@ontomato/contracts/panel-projection";
import type { SkillCatalogDiagnostics, SkillInfo, SkillWriteRestriction } from "@ontomato/contracts/skills";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { assistantSkillCatalog } from "../assistant/skills";
import type { ProductOwner } from "../product-governance/service-authentication";
import { skillManager } from "./skill-manager";
import { skillDeleteRefusal } from "./panel-operation-owner";
import { type SkillView } from "./view";

/*
 * The skill owner's named reads for panels:
 * - `options` and `resolve` answer a reference picker from the catalogue the initiating reader can see.
 * - `query`, `record`, `files`, and `file` browse the skill library and its package files through `skillManager`,
 *   marking read-only provider and public packages in each row.
 */

/** Optional skill option modifiers for system agent editors. */
export interface SkillOptionsRequest {
  /** Agent kind whose runtime callback constraints determine which skills are selectable. */
  agentKind?: string;
  /** Platform built-in skills locked on this system agent (shown checked and non-removable in the picker). */
  lockedSkillKeys?: ReadonlySet<string>;
}

/** The values a form already holds, each a skill selection, in their submitted order. */
export interface SkillResolveRequest {
  values: readonly RuntimeSkillSelection[];
  /** Agent kind whose runtime callback constraints determine which skills are selectable. */
  agentKind?: string;
  /** The values are a system agent's own skills: one reserved for system agents is not unavailable to it. */
  systemAgent?: boolean;
  /** Platform built-in skills locked on this system agent. */
  lockedSkillKeys?: ReadonlySet<string>;
}

export type SkillReads = {
  count(): Promise<PanelRecordQuery>;
  options(request?: SkillOptionsRequest): Promise<PanelOptionList>;
  resolve(request: SkillResolveRequest): Promise<PanelOptionList>;
  query(params: Record<string, unknown>): Promise<PanelRecordQuery>;
  record(primaryKey: string): Promise<PanelRecord>;
  files(primaryKey: string): Promise<PanelRecord[]>;
  file(primaryKey: string, params: Record<string, unknown>): Promise<PanelRecord>;
};

const queryInputSchema = z.object({
  search: z.string().optional(),
  cursor: z.string().regex(/^\d+$/).optional(),
  size: z.number().int().positive().optional(),
}).strict();

const fileInputSchema = z.object({
  path: panelReadParameterSchemas.skillFilePath,
}).strict();

export function createSkillReadAdapter(
  owner: ProductOwner, viewer: AssistantCredentials, _callerUserName?: string, libraryView?: SkillView,
): SkillReads {
  const t = (key: string, params?: Record<string, unknown>) => tForLocale(viewer.locale, key, params);

  function diagnosticText(diagnostics?: SkillCatalogDiagnostics): string[] | undefined {
    if (!diagnostics) return;
    const messages = diagnostics.items.map(({ title, field, reason }) => {
      const label = title ?? t("assistant.skills.unavailable.name");
      return [label, field, t(`skills.diagnostics.${reason}`)].filter(Boolean).join(" · ");
    });
    if (diagnostics.sourceUnavailable) messages.push(t("skills.diagnostics.sourceUnavailable"));
    return messages.length ? messages : undefined;
  }
  const unavailable = () => ({
    label: t("assistant.skills.unavailable.name"),
    reason: t("assistant.skills.unavailable.reason"),
  });

  function sourceText(restriction: SkillWriteRestriction): string {
    if (restriction === null) return t("panels.skill.sourceDomain");
    return restriction.kind === "public" ? t("panels.skill.sourcePublic") : restriction.providerName;
  }

  function skillFieldLabels() {
    return {
      description: t("panels.skill.fields.description"),
      source: t("panels.skill.fields.source"),
      writeRestriction: t("panels.skill.fields.writeRestriction"),
    };
  }

  function skillRow(skill: SkillInfo, fieldLabels: Record<string, string>): PanelRecord {
    return {
      primaryKey: skill.id,
      label: skill.title,
      ...(skill.description ? { subtitle: skill.description } : {}),
      fieldLabels,
      fields: {
        description: skill.description,
        source: sourceText(skill.writeRestriction),
        writeRestriction: skillDeleteRefusal(skill.writeRestriction, viewer.locale)?.reason ?? "",
      },
    };
  }

  return {
    async count() {
      return { rows: [], total: libraryView
        ? libraryView.registry.getSkills().length : await skillManager.countSkills(owner.domainId, viewer) };
    },
    async options(request?: SkillOptionsRequest) {
      const { skills, diagnostics } = await assistantSkillCatalog(owner.domainId, viewer, undefined, request?.agentKind);
      const messages = diagnosticText(diagnostics);
      const lockedKeys = request?.lockedSkillKeys;
      const lockedReason = lockedKeys?.size ? t("assistant.skills.systemBuiltIn.reason") : undefined;
      const options = skills.map(({ skill, title, description, unavailable }): PanelOption => {
        const primaryKey = runtimeSkillKey(skill);
        const isLocked = lockedKeys?.has(primaryKey) === true;
        return {
          primaryKey,
          value: skill,
          label: title,
          description,
          ...(isLocked ? { locked: { reason: lockedReason! } } : unavailable ? { unavailable } : {}),
        };
      });
      options.sort((a, b) => Number(Boolean(a.unavailable)) - Number(Boolean(b.unavailable)));
      return {
        options,
        ...(messages ? { diagnostics: messages } : {}),
      };
    },
    async resolve({ values, agentKind, systemAgent, lockedSkillKeys }: SkillResolveRequest) {
      const { skills } = await assistantSkillCatalog(owner.domainId, viewer, undefined, agentKind);
      const catalogue = new Map(skills.map(option => [runtimeSkillKey(option.skill), option]));
      const { label, reason } = unavailable();
      const lockedReason = lockedSkillKeys?.size ? t("assistant.skills.systemBuiltIn.reason") : undefined;
      return {
        options: values.map((held): PanelOption => {
          // A held value is a selection; whether it is loaded at the start is no part of which skill it is.
          const { preload: _preload, ...skill } = runtimeSkillSelectionSchema.parse(held);
          const primaryKey = runtimeSkillKey(skill);
          const visible = catalogue.get(primaryKey);
          const isLocked = lockedSkillKeys?.has(primaryKey) === true;
          return visible
            ? {
                primaryKey,
                value: skill,
                label: visible.title,
                description: visible.description,
                ...(isLocked
                  ? { locked: { reason: lockedReason! } }
                  : visible.unavailable && !systemAgent
                    ? { unavailable: visible.unavailable }
                    : {}),
              }
            : { primaryKey, value: skill, label, unavailable: { reason } };
        }),
      };
    },
    async query(params: Record<string, unknown>) {
      const { search, cursor, size } = queryInputSchema.parse(params);
      const needle = search?.trim() ?? "";
      const catalogue = libraryView
        ? skillManager.describeLibrary(libraryView, viewer.locale)
        : needle ? await skillManager.searchSkills(owner.domainId, needle, viewer) : await skillManager.getAllSkills(owner.domainId, viewer);
      const { skills, diagnostics } = libraryView && needle ? skillManager.searchLibrary(catalogue, needle) : catalogue;
      const messages = diagnosticText(diagnostics);
      const offset = cursor === undefined ? 0 : Number(cursor);
      const labels = skillFieldLabels();
      return {
        rows: skills.slice(offset, size === undefined ? undefined : offset + size).map(skill => skillRow(skill, labels)),
        ...(size !== undefined && offset + size < skills.length ? { nextCursor: String(offset + size) } : {}),
        total: skills.length,
        ...(messages ? { diagnostics: messages } : {}),
      };
    },
    async record(primaryKey: string) {
      const skill = libraryView
        ? skillManager.describeSkill(libraryView.requireSkillById(primaryKey), viewer.locale)
        : await skillManager.getSkillInfo(owner.domainId, primaryKey, viewer);
      return skillRow(skill, skillFieldLabels());
    },
    async files(primaryKey: string) {
      const files = libraryView
        ? await skillManager.listFilesFromEntry(libraryView.requireSkillById(primaryKey))
        : await skillManager.listSkillFiles(owner.domainId, primaryKey, viewer);
      const fieldLabels = { size: t("panels.skill.fields.size") };
      return files.map(entry => ({
        primaryKey: entry.path,
        label: entry.path,
        fieldLabels,
        fields: { size: String(entry.size) },
      }));
    },
    async file(primaryKey: string, params: Record<string, unknown>) {
      const { path } = fileInputSchema.parse(params);
      const preview = libraryView
        ? await skillManager.previewFileFromEntry(libraryView.requireSkillById(primaryKey), path)
        : await skillManager.previewSkillFile(owner.domainId, primaryKey, path, viewer);
      return {
        primaryKey: path,
        label: path,
        fieldLabels: {
          content: t("panels.skill.fields.content"),
          size: t("panels.skill.fields.size"),
        },
        fields: preview.binary
          ? { content: "", binary: true, size: preview.size }
          : { content: preview.content, binary: false, size: preview.size },
      };
    },
  };
}

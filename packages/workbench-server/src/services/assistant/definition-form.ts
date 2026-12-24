import { z } from "zod";
import type { RuntimeEngineCatalog } from "@ontomato/contracts/agent-runtime";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";
import { assistantAgentInputSchema, assistantAgentPanelValuesSchema as inputSchema, type AssistantAgentDefinition } from "@ontomato/contracts/assistant-chat";
import { firstPublicationOptionsSchema, type FirstPublicationOptions } from "@ontomato/contracts/object-publication";
import type { PanelFormDescription, PanelFormField, PanelFormRequest, PanelFormValues } from "@ontomato/contracts/panel-projection";
import type { FormFieldError } from "@ontomato/contracts/form-fields";
import type { ModelSelection } from "@ontomato/contracts/model-settings";
import { EXTERNAL_MCP_SERVICE, OBJECT_TYPE, RELATIONSHIP, SKILL, USER, AGENT_DEFINITION } from "@ontomato/contracts/panel-client-requests";
import { tForLocale } from "../../i18n";
import { tForLocale as agentDefinitionOperationText } from "../../i18n";
import { isEngineInstalled, isEngineSelectionAllowed, readEngineCatalog, unavailableEngineMessage } from "../../platform/agent-runtime/engine-selection";
import { checksModelSelection, unavailableChatModelMessage } from "../../platform/agent-runtime/model-selection";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import {
  AgentDefinitionFieldError, agentDefinitionSave, agentFormJsonSchema, parseAgentDefinitionForm, parseAgentDefinitionUpdateForm,
} from "./definition-form-schema";
import { agentAllowed, requireAgent, requireAgentCreation } from "./authorization";
import {
  checkedAgentDefinitionSkills, checkedDefinition, checkedDelegationTargets, projectAgentDefinitionSkills, readAgentDefinitionRow, readStoredAgentDefinition,
} from "./definitions";
import { readExecutionOptions } from "./execution-setting";
import { readFirstPublicationOptions } from "../product-governance/authorization";
import { assistantDescription, assistantName } from "./labels";
import {
  knowledgeSpaceOptionsSchema, modelChoicesSchema, readKnowledgeSpaceOptions, readModelChoices,
  type KnowledgeSpaceOptions, type ModelChoices,
} from "./model-panel-form";
import { isPresetAgentKind, presetAgentDefinitions, regularPresetSkillsFromCatalogue } from "./preset-definitions";
import { defaultSystemPrompt } from "./prompts";
import { resolveAssistantSkillReferences } from "./skill-references";
import { readAssistantSkillView, visibleAssistantSkillRefs, type AssistantSkillView } from "./skills";
import type { AssistantOwner } from "./store";
import {
  enforceSystemAgentUpdateLocks,
  isSystemAgentKind,
  mergeSystemAgentSkills,
  systemAgentBuiltInSkills,
  systemAgentFieldLock,
} from "./system-agent-policy";

type CurrentValues = Omit<AssistantAgentDefinition, "id" | "sortOrder" | "applicationId">;
const initialValues: CurrentValues = {
  name: "", description: "", icon: null, enabled: true, showInAgentPicker: true, systemPrompt: "",
  ...assistantAgentInputSchema.pick({ engine: true, modelSelection: true, classNames: true, knowledgeSpaceIds: true, enabledMcpServiceIds: true, starterPrompts: true }).parse({}),
  skills: [], executionUserId: null, delegationTargets: null,
};
type Control = PanelFormField["control"];
const reference = (objectType: string, multiple = false): Control => ({ kind: "reference", objectType, multiple });
/** The agent page's sections, in its order (原页面对照《智能体设置》): each field below names the one it is drawn in. */
const SECTIONS = ["basics", "model", "prompt", "capabilities", "execution", "data"] as const;
/** The sections with a line under their title, as the page had. */
const SECTION_HINTS = new Set<(typeof SECTIONS)[number]>(["model", "prompt", "capabilities", "execution", "data"]);
const fields = [
  { key: "name", path: "/name", schema: inputSchema.shape.name, control: { kind: "text" }, section: "basics", placeholder: true },
  { key: "description", path: "/description", schema: inputSchema.shape.description, control: { kind: "text", multiline: true }, section: "basics", placeholder: true },
  { key: "icon", path: "/icon", schema: inputSchema.shape.icon, control: { kind: "avatar" }, section: "basics" },
  { key: "starterPrompts", path: "/starterPrompts", schema: inputSchema.shape.starterPrompts, control: { kind: "string-array" }, section: "basics", help: true },
  { key: "enabled", path: "/enabled", schema: inputSchema.shape.enabled, control: { kind: "switch" }, section: "basics", help: true },
  { key: "showInAgentPicker", path: "/showInAgentPicker", schema: inputSchema.shape.showInAgentPicker, control: { kind: "switch" }, section: "basics", help: true },
  // The runtime's installed engine catalog replaces the options when the form is presented.
  { key: "engine", path: "/engine", schema: inputSchema.shape.engine,
    control: { kind: "select", options: [] }, section: "model" },
  // The model settings owner's choices replace the options when the form is presented.
  { key: "modelSelection", path: "/modelSelection", schema: inputSchema.shape.modelSelection.removeDefault(),
    control: { kind: "select", presentation: "cascade", options: [] }, section: "model" },
  { key: "systemPrompt", path: "/systemPrompt", schema: inputSchema.shape.systemPrompt, control: { kind: "text", presentation: "markdown" }, section: "prompt" },
  { key: "skills", path: "/skills", schema: inputSchema.shape.skills, control: reference(SKILL, true), section: "capabilities", help: true },
  { key: "enabledMcpServiceIds", path: "/enabledMcpServiceIds", schema: inputSchema.shape.enabledMcpServiceIds,
    control: reference(EXTERNAL_MCP_SERVICE, true), section: "capabilities", help: true },
  { key: "delegationTargets", path: "/delegationTargets", schema: inputSchema.shape.delegationTargets,
    control: reference(AGENT_DEFINITION, true), section: "capabilities", help: true },
  { key: "executionUserId", path: "/executionUserId", schema: inputSchema.shape.executionUserId, control: reference(USER), section: "execution" },
  { key: "knowledgeSpaceIds", path: "/knowledgeSpaceIds", schema: inputSchema.shape.knowledgeSpaceIds,
    control: { kind: "select", multiple: true, options: [] }, section: "data", help: true },
  { key: "classNames", path: "/classNames", schema: inputSchema.shape.classNames,
    control: { kind: "reference", objectType: OBJECT_TYPE, multiple: true, relatedObjectTypes: [RELATIONSHIP] }, section: "data", help: true },
] satisfies {
  key: keyof typeof initialValues; path: string; schema: z.ZodTypeAny; control: Control; section: (typeof SECTIONS)[number]; help?: true;
  placeholder?: true;
}[];

const fieldSchemas = fields.map(({ schema, help: _help, placeholder: _placeholder, ...field }) => ({
  ...field, valueSchema: agentFormJsonSchema(schema),
  // What a reader must fill in before saving, as the agent settings page always asked: the name alone. The others the
  // save body carries are given their values here and may stay as they are (原页面对照《智能体设置》, 2026-11-22).
  required: field.key === "name",
}));

function serializeSkillSelection(skill: RuntimeSkillSelection): RuntimeJsonValue {
  return {
    namespace: { ...skill.namespace },
    name: skill.name,
    ...(skill.preload ? { preload: true } : {}),
  };
}

function fieldDefaults(
  agentKind: string | undefined,
  locale?: string,
  skillView?: AssistantSkillView,
): Partial<Record<keyof CurrentValues, RuntimeJsonValue>> {
  const defaults: Partial<Record<keyof CurrentValues, RuntimeJsonValue>> = {
    modelSelection: { modelId: null },
  };
  if (agentKind && isPresetAgentKind(agentKind)) {
    const preset = presetAgentDefinitions[agentKind];
    const presetName = assistantName({ kind: preset.kind, name: preset.name }, locale);
    const presetDescription = assistantDescription({ kind: preset.kind, description: preset.description }, locale);
    const presetPrompt = defaultSystemPrompt(preset.kind, locale);
    defaults.name = presetName;
    defaults.description = presetDescription;
    if (presetPrompt !== null) defaults.systemPrompt = presetPrompt;
    const rawPresetSkills = agentKind === "regular"
      ? regularPresetSkillsFromCatalogue(
        skillView!.registry.getSkills()
          .filter(entry => entry.source.kind === "public")
          .map(entry => ({ id: entry.skill.name, config: entry.config })),
      )
      : preset.skills;
    const presetSkills = (skillView
      ? visibleAssistantSkillRefs(rawPresetSkills, skillView)
      : rawPresetSkills) as readonly RuntimeSkillSelection[];
    if (presetSkills.length > 0) defaults.skills = presetSkills.map(serializeSkillSelection);
    if (preset.delegationTargets.length > 0) {
      defaults.delegationTargets = preset.delegationTargets.map(ref => ({ providerId: ref.providerId, agentId: ref.agentId }));
    }
  }
  return defaults;
}

export async function describeAgentDefinitionForm(
  request: PanelFormRequest, owner: AssistantOwner, credentials: AssistantCredentials,
): Promise<PanelFormDescription> {
  const { target, values: submittedValues, changedField } = request;
  const checkDraft = submittedValues !== undefined && changedField === null;
  let canEdit = true;
  let agentKind: string | undefined;
  let storedSkills: readonly RuntimeSkillSelection[] = [];
  let definitionRead: Promise<AssistantAgentDefinition> | undefined;
  if (target.kind === "object") {
    const { primaryKey } = target;
    if (target.objectType !== AGENT_DEFINITION || !z.string().uuid().safeParse(primaryKey).success)
      throw new HttpError(400, "Invalid agent definition target", "INVALID_REQUEST");
    const row = await readAgentDefinitionRow(primaryKey, owner);
    await requireAgent(row, "VIEW", credentials);
    canEdit = await agentAllowed(row, "EDIT", credentials);
    agentKind = row.kind;
    storedSkills = row.skills;
    definitionRead = readStoredAgentDefinition(primaryKey, owner, credentials);
  } else {
    await requireAgentCreation(credentials);
  }
  // The form uses the caller's capability. The user picker resolves the selected member separately.
  const [definition, openOptions, skillView, publicationOptions, builtInSkills, engineCatalog] = await Promise.all([
    definitionRead,
    checkDraft ? undefined : readExecutionOptions(credentials, null),
    target.kind === "object" ? readAssistantSkillView(owner.domainId, credentials, undefined, agentKind) : undefined,
    target.kind === "draft" ? readFirstPublicationOptions(credentials) : undefined,
    agentKind && isSystemAgentKind(agentKind) ? systemAgentBuiltInSkills(agentKind, credentials.locale) : Promise.resolve([]),
    readEngineCatalog(owner.domainId),
  ]);
  const current = definition ? storedFormValues(definition) : initialValues;

  let values: PanelFormValues = submittedValues ?? (definition
    ? { ...current, skills: projectAgentDefinitionSkills(definition, skillView!).skills }
    : { ...current, publicationAccess: { kind: "self" } });
  let errors: FormFieldError[] = [];
  if (checkDraft) {
    try {
      // Preserve skill selections the draft did not submit. The reader sees only their visible projection below.
      const input = parseDraft(target, current, submittedValues, credentials.locale);
      const systemKind = agentKind !== undefined && isSystemAgentKind(agentKind) ? agentKind : undefined;
      const checked = await checkedDefinition(
        input,
        owner,
        credentials,
        current.executionUserId,
        systemKind ? storedSkills : current.skills,
        skillView && { credentials, view: skillView },
        current.delegationTargets,
        systemKind ? { kind: systemKind, currentSystemPrompt: current.systemPrompt, builtInSkills } : undefined,
        target.kind === "object" ? current.engine : undefined,
        engineCatalog,
      );
      values = { ...input, ...checked };
      if (systemKind && checked.skills !== undefined) {
        values.skills = mergeSystemAgentSkills(builtInSkills, checked.skills);
      }
      if (definition && input.skills === undefined) {
        values.skills = projectAgentDefinitionSkills(definition, skillView!).skills;
      }
    } catch (error) {
      if (!(error instanceof AgentDefinitionFieldError)) throw error;
      errors = error.errors;
    }
  }
  const [{ canSetExecutionUser }, modelChoices, knowledgeSpaceOptions] = await Promise.all([
    openOptions ?? readExecutionOptions(credentials, null),
    readModelChoices(owner, credentials, values.modelSelection),
    readKnowledgeSpaceOptions(owner, credentials),
  ]);
  return presentAgentDefinitionForm(target, values, errors, canEdit, canSetExecutionUser, engineCatalog, modelChoices, knowledgeSpaceOptions, credentials.locale, agentKind, skillView, publicationOptions);
}

export const agentFormExecutionFactsSchema = z.object({
  canSetExecutionUser: z.boolean(),
  modelChoices: modelChoicesSchema,
  knowledgeSpaceOptions: knowledgeSpaceOptionsSchema,
  firstPublicationOptions: firstPublicationOptionsSchema.optional(),
  systemPrompt: z.string().optional(),
  executionError: z.string().optional(),
  modelAllowed: z.unknown(),
  reasoningAllowed: z.unknown(),
});
type AgentFormExecutionFacts = z.infer<typeof agentFormExecutionFactsSchema>;

interface PreparedAgentDefinitionForm {
  /** The owner call's parameters: the selection the form shows, for its model choices, and a draft's checks. */
  parameters: {
    modelSelection: unknown;
    validation?: { oldExecutionUserId: string | null; executionUserId: string | null; modelSelection: ModelSelection };
  };
  present(facts: AgentFormExecutionFacts & { editable: boolean }): PanelFormDescription | Promise<PanelFormDescription>;
}

export function prepareAgentDefinitionFormFromFacts(
  request: PanelFormRequest, definition: AssistantAgentDefinition | undefined,
  owner: AssistantOwner, credentials: AssistantCredentials, agentKind?: string,
  storedExtraSkills?: readonly RuntimeSkillSelection[],
): PreparedAgentDefinitionForm {
  const { target, values: submitted, changedField } = request;
  const current = definition ? storedFormValues(definition) : initialValues;
  const render = async (
    facts: AgentFormExecutionFacts & { editable: boolean },
    values: PanelFormValues,
    errors: FormFieldError[] = [],
    skillView?: AssistantSkillView,
    catalog?: RuntimeEngineCatalog,
  ) => {
    const [resolvedSkillView, engineCatalog] = await Promise.all([
      skillView ?? (agentKind === "regular"
        ? readAssistantSkillView(owner.domainId, credentials, undefined, agentKind)
        : undefined),
      catalog ?? readEngineCatalog(owner.domainId),
    ]);
    return presentAgentDefinitionForm(
      target, values, errors, facts.editable, facts.canSetExecutionUser, engineCatalog, facts.modelChoices, facts.knowledgeSpaceOptions,
      credentials.locale, agentKind, resolvedSkillView, facts.firstPublicationOptions);
  };
  const shown = { modelSelection: submitted?.modelSelection ?? current.modelSelection };

  if (submitted === undefined) {
    if (!definition) {
      return {
        parameters: shown,
        present: facts => render(facts, { ...current, publicationAccess: { kind: "self" } }),
      };
    }
    return {
      parameters: shown,
      async present(facts) {
        const [view, engineCatalog] = await Promise.all([
          readAssistantSkillView(owner.domainId, credentials, undefined, agentKind),
          readEngineCatalog(owner.domainId),
        ]);
        const prompt = facts.systemPrompt ?? current.systemPrompt;
        return render(
          facts,
          { ...current, systemPrompt: prompt, skills: projectAgentDefinitionSkills(definition, view).skills },
          [],
          view,
          engineCatalog,
        );
      },
    };
  }
  if (changedField !== null) {
    return {
      parameters: shown,
      present: facts => render(
        facts,
        facts.systemPrompt !== undefined && (submitted.systemPrompt === undefined || submitted.systemPrompt === "")
          ? { ...submitted, systemPrompt: facts.systemPrompt }
          : submitted,
      ),
    };
  }

  let input;
  try {
    input = parseDraft(target, current, submitted, credentials.locale);
  } catch (error) {
    if (!(error instanceof AgentDefinitionFieldError)) throw error;
    return { parameters: shown, present: facts => render(facts, submitted, error.errors) };
  }
  const executionUserId = input.executionUserId === undefined ? current.executionUserId : input.executionUserId;
  const { modelSelection } = input;
  return {
    parameters: { ...shown, validation: { oldExecutionUserId: current.executionUserId, executionUserId, modelSelection } },
    async present(facts) {
      const engineCatalog = await readEngineCatalog(owner.domainId);
      const oldEngine = target.kind === "object" ? current.engine : undefined;
      if (!isEngineSelectionAllowed(engineCatalog, input.engine, oldEngine))
        return render(facts, submitted, [{
          field: "/engine", code: "target_unavailable", message: unavailableEngineMessage,
        }], undefined, engineCatalog);
      if (facts.executionError !== undefined)
        return render(facts, submitted, [{ field: "/executionUserId", code: "invalid_option", message: facts.executionError }], undefined, engineCatalog);
      if (checksModelSelection(modelSelection) && !z.boolean().parse(facts.modelAllowed))
        return render(facts, submitted, [{
          field: "/modelSelection", code: "target_unavailable", message: unavailableChatModelMessage,
        }], undefined, engineCatalog);
      if (checksModelSelection(modelSelection) && !z.boolean().parse(facts.reasoningAllowed))
        return render(facts, submitted, [{
          field: "/modelSelection", code: "invalid_option",
          message: tForLocale(credentials.locale, modelSelection.modelId === null
            ? "panels.modelSettings.usage.followLevelUnavailable" : "panels.modelSettings.usage.reasoningUnavailable"),
        }], undefined, engineCatalog);
      try {
        const isSystem = agentKind !== undefined && isSystemAgentKind(agentKind);
        const builtInSkills = isSystem ? await systemAgentBuiltInSkills(agentKind, credentials.locale) : [];
        let skillsToCheck = input.skills;
        if (isSystem) {
          const resolvedSubmittedSkills = input.skills === undefined
            ? undefined
            : resolveAssistantSkillReferences(input.skills, owner.domainId);
          const { extraSkills } = enforceSystemAgentUpdateLocks(agentKind, {
            enabled: input.enabled,
            systemPrompt: input.systemPrompt,
            currentSystemPrompt: facts.systemPrompt ?? current.systemPrompt,
            skills: resolvedSubmittedSkills,
            builtInSkills,
          }, credentials.locale);
          skillsToCheck = extraSkills;
        }
        await checkedDelegationTargets(input.delegationTargets, current.delegationTargets, owner, credentials);
        const skills = await checkedAgentDefinitionSkills(
          skillsToCheck, owner, credentials, isSystem ? (storedExtraSkills ?? []) : current.skills, undefined, agentKind,
        );
        const values = { ...input, ...skills, executionUserId };
        if (isSystem && skills.skills !== undefined) {
          values.skills = mergeSystemAgentSkills(builtInSkills, skills.skills);
        }
        let skillView: AssistantSkillView | undefined;
        if (definition && input.skills === undefined) {
          skillView = await readAssistantSkillView(owner.domainId, credentials, undefined, agentKind);
          values.skills = projectAgentDefinitionSkills(definition, skillView).skills;
        }
        return render(facts, values, [], skillView, engineCatalog);
      } catch (error) {
        if (!(error instanceof AgentDefinitionFieldError)) throw error;
        return render(facts, submitted, error.errors, undefined, engineCatalog);
      }
    },
  };
}

function parseDraft(target: PanelFormRequest["target"], current: CurrentValues, submitted: PanelFormValues, locale?: string) {
  const { skills: _skills, ...stored } = current;
  return target.kind === "object"
    ? parseAgentDefinitionUpdateForm({ ...stored, ...submitted }, locale)
    : parseAgentDefinitionForm(submitted, locale);
}

function storedFormValues({ id: _id, sortOrder: _sortOrder, applicationId: _applicationId, ...values }: AssistantAgentDefinition): CurrentValues {
  return values;
}

function engineFieldChoices(catalog: RuntimeEngineCatalog, selectedEngine: unknown, locale?: string) {
  const options = catalog.engines.map(({ id, displayName }) => ({
    value: id,
    label: displayName,
    description: null,
    disabled: false,
    disabledReason: null as string | null,
  }));
  const unavailable = typeof selectedEngine === "string"
    && selectedEngine.length > 0
    && !isEngineInstalled(catalog, selectedEngine);
  if (unavailable) {
    options.push({
      value: selectedEngine,
      label: selectedEngine,
      description: null,
      disabled: true,
      disabledReason: unavailableEngineMessage,
    });
  }
  const defaultDisplayName = catalog.engines.find(({ id }) => id === catalog.defaultEngine)?.displayName;
  const placeholder = defaultDisplayName
    ? tForLocale(locale, "panels.agentForm.engineFollowDefaultNamed", { name: defaultDisplayName })
    : tForLocale(locale, "panels.agentForm.engineFollowDefault");
  return { options, placeholder, ...(unavailable && { warning: unavailableEngineMessage }) };
}

function presentAgentDefinitionForm(
  target: PanelFormRequest["target"], values: PanelFormValues, errors: FormFieldError[],
  canEdit: boolean, canSetExecutionUser: boolean, engineCatalog: RuntimeEngineCatalog, modelChoices: ModelChoices,
  knowledgeSpaceOptions: KnowledgeSpaceOptions, locale?: string,
  agentKind?: string, skillView?: AssistantSkillView, publicationOptions?: FirstPublicationOptions,
): PanelFormDescription {
  const engineChoices = engineFieldChoices(engineCatalog, values.engine, locale);
  const text = (key: string) => tForLocale(locale, `panels.agentForm.${key}`);
  const helped = new Set(fields.filter((field) => "help" in field).map(({ key }) => key));
  const suggested = new Set(fields.filter((field) => "placeholder" in field).map(({ key }) => key));
  const defaults = fieldDefaults(agentKind, locale, skillView);
  const publicationFields: PanelFormField[] = [];
  if (target.kind === "draft" && publicationOptions) {
    const allowedKinds = publicationOptions.options.map(opt => opt.kind);
    publicationFields.push({
      path: "/publicationAccess/kind",
      label: publicationOptions.fieldLabel,
      help: publicationOptions.fieldHelp,
      section: "basics",
      required: false,
      readOnly: false,
      refreshOnChange: publicationOptions.canSelectPolicy,
      defaultValue: publicationOptions.defaultKind,
      valueSchema: { type: "string", enum: allowedKinds },
      control: {
        kind: "select",
        options: publicationOptions.options.map(opt => ({
          value: opt.kind,
          label: opt.label,
          description: opt.description ?? null,
          disabled: opt.disabled,
          disabledReason: opt.disabledReason ?? null,
        })),
      },
    });
    const selectedAccess = values.publicationAccess && typeof values.publicationAccess === "object"
      ? (values.publicationAccess as { kind?: unknown })
      : null;
    if (publicationOptions.canSelectPolicy && selectedAccess?.kind === "policy") {
      publicationFields.push({
        path: "/publicationAccess/policyId",
        label: publicationOptions.policyFieldLabel,
        ...(publicationOptions.policies.length === 0 ? { help: publicationOptions.noPoliciesHelp } : {}),
        section: "basics",
        required: true,
        readOnly: false,
        valueSchema: { type: "string", minLength: 1 },
        control: {
          kind: "select",
          options: publicationOptions.policies.map(policy => ({
            value: policy.id,
            label: policy.name || policy.id,
            description: null,
            disabled: false,
            disabledReason: null,
          })),
        },
      });
    }
  }
  return {
    values,
    errors,
    sections: SECTIONS.map((key) => ({
      key, title: text(`sections.${key}`), ...(SECTION_HINTS.has(key) ? { hint: text(`sections.${key}Hint`) } : {}),
    })),
    fields: [...fieldSchemas.map(({ key, ...field }) => {
      const lock = agentKind ? systemAgentFieldLock(agentKind, key, locale) : undefined;
      const readOnly = !canEdit || Boolean(lock) || (key === "executionUserId" && !canSetExecutionUser);
      const readOnlyReason = !canEdit
        ? agentDefinitionOperationText(locale, "panels.agentForm.editReadOnly")
        : lock
          ? lock.readOnlyReason
          : key === "executionUserId" && !canSetExecutionUser
            ? text("executionReadOnly")
            : undefined;
      const defaultValue = defaults[key];
      return {
        ...field,
        ...(defaultValue !== undefined ? { defaultValue } : {}),
        ...(suggested.has(key) && field.control.kind === "text" ? { control: { ...field.control, placeholder: text(`placeholder.${key}`) } } : {}),
        ...(key === "engine" && field.control.kind === "select" ? {
          control: { ...field.control, clearable: true, placeholder: engineChoices.placeholder, options: engineChoices.options },
          ...(engineChoices.warning && { warning: engineChoices.warning }),
        } : {}),
        ...(key === "modelSelection" && field.control.kind === "select" ? {
          refreshOnChange: true,
          control: { ...field.control, options: modelChoices.options },
          ...(modelChoices.warning && { warning: modelChoices.warning }),
        } : {}),
        ...(key === "knowledgeSpaceIds" && field.control.kind === "select" ? {
          control: { ...field.control, options: knowledgeSpaceOptions },
        } : {}),
        label: text(key), readOnly,
        ...(readOnlyReason !== undefined && { readOnlyReason }),
        ...(helped.has(key) ? { help: text(`help.${key}`) } : {}),
      };
    }), ...publicationFields],
    save: agentDefinitionSave(target),
  };
}

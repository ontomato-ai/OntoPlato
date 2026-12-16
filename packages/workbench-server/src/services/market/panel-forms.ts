import { z } from "zod";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelFormOption } from "@ontomato/contracts/form-fields";
import {
  MARKET_OPERATIONS, marketApplicationExportRequestSchema, marketArtifactSchema, marketCatalogCoordinateSchema,
  marketCatalogPlanRequestSchema, marketIdSchema, marketInputTargetSchema, marketScopeKindSchema, marketSourceLevelSchema,
  type MarketApplyRequest, type MarketApplySourceRequest, type MarketCatalogCoordinate, type MarketCatalogPlanRequestBody,
  type MarketChoices, type MarketExportPreview, type MarketPlanStep, type MarketScope,
} from "@ontomato/contracts/market";
import type { FirstPublicationOptions } from "@ontomato/contracts/object-publication";
import type { PanelFormDescription, PanelFormField } from "@ontomato/contracts/panel-projection";
import { panelFilesInputSchema, panelUploadPointer } from "@ontomato/contracts/panel-upload";
import type { MarketCatalogPlanResult } from "./catalog";
import type { MarketIndex, MarketIndexEntry, MarketSource } from "./manifest";
import { marketText } from "./text";

const rootSchema = marketArtifactSchema.nullish();
const policyIdSchema = z.string().min(1).nullish();
const audienceSchema = z.enum(["self", "domain", "policy"]).nullish();
const booleanFlagSchema = z.union([z.boolean(), z.enum(["true", "false"])]).nullish();
const choicePrefix = "input/";
const pinPrefix = "pin/";
const choiceKey = (id: string, input: string) => `${choicePrefix}${encodeURIComponent(id)}/${encodeURIComponent(input)}`;
const pinKey = (id: string) => `${pinPrefix}${encodeURIComponent(id)}`;

export function parseFlag(value: unknown, fallback = false): boolean {
  if (typeof value === "boolean") return value;
  if (value === "true") return true;
  if (value === "false") return false;
  return fallback;
}

export function marketDraftPins(values: RuntimeJsonObject): Record<string, string> {
  const pins: Record<string, string> = {};
  for (const [name, value] of Object.entries(values)) {
    if (!name.startsWith(pinPrefix) || typeof value !== "string" || !value.trim()) continue;
    const id = decodeURIComponent(name.slice(pinPrefix.length));
    if (marketIdSchema.safeParse(id).success) pins[id] = value.trim();
  }
  return pins;
}

export const marketApplyDraftSchema = z.object({
  packages: panelFilesInputSchema,
  root: marketArtifactSchema,
  instanceId: z.string().uuid().nullish(),
  audience: audienceSchema,
  policyId: policyIdSchema,
}).catchall(marketInputTargetSchema.nullable()).superRefine((input, context) => {
  if (!input.instanceId && input.audience === "policy" && !input.policyId)
    context.addIssue({ code: "custom", path: ["policyId"], message: "Choose a policy" });
});

export const marketApplySourceDraftSchema = z.object({
  source: marketSourceLevelSchema,
  id: marketIdSchema,
  version: z.string().min(1),
  instanceId: z.string().uuid().nullish(),
  coordinates: z.array(marketCatalogCoordinateSchema).min(1),
  showArchived: booleanFlagSchema,
  includeOptional: booleanFlagSchema,
  audience: audienceSchema,
  policyId: policyIdSchema,
}).catchall(z.union([marketInputTargetSchema.nullable(), z.string()])).superRefine((input, context) => {
  if (!input.instanceId && input.audience === "policy" && !input.policyId)
    context.addIssue({ code: "custom", path: ["policyId"], message: "Choose a policy" });
});

export function marketSourceDraftRequest(values: RuntimeJsonObject): MarketApplySourceRequest {
  const parsed = marketApplySourceDraftSchema.parse(values);
  const base = marketDraftRequest(values, { id: parsed.id, version: parsed.version }, parsed.instanceId ?? undefined);
  return base.operation === "upgrade"
    ? { ...base, source: parsed.source, coordinates: parsed.coordinates }
    : { ...base, source: parsed.source, coordinates: parsed.coordinates };
}

export function marketCatalogPlanRequestFromDraft(values: RuntimeJsonObject): MarketCatalogPlanRequestBody {
  const pins = marketDraftPins(values);
  return marketCatalogPlanRequestSchema.parse({
    source: values.source,
    id: values.id,
    version: values.version,
    platformVersion: typeof values.platformVersion === "string" ? values.platformVersion.trim() : values.platformVersion,
    scope: values.scope,
    ...(Object.keys(pins).length > 0 && { versions: pins }),
    includeOptional: parseFlag(values.includeOptional, false),
  });
}

export function marketDraftChoices(values: RuntimeJsonObject): NonNullable<MarketApplyRequest["choices"]> {
  const choices: Record<string, MarketChoices> = {};
  for (const [name, value] of Object.entries(values)) {
    if (!name.startsWith(choicePrefix)) continue;
    const [id, key] = name.slice(choicePrefix.length).split("/").map(decodeURIComponent);
    if (!id || !key) continue;
    const group = choices[id] ??= { inputs: {} };
    group.inputs![key] = marketInputTargetSchema.nullable().parse(value);
  }
  return choices;
}

export function marketDraftRequest(values: RuntimeJsonObject, artifact: MarketApplyRequest["artifact"],
  instanceId: string | undefined): MarketApplyRequest {
  const choices = marketDraftChoices(values);
  if (instanceId) return { operation: "upgrade", instanceId, artifact, choices };
  const audience = audienceSchema.parse(values.audience);
  const policyId = policyIdSchema.parse(values.policyId);
  const publicationAccess = audience === "policy" ? policyId ? { kind: audience, policyId } as const : undefined
    : audience ? { kind: audience } as const : undefined;
  if (publicationAccess) (choices[artifact.id] ??= {}).publicationAccess = publicationAccess;
  return { operation: "install", artifact, choices };
}

export function selectedMarketRoot(roots: readonly MarketApplyRequest["artifact"][], raw: RuntimeJsonValue | undefined) {
  const requested = rootSchema.parse(raw);
  const selected = roots.length === 1 ? roots[0] : roots.find(root => root.id === requested?.id && root.version === requested.version);
  return selected && { id: selected.id, version: selected.version };
}

function option(value: PanelFormOption["value"], label: string, disabledReason?: string,
  description?: string | null): PanelFormOption {
  return { value, label, description: description ?? null, disabled: disabledReason !== undefined,
    disabledReason: disabledReason ?? null };
}

function select(path: string, label: string, options: PanelFormOption[], config: Partial<PanelFormField> = {}): PanelFormField {
  return { path, label, control: { kind: "select", options, clearable: config.required === false },
    required: true, readOnly: false, valueSchema: {}, ...config };
}

function hidden(path: string): PanelFormField {
  return { path, label: path, control: { kind: "hidden" }, required: false, readOnly: false, valueSchema: {} };
}

function text(path: string, label: string, multiline = false, config: Partial<PanelFormField> = {}): PanelFormField {
  return { path, label, control: { kind: "text", multiline }, required: true, readOnly: false, valueSchema: { type: "string" }, ...config };
}

function form(operation: string, fields: PanelFormField[], values: RuntimeJsonObject,
  sections: NonNullable<PanelFormDescription["sections"]>, errors: PanelFormDescription["errors"] = []): PanelFormDescription {
  const isWrite = operation === MARKET_OPERATIONS.apply || operation === MARKET_OPERATIONS.applySource;
  const path = isWrite ? "/api/panel-operations/intents" : "/api/panel-operations/read";
  return { submitOn: "manual", fields, sections, values, errors,
    save: { operation, method: "POST", path, bodySchema: { type: "object" } } };
}

function appendPlanAndAudienceFields({
  incoming, plan, publication, problem, locale, fields, values, sections, errors,
}: {
  incoming: RuntimeJsonObject;
  plan: readonly MarketPlanStep[];
  publication?: FirstPublicationOptions;
  problem?: string;
  locale?: string;
  fields: PanelFormField[];
  values: RuntimeJsonObject;
  sections: NonNullable<PanelFormDescription["sections"]>;
  errors: PanelFormDescription["errors"];
}) {
  for (const step of plan) {
    const section = step.artifact.id;
    const planned = step.inputs.flatMap(input => input.planned
      ? [`${input.title}: ${input.planned.id}@${input.planned.version}`] : []);
    sections.push({ key: section, title: `${step.title} · ${step.artifact.version}`,
      hint: [step.description, ...planned, ...step.issues.map(issue => issue.message),
        ...step.impacts.map(impact => impact.message)].filter(Boolean).join("\n") });
    const { inputs } = step;
    for (const input of inputs) {
      const key = choiceKey(section, input.key);
      const path = panelUploadPointer([key]);
      const choices = input.candidates.map(candidate =>
        option(candidate.target, candidate.label, candidate.unavailable, candidate.version));
      const help = input.disableWhenMissing?.length
        ? marketText(locale, "leaveEmpty", { points: input.disableWhenMissing.join(", ") }) : undefined;
      fields.push(select(path, input.title, choices, {
        section, required: input.required && !input.planned, ...(help && { help }),
        refreshOnChange: inputs.some(other => other.dependsOn?.includes(input.key)),
        readOnly: !!input.planned,
        ...(input.planned && { readOnlyReason: marketText(locale, "plannedInput") }),
      }));
      if (input.selected) values[key] = input.selected;
      else if (Object.hasOwn(incoming, key) && !input.planned) values[key] = null;
      for (const issue of step.issues.filter(issue => issue.input === input.key && values[key] !== undefined))
        errors.push({ field: path, code: issue.code === "MARKET_INPUT_REQUIRED" ? "required" : "target_unavailable", message: issue.message });
    }
  }
  if (publication) {
    const { options, policies, defaultKind, fieldLabel, fieldHelp, policyFieldLabel } = publication;
    const audience = audienceSchema.parse(incoming.audience) ?? defaultKind;
    values.audience = audience;
    fields.push(select("/audience", fieldLabel, options.map(item => option(item.kind, item.label,
      item.disabled ? item.disabledReason ?? publication.noPoliciesHelp : undefined, item.description)),
    { help: fieldHelp, refreshOnChange: true }));
    if (audience === "policy") {
      values.policyId = policyIdSchema.parse(incoming.policyId) ?? null;
      fields.push(select("/policyId", policyFieldLabel, policies.map(policy => option(policy.id, policy.name))));
    }
  }
  if (problem) sections.unshift({ key: "preflight", title: marketText(locale, "preflight"), hint: problem });
}

type PrepareForm = {
  references: z.infer<typeof panelFilesInputSchema>;
  instanceId?: string;
  incoming: RuntimeJsonObject;
  selected?: MarketApplyRequest["artifact"];
  roots: readonly (MarketApplyRequest["artifact"] & { title: string; description: string })[];
  plan: readonly MarketPlanStep[];
  publication?: FirstPublicationOptions;
  problem?: string;
  locale?: string;
};

export function describeMarketPrepare({ references, instanceId, incoming, selected, roots, plan,
  publication, problem, locale }: PrepareForm): PanelFormDescription {
  const values: RuntimeJsonObject = { packages: references, instanceId: instanceId ?? null, root: selected ? { id: selected.id, version: selected.version } : null };
  const fields: PanelFormField[] = [hidden("/packages"), hidden("/instanceId")];
  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];
  if (roots.length > 1) {
    fields.push(select("/root", marketText(locale, "rootPackage"), roots.map(({ id, version, title, description }) =>
      option({ id, version }, `${title} · ${version}`, undefined, description)), { refreshOnChange: true }));
  } else {
    fields.push(hidden("/root"));
  }
  appendPlanAndAudienceFields({ incoming, plan, publication, problem, locale, fields, values, sections, errors });
  return form(MARKET_OPERATIONS.apply, fields, values, sections, errors);
}

function versionOptions(entry: MarketIndexEntry, includeArchived: boolean, locale?: string): PanelFormOption[] {
  const releases = includeArchived ? entry.versions : entry.versions.filter(item => !item.archived);
  const shown = releases.length ? releases : entry.versions;
  return shown.map(release => option(
    release.version,
    release.archived ? `${release.version} (${marketText(locale, "archived")})` : release.version,
    undefined,
    release.platformRange,
  ));
}

function yesNoOptions(locale?: string): PanelFormOption[] {
  return [option("false", marketText(locale, "no")), option("true", marketText(locale, "yes"))];
}

export function describeMarketSourcePrepare({
  source, entry, selectedVersion, showArchived, includeOptional, hasOptionalDeps, coordinates, instanceId,
  incoming, plan, publication, problem, locale,
}: {
  source: MarketSource;
  entry: MarketIndexEntry;
  selectedVersion: string;
  showArchived: boolean;
  includeOptional: boolean;
  hasOptionalDeps: boolean;
  coordinates: readonly MarketCatalogCoordinate[];
  instanceId?: string;
  incoming: RuntimeJsonObject;
  plan: readonly MarketPlanStep[];
  publication?: FirstPublicationOptions;
  problem?: string;
  locale?: string;
}): PanelFormDescription {
  const values: RuntimeJsonObject = {
    source, id: entry.id, version: selectedVersion, instanceId: instanceId ?? null,
    coordinates: coordinates.map(({ source: coordSource, id, version }) => ({ source: coordSource, id, version })),
  };
  const fields: PanelFormField[] = [hidden("/source"), hidden("/id"), hidden("/instanceId"), hidden("/coordinates")];
  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];
  const hasArchived = entry.versions.some(item => item.archived);
  if (hasArchived) {
    values.showArchived = showArchived ? "true" : "false";
    fields.push(select("/showArchived", marketText(locale, "showArchived"), yesNoOptions(locale), { refreshOnChange: true }));
  }
  fields.push(select("/version", marketText(locale, "version"), versionOptions(entry, showArchived, locale), { refreshOnChange: true }));
  if (hasOptionalDeps) {
    values.includeOptional = includeOptional ? "true" : "false";
    fields.push(select("/includeOptional", marketText(locale, "includeOptional"), yesNoOptions(locale), { refreshOnChange: true }));
  }
  appendPlanAndAudienceFields({ incoming, plan, publication, problem, locale, fields, values, sections, errors });
  return form(MARKET_OPERATIONS.applySource, fields, values, sections, errors);
}

export function describeMarketCatalogPlan({
  source, entry, indexes, selectedVersion, platformVersion, scope, showArchived, includeOptional, pins,
  plan, problem, locale,
}: {
  source: MarketSource;
  entry: MarketIndexEntry;
  indexes: readonly MarketIndex[];
  selectedVersion: string;
  platformVersion: string;
  scope: MarketScope["kind"];
  showArchived: boolean;
  includeOptional: boolean;
  pins: Readonly<Record<string, string>>;
  plan?: MarketCatalogPlanResult;
  problem?: string;
  locale?: string;
}): PanelFormDescription {
  const values: RuntimeJsonObject = {
    source, id: entry.id, version: selectedVersion, platformVersion, scope,
    showArchived: showArchived ? "true" : "false",
    includeOptional: includeOptional ? "true" : "false",
  };
  const fields: PanelFormField[] = [
    hidden("/source"),
    hidden("/id"),
    select("/version", marketText(locale, "version"), versionOptions(entry, showArchived, locale), { refreshOnChange: true }),
    { ...text("/platformVersion", marketText(locale, "targetPlatformVersion")), refreshOnChange: true },
    select("/scope", marketText(locale, "targetScope"), marketScopeKindSchema.options.map(kind =>
      option(kind, marketText(locale, kind))), { refreshOnChange: true }),
  ];
  if (entry.versions.some(item => item.archived) || showArchived) {
    fields.push(select("/showArchived", marketText(locale, "showArchived"), yesNoOptions(locale), { refreshOnChange: true }));
  }
  const hasOptionalDeps = entry.versions.some(item => item.inputs.some(input => input.type === "package" && !input.required))
    || (plan?.steps.some(step => {
      const found = indexes.find(idx => idx.source === step.source)?.entries.find(item => item.id === step.id)
        ?.versions.find(rel => rel.version === step.version);
      return found?.inputs.some(input => input.type === "package" && !input.required) ?? false;
    }) ?? false);
  if (hasOptionalDeps || includeOptional) {
    fields.push(select("/includeOptional", marketText(locale, "includeOptional"), yesNoOptions(locale), { refreshOnChange: true }));
  }

  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];

  if (plan) {
    for (const step of plan.steps) {
      if (step.id !== entry.id) {
        const depEntry = indexes.find(idx => idx.source === step.source)?.entries.find(item => item.id === step.id);
        if (depEntry && (depEntry.versions.length > 1 || pins[step.id])) {
          const key = pinKey(step.id);
          values[key] = pins[step.id] ?? step.version;
          fields.push(select(panelUploadPointer([key]), marketText(locale, "pinVersion", { id: step.id }),
            versionOptions(depEntry, showArchived, locale), { refreshOnChange: true, required: false }));
        }
      }
      const role = marketText(locale, step.scope === "deployment" ? "roleSuperAdmin" : "roleDomainAdmin");
      const scopeLabel = marketText(locale, step.scope);
      const lines = [
        marketText(locale, "planStepHint", { scope: scopeLabel, role, platformRange: step.platformRange }),
        ...(step.crossScope ? [marketText(locale, "prerequisiteScope", { scope: scopeLabel, role })] : []),
        ...(step.requires.length ? [marketText(locale, "dependenciesLabel", {
          dependencies: step.requires.map(req => `${req.id} (${req.versionRange})`).join(", "),
        })] : []),
        ...(step.siteInputs.length ? [marketText(locale, "siteInputsLabel", {
          inputs: step.siteInputs.map(input => `${input.title} [${marketText(locale, input.required ? "required" : "optional")}]`).join(", "),
        })] : []),
        ...(step.installUnavailableReason ? [step.installUnavailableReason] : []),
      ];
      sections.push({
        key: `step:${step.id}`,
        title: `${step.title} · ${step.version} (${marketText(locale, step.source)})`,
        hint: lines.join("\n"),
      });
    }
    if (plan.tooManyFiles) {
      const crossHint = plan.crossScopeSteps.length
        ? ` ${marketText(locale, "bundleCrossScopeHint", {
          packages: plan.crossScopeSteps.map(step => `${step.id}@${step.version} (${marketText(locale, step.scope)})`).join(", "),
        })}`
        : "";
      const message = `${marketText(locale, "bundleTooManyFiles", {
        count: String(plan.steps.length), max: String(plan.maxFiles),
      })}${crossHint}`;
      sections.unshift({ key: "plan-limit", title: marketText(locale, "planSummary"), hint: message });
      errors.push({ field: "/version", code: "invalid_option", message });
    }
  }
  if (problem) {
    sections.unshift({ key: "plan-problem", title: marketText(locale, "planSummary"), hint: problem });
    errors.push({ field: "/platformVersion", code: "target_unavailable", message: problem });
  }
  return form(MARKET_OPERATIONS.downloadBundle, fields, values, sections, errors);
}

export function describeMarketExport(preview: MarketExportPreview, incoming: RuntimeJsonObject | undefined, locale?: string): PanelFormDescription {
  const values: RuntimeJsonObject = { ...(incoming ?? preview.defaults) };
  const word = (key: string) => marketText(locale, key);
  const fields: PanelFormField[] = [
    text("/id", word("packageId"), false, { help: word("packageIdHelp") }),
    text("/version", word("version")),
    text("/platformRange", word("platformRange")),
    text("/maintainerName", word("maintainer")),
    text("/maintainerContact", word("maintainerContact")),
    text("/title", word("title"), false, { advanced: true }),
    text("/description", word("description"), true, { advanced: true }),
    select("/sourceLevel", word("sourceLevel"), [option("public", word("public")), option("private", word("private"))], {
      advanced: true,
      help: word("sourceLevelHelp"),
    }),
  ];
  const sections = preview.slots.map(slot => {
    const section = `input:${slot.key}`;
    const choices = slot.disableableUsePoints;
    const locked = slot.usePoints.some(point => !choices.includes(point));
    const reason = locked ? word("lockedInput") : undefined;
    const key = choiceKey("export", slot.key);
    const optional = !locked && values[key] === "optional";
    values[key] = optional ? "optional" : "required";
    fields.push(select(panelUploadPointer([key]), slot.title,
      [option("required", word("required")), option("optional", word("optional"), reason)], {
        section, readOnly: locked, ...(reason && { readOnlyReason: reason }), refreshOnChange: true,
        ...(optional && { help: marketText(locale, "leaveEmpty", { points: choices.join(", ") }) }),
      }));
    return { key: section, title: slot.title, hint: slot.usePoints.join("\n") };
  });
  return form(MARKET_OPERATIONS.exportApplication, fields, values, sections);
}

export function marketExportRequest(values: RuntimeJsonObject) {
  const { id, version, platformRange, title, description, sourceLevel, maintainerName, maintainerContact } = values;
  const inputs = Object.fromEntries(Object.entries(values).filter(([key]) => key.startsWith(choiceKey("export", "")))
    .map(([key, value]) => {
      const slot = decodeURIComponent(key.slice(choiceKey("export", "").length));
      return [slot, { required: value !== "optional" }];
    }));
  return marketApplicationExportRequestSchema.parse({ id, version, platformRange, title, description, sourceLevel,
    maintainer: { name: maintainerName, contact: maintainerContact }, inputs });
}

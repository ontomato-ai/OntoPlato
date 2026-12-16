import { z } from "zod";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelFormOption } from "@ontomato/contracts/form-fields";
import {
  MARKET_OPERATIONS, marketApplicationExportRequestSchema, marketArtifactSchema, marketInputTargetSchema,
  type MarketApplyRequest, type MarketChoices, type MarketExportPreview, type MarketPlanStep,
} from "@ontomato/contracts/market";
import type { FirstPublicationOptions } from "@ontomato/contracts/object-publication";
import type { PanelFormDescription, PanelFormField } from "@ontomato/contracts/panel-projection";
import { panelFilesInputSchema, panelUploadPointer } from "@ontomato/contracts/panel-upload";
import { marketText } from "./text";

const rootSchema = marketArtifactSchema.nullish();
const policyIdSchema = z.string().min(1).nullish();
const audienceSchema = z.enum(["self", "domain", "policy"]).nullish();
const choicePrefix = "input/";
const choiceKey = (id: string, input: string) => `${choicePrefix}${encodeURIComponent(id)}/${encodeURIComponent(input)}`;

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

function text(path: string, label: string, multiline = false): PanelFormField {
  return { path, label, control: { kind: "text", multiline }, required: true, readOnly: false, valueSchema: { type: "string" } };
}

function form(operation: string, fields: PanelFormField[], values: RuntimeJsonObject,
  sections: NonNullable<PanelFormDescription["sections"]>, errors: PanelFormDescription["errors"] = []): PanelFormDescription {
  const path = operation === MARKET_OPERATIONS.apply ? "/api/panel-operations/intents" : "/api/panel-operations/read";
  return { submitOn: "manual", fields, sections, values, errors,
    save: { operation, method: "POST", path, bodySchema: { type: "object" } } };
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
  return form(MARKET_OPERATIONS.apply, fields, values, sections, errors);
}

export function describeMarketExport(preview: MarketExportPreview, incoming: RuntimeJsonObject | undefined, locale?: string): PanelFormDescription {
  const values: RuntimeJsonObject = { ...(incoming ?? preview.defaults) };
  const word = (key: string) => marketText(locale, key);
  const fields = [
    { ...text("/id", word("packageId")), help: word("packageIdHelp") },
    text("/version", word("version")), text("/platformRange", word("platformRange")),
    text("/title", word("title")), text("/description", word("description"), true),
    select("/sourceLevel", word("sourceLevel"), [option("public", word("public")), option("private", word("private"))]),
    text("/maintainerName", word("maintainer")), text("/maintainerContact", word("maintainerContact")),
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

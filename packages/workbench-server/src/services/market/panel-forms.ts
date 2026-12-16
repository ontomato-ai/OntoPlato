import { z } from "zod";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelFormOption } from "@ontomato/contracts/form-fields";
import {
  MARKET_OPERATIONS, marketAdoptableKindSchema, marketApplicationExportRequestSchema, marketArtifactSchema,
  marketCatalogCoordinateSchema, marketCatalogPlanRequestSchema, marketIdSchema, marketInputTargetSchema,
  marketSourceLevelSchema,
  type MarketAdoptableKind, type MarketAdoptPreflightResponse, type MarketApplyRequest,
  type MarketApplySourceRequest, type MarketCatalogCoordinate, type MarketCatalogPlanRequestBody,
  type MarketChoices, type MarketExportPreview, type MarketInstallation, type MarketPlanStep, type MarketScope,
} from "@ontomato/contracts/market";
import type { FirstPublicationOptions } from "@ontomato/contracts/object-publication";
import type { PanelFormDescription, PanelFormField } from "@ontomato/contracts/panel-projection";
import { panelFilesInputSchema, panelUploadPointer } from "@ontomato/contracts/panel-upload";
import type { MarketCatalogPlanResult, MarketUpgradeVersionCandidate } from "./catalog";
import type { MarketIndexEntry, MarketSource } from "./manifest";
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

export const marketApplySourceDraftSchema = z.object({
  source: marketSourceLevelSchema,
  id: marketIdSchema,
  version: z.string().min(1),
  instanceId: z.string().uuid().nullish(),
  coordinates: z.array(marketCatalogCoordinateSchema).min(1),
  audience: audienceSchema,
  policyId: policyIdSchema,
}).catchall(marketInputTargetSchema.nullable()).superRefine((input, context) => {
  if (!input.instanceId && input.audience === "policy" && !input.policyId)
    context.addIssue({ code: "custom", path: ["policyId"], message: "Choose a policy" });
});

export const marketAdoptDraftSchema = z.object({
  kind: marketAdoptableKindSchema,
  assetId: z.string().min(1),
  packages: panelFilesInputSchema,
}).strict();

export const marketAdoptSourceDraftSchema = z.object({
  kind: marketAdoptableKindSchema,
  assetId: z.string().min(1),
  coordinate: marketCatalogCoordinateSchema,
}).strict();

export function marketSourceDraftRequest(values: RuntimeJsonObject): MarketApplySourceRequest {
  const parsed = marketApplySourceDraftSchema.parse(values);
  const base = marketDraftRequest(values, { id: parsed.id, version: parsed.version }, parsed.instanceId ?? undefined);
  return base.operation === "upgrade"
    ? { ...base, source: parsed.source, coordinates: parsed.coordinates }
    : { ...base, source: parsed.source, coordinates: parsed.coordinates };
}

export function marketCatalogPlanRequestFromDraft(values: RuntimeJsonObject): MarketCatalogPlanRequestBody {
  return marketCatalogPlanRequestSchema.parse({
    source: values.source,
    id: values.id,
    version: values.version,
    platformVersion: typeof values.platformVersion === "string" ? values.platformVersion.trim() : values.platformVersion,
    scope: values.scope,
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
  const selected = roots.find(root => root.id === requested?.id && root.version === requested.version);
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
  const isWrite = operation === MARKET_OPERATIONS.apply
    || operation === MARKET_OPERATIONS.applySource
    || operation === MARKET_OPERATIONS.adopt
    || operation === MARKET_OPERATIONS.adoptSource;
  const path = isWrite ? "/api/panel-operations/intents" : "/api/panel-operations/read";
  return { submitOn: "manual", fields, sections, values, errors,
    save: { operation, method: "POST", path, bodySchema: { type: "object" } } };
}

function appendPlanAndAudienceFields({
  incoming, plan, publication, previousInputs, problem, locale, fields, values, sections, errors,
}: {
  incoming: RuntimeJsonObject;
  plan: readonly MarketPlanStep[];
  publication?: FirstPublicationOptions;
  previousInputs?: Readonly<Record<string, unknown>>;
  problem?: string;
  locale?: string;
  fields: PanelFormField[];
  values: RuntimeJsonObject;
  sections: NonNullable<PanelFormDescription["sections"]>;
  errors: PanelFormDescription["errors"];
}) {
  for (const step of plan) {
    const section = step.artifact.id;
    const { inputs } = step;
    let matchedCount = 0;
    for (const input of inputs) {
      const key = choiceKey(section, input.key);
      const path = panelUploadPointer([key]);
      const choices = input.candidates.map(candidate =>
        option(candidate.target, candidate.label, candidate.unavailable, candidate.version));
      const help = input.disableWhenMissing?.length
        ? marketText(locale, "leaveEmpty", { points: input.disableWhenMissing.join(", ") }) : undefined;
      const inputIssues = step.issues.filter(issue => issue.input === input.key);
      const hasIssue = inputIssues.length > 0;
      const isReusedFromPrevious = Boolean(previousInputs && Object.hasOwn(previousInputs, input.key));
      const isMatched = !hasIssue && (
        Boolean(input.planned)
        || (input.selected !== undefined && (input.type === "package" || isReusedFromPrevious))
      );
      if (isMatched) matchedCount += 1;
      // Keep required, ambiguous, and broken inputs prominent; tuck already-matched and clean optional inputs away.
      const advanced = isMatched || (!hasIssue && !input.required) ? true as const : undefined;
      fields.push(select(path, input.title, choices, {
        section, required: input.required && !input.planned, ...(help && { help }),
        refreshOnChange: inputs.some(other => other.dependsOn?.includes(input.key)),
        readOnly: !!input.planned,
        ...(input.planned && { readOnlyReason: marketText(locale, "plannedInput") }),
        ...(advanced && { advanced }),
      }));
      if (input.selected) values[key] = input.selected;
      else if (Object.hasOwn(incoming, key) && !input.planned) values[key] = null;
      for (const issue of inputIssues) {
        if (issue.code === "MARKET_INPUT_REQUIRED" && values[key] === undefined) continue;
        errors.push({
          field: path,
          code: issue.code === "MARKET_INPUT_REQUIRED" ? "required" : "target_unavailable",
          message: issue.message,
        });
      }
    }
    const planned = inputs.flatMap(input => input.planned
      ? [`${input.title}: ${input.planned.id}@${input.planned.version}`] : []);
    const matchedHint = matchedCount > 0
      ? [marketText(locale, "matchedInputsSummary", { count: String(matchedCount) })]
      : [];
    const generalIssues = step.issues.filter(issue => issue.input === undefined).map(issue => issue.message);
    const hint = [step.description, ...matchedHint, ...planned, ...generalIssues,
      ...step.impacts.map(impact => impact.message)].filter(Boolean).join("\n");
    sections.push({
      key: section,
      title: `${step.title} · ${step.artifact.version}`,
      ...(hint && { hint }),
    });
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
  showRootPicker?: boolean;
  plan: readonly MarketPlanStep[];
  publication?: FirstPublicationOptions;
  previousInputs?: Readonly<Record<string, unknown>>;
  problem?: string;
  locale?: string;
};

export function describeMarketPrepare({
  references, instanceId, incoming, selected, roots, showRootPicker = roots.length > 1, plan,
  publication, previousInputs, problem, locale,
}: PrepareForm): PanelFormDescription {
  const values: RuntimeJsonObject = {
    packages: references,
    instanceId: instanceId ?? null,
    root: selected ? { id: selected.id, version: selected.version } : null,
  };
  const fields: PanelFormField[] = [hidden("/packages"), hidden("/instanceId")];
  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];
  if (showRootPicker) {
    fields.push(select("/root", marketText(locale, "rootPackage"), roots.map(({ id, version, title, description }) =>
      option({ id, version }, `${title} · ${version}`, undefined, description)), { refreshOnChange: true }));
  } else {
    fields.push(hidden("/root"));
  }
  appendPlanAndAudienceFields({ incoming, plan, publication, previousInputs, problem, locale, fields, values, sections, errors });
  return form(MARKET_OPERATIONS.apply, fields, values, sections, errors);
}

export function describeMarketSourcePrepare({
  source, entry, selectedVersion, coordinates, incoming, plan, publication, problem, locale,
}: {
  source: MarketSource;
  entry: MarketIndexEntry;
  selectedVersion: string;
  coordinates: readonly MarketCatalogCoordinate[];
  incoming: RuntimeJsonObject;
  plan: readonly MarketPlanStep[];
  publication?: FirstPublicationOptions;
  problem?: string;
  locale?: string;
}): PanelFormDescription {
  const values: RuntimeJsonObject = {
    source, id: entry.id, version: selectedVersion, instanceId: null,
    coordinates: coordinates.map(({ source: coordSource, id, version }) => ({ source: coordSource, id, version })),
  };
  const fields: PanelFormField[] = [
    hidden("/source"), hidden("/id"), hidden("/version"), hidden("/instanceId"), hidden("/coordinates"),
  ];
  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];
  appendPlanAndAudienceFields({ incoming, plan, publication, problem, locale, fields, values, sections, errors });
  return form(MARKET_OPERATIONS.applySource, fields, values, sections, errors);
}

export function describeMarketUpgrade({
  installation, candidates, recommendedVersion, selected, coordinates, incoming, plan, problem, sourceErrors, locale,
}: {
  installation: MarketInstallation;
  candidates: readonly MarketUpgradeVersionCandidate[];
  recommendedVersion?: string;
  selected?: MarketUpgradeVersionCandidate;
  coordinates: readonly MarketCatalogCoordinate[];
  incoming: RuntimeJsonObject;
  plan: readonly MarketPlanStep[];
  problem?: string;
  sourceErrors?: readonly string[];
  locale?: string;
}): PanelFormDescription {
  const values: RuntimeJsonObject = {
    source: selected?.source ?? installation.sourceLevel,
    id: installation.id,
    version: selected?.release.version ?? "",
    instanceId: installation.instanceId,
    coordinates: coordinates.map(({ source: coordSource, id, version }) => ({ source: coordSource, id, version })),
  };
  const fields: PanelFormField[] = [hidden("/source"), hidden("/id"), hidden("/instanceId"), hidden("/coordinates")];
  const summaryLines = [
    recommendedVersion
      ? marketText(locale, "upgradeCurrentAndRecommended", { current: installation.version, recommended: recommendedVersion })
      : marketText(locale, "upgradeCurrentOnly", { current: installation.version }),
    ...(sourceErrors ?? []),
  ];
  const sections: NonNullable<PanelFormDescription["sections"]> = [{
    key: "upgrade-summary",
    title: installation.title ?? installation.id,
    hint: summaryLines.join("\n"),
  }];
  const errors: PanelFormDescription["errors"] = [];
  if (candidates.length > 0) {
    fields.push(select(
      "/version",
      marketText(locale, "upgradeTargetVersion"),
      candidates.map(({ source, release, compatible }) => option(
        release.version,
        `${release.version}${release.version === recommendedVersion ? ` (${marketText(locale, "recommended")})` : ""} · ${marketText(locale, source)}`,
        compatible === false ? marketText(locale, "upgradeVersionIncompatible", { range: release.platformRange }) : undefined,
        release.platformRange,
      )),
      { section: "upgrade-summary", refreshOnChange: true },
    ));
  } else {
    fields.push(hidden("/version"));
  }
  appendPlanAndAudienceFields({
    incoming, plan, previousInputs: installation.inputs, problem, locale, fields, values, sections, errors,
  });
  return form(MARKET_OPERATIONS.applySource, fields, values, sections, errors);
}

export function describeMarketCatalogPlan({
  source, entry, selectedVersion, platformVersion, scope, plan, problem, locale,
}: {
  source: MarketSource;
  entry: MarketIndexEntry;
  selectedVersion: string;
  platformVersion: string;
  scope: MarketScope["kind"];
  plan?: MarketCatalogPlanResult;
  problem?: string;
  locale?: string;
}): PanelFormDescription {
  const values: RuntimeJsonObject = {
    source, id: entry.id, version: selectedVersion, platformVersion, scope,
  };
  const fields: PanelFormField[] = [
    hidden("/source"),
    hidden("/id"),
    hidden("/version"),
    hidden("/scope"),
    { ...text("/platformVersion", marketText(locale, "targetPlatformVersion")), refreshOnChange: true },
  ];
  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];

  if (plan) {
    for (const step of plan.steps) {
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
      errors.push({ field: "/platformVersion", code: "invalid_option", message });
    }
  }
  if (problem) {
    sections.unshift({ key: "plan-problem", title: marketText(locale, "planSummary"), hint: problem });
    errors.push({ field: "/platformVersion", code: platformVersion ? "target_unavailable" : "required", message: problem });
  }
  return form(MARKET_OPERATIONS.downloadBundle, fields, values, sections, errors);
}

export function describeMarketExport(preview: MarketExportPreview, incoming: RuntimeJsonObject | undefined, locale?: string): PanelFormDescription {
  const values: RuntimeJsonObject = { ...(incoming ?? preview.defaults) };
  const word = (key: string) => marketText(locale, key);
  const collapseDescription = typeof values.description === "string" && values.description.trim().length > 0;
  const fields: PanelFormField[] = [
    { ...text("/id", word("packageId")), help: word("packageIdHelp") },
    text("/version", word("version")),
    text("/platformRange", word("platformRange")),
    text("/maintainerName", word("maintainer")),
    text("/maintainerContact", word("maintainerContact")),
    { ...text("/title", word("title")), advanced: true },
    { ...text("/description", word("description"), true), ...(collapseDescription && { advanced: true }) },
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
    const hint = slot.usePoints.filter(Boolean).join("\n");
    return { key: section, title: slot.title, ...(hint && { hint }) };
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

export function describeMarketAdopt({
  kind, assetId, references, preflight, problem, locale,
}: {
  kind: MarketAdoptableKind;
  assetId: string;
  references: z.infer<typeof panelFilesInputSchema>;
  incoming?: RuntimeJsonObject;
  preflight?: MarketAdoptPreflightResponse;
  problem?: string;
  locale?: string;
}): PanelFormDescription {
  const values: RuntimeJsonObject = { kind, assetId, packages: references };
  const fields: PanelFormField[] = [hidden("/kind"), hidden("/assetId"), hidden("/packages")];
  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];
  const hints: string[] = [];
  if (preflight) {
    for (const impact of preflight.impacts) hints.push(impact.message);
    for (const issue of preflight.issues) {
      hints.push(issue.message);
      errors.push({ field: "/packages", code: "target_unavailable", message: issue.message });
    }
  }
  if (problem) {
    hints.unshift(problem);
    errors.push({ field: "/packages", code: "target_unavailable", message: problem });
  }
  const hint = hints.filter(Boolean).join("\n");
  sections.push({
    key: "adopt",
    title: marketText(locale, "adoptSummary"),
    ...(hint && { hint }),
  });
  return form(MARKET_OPERATIONS.adopt, fields, values, sections, errors);
}

export function describeMarketAdoptSource({
  kind, assetId, coordinates, selected, preflight, problem, diagnostics, locale,
}: {
  kind: MarketAdoptableKind;
  assetId: string;
  coordinates: ReadonlyArray<MarketCatalogCoordinate & { title: string; description: string }>;
  selected?: MarketCatalogCoordinate;
  preflight?: MarketAdoptPreflightResponse;
  problem?: string;
  diagnostics?: readonly string[];
  locale?: string;
}): PanelFormDescription {
  const values: RuntimeJsonObject = {
    kind,
    assetId,
    coordinate: selected ? { source: selected.source, id: selected.id, version: selected.version } : null,
  };
  const fields: PanelFormField[] = [
    hidden("/kind"),
    hidden("/assetId"),
    select(
      "/coordinate",
      marketText(locale, "rootPackage"),
      coordinates.map(({ source, id, version, title, description }) => option(
        { source, id, version },
        `${title} · ${version} (${marketText(locale, source)})`,
        undefined,
        description,
      )),
      { refreshOnChange: true },
    ),
  ];
  const sections: NonNullable<PanelFormDescription["sections"]> = [];
  const errors: PanelFormDescription["errors"] = [];
  const hints: string[] = [...(diagnostics ?? [])];
  if (preflight) {
    for (const impact of preflight.impacts) hints.push(impact.message);
    for (const issue of preflight.issues) {
      hints.push(issue.message);
      errors.push({ field: "/coordinate", code: "target_unavailable", message: issue.message });
    }
  }
  if (problem) {
    hints.unshift(problem);
    errors.push({ field: "/coordinate", code: "target_unavailable", message: problem });
  }
  const hint = hints.filter(Boolean).join("\n");
  sections.push({
    key: "adopt-source",
    title: marketText(locale, "adoptSummary"),
    ...(hint && { hint }),
  });
  return form(MARKET_OPERATIONS.adoptSource, fields, values, sections, errors);
}

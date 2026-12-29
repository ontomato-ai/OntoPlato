import { createHash } from "node:crypto";
import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import { createLogger } from "../../logging/logger";
import { HttpError } from "../../utils/errors";
import { governanceApi, governanceSession } from "../data-sync/governance-session";
import { panelOperationStore } from "../product-panels/operation-store";
import type { PanelOperationHost } from "../product-panels/server-operations";

const logger = createLogger("gewu-platform-ontology-publish");

export const PLATFORM_ONTOLOGY_PUBLISH_BLOCKED = "PLATFORM_ONTOLOGY_PUBLISH_BLOCKED";
export const PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN = "PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN";
const PLATFORM_ONTOLOGY_READ_FAILED = "PLATFORM_ONTOLOGY_PUBLISH_READ_FAILED";
const PLATFORM_ONTOLOGY_READ_FORBIDDEN = "PLATFORM_ONTOLOGY_PUBLISH_FORBIDDEN";
const PLATFORM_ONTOLOGY_SELECTION_REQUIRED = "PLATFORM_ONTOLOGY_SELECTION_REQUIRED";
const PLATFORM_ONTOLOGY_SELECTION_INVALID = "PLATFORM_ONTOLOGY_SELECTION_INVALID";
const PLATFORM_ONTOLOGY_DRAFT_INVALID = "PLATFORM_ONTOLOGY_DRAFT_INVALID";
const PLATFORM_ONTOLOGY_CONFIRMATION_REQUIRED = "PLATFORM_ONTOLOGY_CONFIRMATION_REQUIRED";
const PLATFORM_ONTOLOGY_BASIS_CHANGED = "PLATFORM_ONTOLOGY_BASIS_CHANGED";
const PLATFORM_ONTOLOGY_WRITE_REFUSED = "PLATFORM_ONTOLOGY_WRITE_REFUSED";

type JsonObject = Record<string, unknown>;

interface PublishBlocker {
  code: string;
  message: string;
  nextStep: string;
}

interface NormalizedObject {
  className: string;
  showName: string;
  description: string;
  aliases: string[];
  governance?: {
    owner: string;
    synonyms: string;
    modelTier: string;
    coreLocked: boolean;
    capabilityTags: string;
    lifecycleNotes: string;
    designDecisions: string;
  };
}

interface AttributeGovernance {
  owner: string;
  synonyms: string;
  businessValue: string;
  exposureRule: string;
  retirementCondition: string;
  designDecisions: string;
}

interface NormalizedAttribute {
  className: string;
  name: string;
  showName: string;
  type: string;
  description: string;
  enabled: boolean;
  primaryKey: boolean;
  businessKey: boolean;
  options: unknown[];
  governance: AttributeGovernance;
  aliases: string[];
  businessKeySpecified: boolean;
  optionsSpecified: boolean;
  governanceSpecified: boolean;
}

interface NormalizedRelationship {
  relationship: string;
  fromClass: string;
  toClass: string;
  description: string;
  fromField: string;
  toField: string;
  owner: string;
  synonyms: string;
  designDecisions: string;
  aliases: string[];
  governanceSpecified: boolean;
}

interface DraftConstraint {
  key: string;
  kind: string;
  value: unknown;
}

interface DraftModel {
  structuredSnapshot: boolean;
  projectId: number;
  ontologyId: number;
  version: string;
  status: string;
  updatedAt: string;
  namespace: string;
  objects: NormalizedObject[];
  attributes: NormalizedAttribute[];
  relationships: NormalizedRelationship[];
  constraints: DraftConstraint[];
  blockers: PublishBlocker[];
  workDraftMetadata: string[];
}

interface PlatformModel {
  objects: NormalizedObject[];
  attributes: NormalizedAttribute[];
  relationships: NormalizedRelationship[];
  interfaceTypes: unknown[];
  counts: { objects: number; attributes: number; relationships: number };
  digest: string;
  complete: boolean;
  blockers: PublishBlocker[];
}

interface PositivePublishAttribution {
  status: "verified" | "unavailable" | "incomplete";
  source: "positive-publish-confirmation";
  recordCount: number;
  definitionKeys: string[];
  conflictingKeys: string[];
  unsettled: { intentId: string; state: "in-flight" | "unknown" } | null;
  digest: string;
  blockers: PublishBlocker[];
}

interface PlatformOntologyPublishIntentRow {
  id: string;
  intent: unknown;
}

interface PositivePublishRecord {
  intentId: string;
  projectId: number;
  ontologyId: number;
  definitionKeys: string[];
  basisDigest: string;
  sourceDigest: string;
}

interface UnsettledPublishIntent {
  intentId: string;
  state: "in-flight" | "unknown";
}

interface DiffPart<T> {
  added: T[];
  modified: T[];
  removed: T[];
  unattributed: T[];
}

export interface PlatformOntologyPublishDiff {
  objects: DiffPart<NormalizedObject>;
  attributes: DiffPart<NormalizedAttribute>;
  relationships: DiffPart<NormalizedRelationship>;
}

interface PublishBasis {
  version: 1;
  projectId: number;
  ontologyId: number;
  sourceVersion: string;
  sourceDigest: string;
  platformDigest: string;
  attributionDigest: string;
  changeSetDigest: string;
  expectedPostPlatformDigest: string;
  definitionKeys: string[];
  planHash?: string;
  publishPlan?: PublishPlan;
  action?: "start" | "resume" | "stop";
  attempt?: number;
  basisDigest: string;
}

export type PublishStepKind =
  | "append_json_rule"
  | "create_object"
  | "create_attribute"
  | "create_relationship"
  | "update_object"
  | "update_attribute"
  | "update_relationship"
  | "delete_relationship"
  | "delete_attribute"
  | "delete_object";

export interface PublishExpectedDefinition {
  key: string;
  state: "present" | "removed";
  value?: Record<string, unknown>;
}

export interface PublishStep {
  id: string;
  index: number;
  kind: PublishStepKind;
  operation: string;
  path: string;
  body: JsonObject;
  definitionKeys: string[];
  expectedDefinitions: PublishExpectedDefinition[];
  dependsOn: string[];
  destructive: boolean;
  requestKey: string;
  beforeDigest: string;
  afterDigest: string;
  summary: string;
}

export interface PublishPlan {
  unknownAppendWitness?: string;
  version: 1;
  mode: "blocked" | "noop" | "staged";
  hash: string;
  projectId: number;
  ontologyId: number;
  ownerId: string;
  domainId: string;
  sourceVersion: string;
  sourceDigest: string;
  platformDigest: string;
  attributionDigest: string;
  definitionKeys: string[];
  destructive: boolean;
  destructiveDefinitionKeys: string[];
  steps: PublishStep[];
  blockers: PublishBlocker[];
  constraints: {
    status: "none_declared" | "blocked" | "unknown";
    declared: number;
    platformComparable: false;
    message: string;
  };
  platformVersion: { available: false; digest: string };
  summary: string;
}

export interface PublishPlanProgress {
  planHash: string;
  planOwnerIntentId: string | null;
  ownerId: string;
  domainId: string;
  projectId: number;
  ontologyId: number;
  status: "planned" | "in-flight" | "unknown" | "failed" | "stopped" | "completed" | "drift";
  attempts: number;
  latestIntentId: string | null;
  completedStepIds: string[];
  completedDefinitionKeys: string[];
  pendingStepIds: string[];
  pendingDefinitionKeys: string[];
  unknownStepIds: string[];
  failedStepId: string | null;
  remainingDestructiveKeys: string[];
  canResume: boolean;
  canStop: boolean;
  resumeBlocker: PublishBlocker | null;
  lastError: { code: string; message: string; stepId: string | null } | null;
  platformVersion: { available: false; digest: string };
  completedCount: number;
  totalCount: number;
  summary: string;
}

interface WritePlan {
  kind: "noop" | PublishStepKind | "blocked";
  operation: string | null;
  path: string | null;
  body: JsonObject | null;
  addedKeys: string[];
  summary: string;
  basis: PublishBasis | null;
}

export interface PlatformOntologyPublishPreview {
  projectId: number;
  ontologyId: number;
  source: { version: string; status: string; updatedAt: string; namespace: string; digest: string };
  sourceVersion: string;
  namespace: string;
  draftDigest: string;
  platform: {
    digest: string;
    complete: boolean;
    versionAvailable: false;
    counts: { objects: number; attributes: number; relationships: number; interfaceTypes: number };
  };
  platformDigest: string;
  platformVersionAvailable: false;
  attribution: {
    status: "verified" | "unavailable" | "incomplete";
    source: "positive-publish-confirmation";
    recordCount: number;
    definitionKeyCount: number;
    conflictingKeys: string[];
    unverifiedMatched: string[];
    unsettled: { intentId: string; state: "in-flight" | "unknown" } | null;
    digest: string;
  };
  diff: PlatformOntologyPublishDiff;
  constraints: {
    status: "unknown";
    platformComparable: false;
    draftCount: number;
    message: string;
  };
  counts: { added: number; modified: number; removed: number; unattributed: number; constraintsUnknown: number };
  destructive: boolean;
  publishPlan: PublishPlan;
  activePublish: PublishPlanProgress | null;
  /** Current state only. Never a receipt or evidence of ownership. */
  currentRuleMatches?: true;
  plan: WritePlan;
  capability: { available: boolean; code: string | null; required: string | null };
  blocker: PublishBlocker | null;
  blockers: PublishBlocker[];
  summary: string;
  limitations: string[];
  unmanaged: { interfaceTypes: number; workDraftMetadata: string[] };
  basis: PublishBasis | null;
  zeroWrites: true;
}

interface PublishVerification {
  complete: boolean;
  platformReadback: boolean;
  sourceReadback: boolean;
  platformDigestBefore: string;
  platformDigestAfter: string;
  sourceDigestBefore: string;
  sourceDigestAfter: string;
  sourceVersionBefore: string;
  sourceVersionAfter: string;
  constraintsVerified: false;
  platformVersionVerified: false;
}

export interface PlatformOntologyPublishResult {
  status: "executed" | "already_synchronized" | "stopped";
  applied: boolean;
  operation: string | null;
  projectId: number;
  ontologyId: number;
  sourceVersion: string;
  verification: PublishVerification;
  message: string;
  constraints: { status: "unknown"; platformComparable: false; message: string };
  limitations: string[];
  attribution: { attributable: boolean; definitionKeys: string[]; basisDigest: string } | null;
  planHash?: string | null;
  planState?: PublishPlanProgress | null;
}

const NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]*$/;
const ATTRIBUTE_TYPES = new Set(["varchar", "int", "float", "datetime", "boolean", "text", "long", "double", "date", "timestamp", "vector"]);
const OPTION_TYPES = new Set(["varchar", "text", "int", "long", "float", "double"]);
const CONSTRAINT_MESSAGE = "平台正式定义读取接口不返回约束契约，当前无法比对约束的新增、修改或删除。";

function asRecord(value: unknown): JsonObject | null {
  return value && typeof value === "object" && !Array.isArray(value) ? value as JsonObject : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

function firstText(...values: unknown[]): string {
  for (const value of values) {
    const candidate = text(value);
    if (candidate) return candidate;
  }
  return "";
}

function bool(value: unknown, fallback = false): boolean {
  return typeof value === "boolean" ? value : fallback;
}

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().filter(key => record[key] !== undefined)
      .map(key => `${JSON.stringify(key)}:${stableJson(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function digest(value: unknown): string {
  return createHash("sha256").update(stableJson(value)).digest("hex");
}

function normalizeType(value: unknown): string {
  const raw = text(value).toLowerCase();
  switch (raw) {
    case "bigint": case "int8": return "long";
    case "integer": case "int4": case "smallint": case "int2": return "int";
    case "real": case "float4": return "float";
    case "double precision": case "float8": return "double";
    case "bool": case "bit": return "boolean";
    case "string": case "character varying": case "nvarchar": case "character": case "char": case "nchar": return "varchar";
    case "datetime2": return "timestamp";
    case "timestamp without time zone": case "timestamp with time zone": case "timestamptz": return "timestamp";
    default: return raw;
  }
}

function normalizeSynonyms(value: unknown): string {
  const list = Array.isArray(value) ? value : typeof value === "string" ? value.split(/[,，;；\n]/) : [];
  return [...new Set(list.map(item => text(item)).filter(Boolean))].join(",");
}

function synonymsOf(value: unknown): string[] {
  const normalized = normalizeSynonyms(value);
  return normalized ? normalized.split(",") : [];
}

function nonEmptyRecord(value: unknown): JsonObject | null {
  const record = asRecord(value);
  return record && Object.keys(record).length > 0 ? record : null;
}

function nonEmptyStringArray(value: unknown): string[] {
  return asArray(value).map(item => text(item)).filter(Boolean);
}

function issue(code: string, message: string, nextStep: string): PublishBlocker {
  return { code, message, nextStep };
}

function addIssue(list: PublishBlocker[], code: string, message: string, nextStep: string): void {
  if (!list.some(item => item.code === code && item.message === message)) {
    list.push(issue(code, message, nextStep));
  }
}

function dedupeBlockers(items: readonly PublishBlocker[]): PublishBlocker[] {
  const seen = new Set<string>();
  return items.filter(item => {
    const key = `${item.code}\u0000${item.message}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function normalizedOptions(value: unknown): unknown[] {
  const list = asArray(value);
  return list.map(item => {
    const record = asRecord(item);
    if (!record) return item;
    return {
      value: record.value,
      label: text(record.label),
      ...(record.tone != null && text(record.tone) ? { tone: text(record.tone) } : {}),
    };
  });
}

function attributeGovernance(raw: JsonObject): AttributeGovernance {
  const governance = asRecord(raw.governance_spec) ?? {};
  return {
    owner: firstText(raw.owner, governance.owner),
    synonyms: normalizeSynonyms(raw.synonyms ?? governance.synonyms),
    businessValue: firstText(raw.businessValue, raw.business_value, governance.business_value, governance.businessValue),
    exposureRule: firstText(raw.exposureRule, raw.exposure_rule, governance.exposure_rule, governance.exposureRule),
    retirementCondition: firstText(raw.retirementCondition, raw.retirement_condition, governance.retirement_condition, governance.retirementCondition),
    designDecisions: firstText(raw.designDecisions, raw.design_decisions, governance.design_decisions, governance.designDecisions),
  };
}

function relationshipGovernance(raw: JsonObject): { owner: string; synonyms: string; designDecisions: string; specified: boolean } {
  const governance = asRecord(raw.governance_spec);
  const specified = Boolean(governance) || ["owner", "synonyms", "designDecisions", "design_decisions"].some(key => key in raw);
  return {
    owner: firstText(raw.owner, governance?.owner),
    synonyms: normalizeSynonyms(raw.synonyms ?? governance?.synonyms),
    designDecisions: firstText(raw.designDecisions, raw.design_decisions, governance?.design_decisions, governance?.designDecisions),
    specified,
  };
}

function technicalObjectName(raw: JsonObject): string {
  const direct = firstText(raw.entity_key, raw.class_key, raw.class_name, raw.className);
  if (direct) return direct;
  const id = raw.id;
  return typeof id === "string" && id.trim() && !/^\d+$/.test(id.trim()) ? id.trim() : "";
}

function technicalAttributeName(raw: JsonObject): string {
  return firstText(raw.attr_key, raw.attribute_key, raw.key, raw.name);
}

function technicalRelationshipName(raw: JsonObject): string {
  return firstText(raw.relationship_key, raw.relationshipKey, raw.relationship);
}

function objectAliases(raw: JsonObject, normalized: Pick<NormalizedObject, "className" | "showName">, synonyms: string[]): string[] {
  return [...new Set([
    normalized.className,
    normalized.showName,
    firstText(raw.name_zh),
    firstText(raw.name_en),
    firstText(raw.class_alias),
    ...synonyms,
  ].map(item => item.trim()).filter(Boolean))];
}

function attributeAliases(raw: JsonObject, normalized: Pick<NormalizedAttribute, "name" | "showName">, synonyms: string[]): string[] {
  return [...new Set([
    normalized.name,
    normalized.showName,
    firstText(raw.alias),
    firstText(raw.name_zh),
    firstText(raw.name_en),
    ...synonyms,
  ].map(item => item.trim()).filter(Boolean))];
}

function relationshipAliases(raw: JsonObject, normalized: Pick<NormalizedRelationship, "relationship" | "description">): string[] {
  return [...new Set([
    normalized.relationship,
    normalized.description,
    firstText(raw.predicate_zh),
    firstText(raw.predicate_en),
    firstText(raw.edge_alias),
    firstText(raw.edge_name),
  ].map(item => item.trim()).filter(Boolean))];
}

function hasObjectGovernance(raw: JsonObject): boolean {
  if (nonEmptyRecord(raw.governance_spec)) return true;
  return ["owner", "synonyms", "modelTier", "model_tier", "coreLocked", "core_locked", "capabilityTags", "capability_tags",
    "lifecycleNotes", "lifecycle_notes", "designDecisions", "design_decisions"]
    .some(key => text(raw[key]) !== "" || (typeof raw[key] === "boolean"));
}

function meaningfulIdentityRule(rule: JsonObject, primaryKeyNames: string[]): boolean {
  const keys = Object.keys(rule);
  if (!keys.length) return false;
  const fieldKeys = new Set(["source_key_fields", "source_columns", "primary_key_fields", "primaryKeyFields"]);
  const allowedRuleTypes = new Set(["", "single_field", "single-field", "primary_key", "manual_key"]);
  for (const [key, value] of Object.entries(rule)) {
    if (fieldKeys.has(key)) {
      const fields = asArray(value).map(text).filter(Boolean);
      if (fields.length !== primaryKeyNames.length || fields.some(field => !primaryKeyNames.includes(field))) return true;
      continue;
    }
    if (key === "rule_type" && allowedRuleTypes.has(text(value).toLowerCase())) continue;
    return true;
  }
  return false;
}

function optionValueKey(value: unknown): string {
  return typeof value === "number" ? `n:${value}` : `s:${text(value)}`;
}

function validateDraftOptions(attribute: NormalizedAttribute, blockers: PublishBlocker[]): void {
  if (!attribute.options.length) return;
  if (!OPTION_TYPES.has(attribute.type) || attribute.primaryKey) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_OPTIONS_UNSUPPORTED",
      `属性 ${attribute.className}.${attribute.name} 的选项无法由平台该类型无损保存。`,
      "请调整属性类型/主键设置或移除选项后重新核对；本次未写入。");
    return;
  }
  const seen = new Set<string>();
  for (const item of attribute.options) {
    const record = asRecord(item);
    if (!record || record.value == null || !text(record.label)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_OPTIONS_INVALID",
        `属性 ${attribute.className}.${attribute.name} 的选项缺少 value 或 label。`,
        "请在格物工作稿中补齐选项后重新核对；本次未写入。");
      return;
    }
    const numeric = ["int", "long", "float", "double"].includes(attribute.type);
    if (numeric && typeof record.value !== "number") {
      addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_OPTIONS_INVALID",
        `属性 ${attribute.className}.${attribute.name} 的数值选项格式不受平台支持。`,
        "请将选项值改为数值后重新核对；本次未写入。");
      return;
    }
    if (!numeric && typeof record.value !== "string") {
      addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_OPTIONS_INVALID",
        `属性 ${attribute.className}.${attribute.name} 的文本选项格式不受平台支持。`,
        "请将选项值改为文本后重新核对；本次未写入。");
      return;
    }
    const key = optionValueKey(record.value);
    if (seen.has(key)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_OPTIONS_DUPLICATE",
        `属性 ${attribute.className}.${attribute.name} 存在重复的选项值。`,
        "请先消除重复选项后重新核对；本次未写入。");
      return;
    }
    seen.add(key);
  }
}

function attributeDiffers(draft: NormalizedAttribute, platform: NormalizedAttribute): boolean {
  const base = {
    className: draft.className,
    name: draft.name,
    showName: draft.showName,
    type: draft.type,
    description: draft.description,
    enabled: draft.enabled,
    primaryKey: draft.primaryKey,
  };
  const current = {
    className: platform.className,
    name: platform.name,
    showName: platform.showName,
    type: platform.type,
    description: platform.description,
    enabled: platform.enabled,
    primaryKey: platform.primaryKey,
  };
  if (stableJson(base) !== stableJson(current)) return true;
  if (draft.businessKeySpecified && draft.businessKey !== platform.businessKey) return true;
  if (draft.optionsSpecified && stableJson(draft.options) !== stableJson(platform.options)) return true;
  if (draft.governanceSpecified && stableJson(draft.governance) !== stableJson(platform.governance)) return true;
  return false;
}

function relationshipDiffers(draft: NormalizedRelationship, platform: NormalizedRelationship): boolean {
  const base = {
    relationship: draft.relationship,
    fromClass: draft.fromClass,
    toClass: draft.toClass,
    description: draft.description,
    fromField: draft.fromField,
    toField: draft.toField,
  };
  const current = {
    relationship: platform.relationship,
    fromClass: platform.fromClass,
    toClass: platform.toClass,
    description: platform.description,
    fromField: platform.fromField,
    toField: platform.toField,
  };
  if (stableJson(base) !== stableJson(current)) return true;
  if (draft.governanceSpecified && stableJson({ owner: draft.owner, synonyms: draft.synonyms, designDecisions: draft.designDecisions }) !==
    stableJson({ owner: platform.owner, synonyms: platform.synonyms, designDecisions: platform.designDecisions })) return true;
  return false;
}

function objectDefinitionKey(item: NormalizedObject): string {
  return `object:${item.className}`;
}

function attributeDefinitionKey(item: NormalizedAttribute): string {
  return `attribute:${item.className}.${item.name}`;
}

function relationshipDefinitionKey(item: NormalizedRelationship): string {
  return `relationship:${item.relationship}`;
}

function verifiedAttributionKey(attribution: PositivePublishAttribution, key: string): boolean {
  return attribution.status === "verified" && attribution.definitionKeys.includes(key) &&
    !attribution.conflictingKeys.includes(key);
}

export function buildPlatformOntologyDiff(
  draft: DraftModel,
  platform: PlatformModel,
  attribution: PositivePublishAttribution | null = null,
): PlatformOntologyPublishDiff {
  const draftObjects = new Map(draft.objects.map(item => [item.className, item]));
  const draftAttributes = new Map(draft.attributes.map(item => [JSON.stringify([item.className, item.name]), item]));
  const draftRelationships = new Map(draft.relationships.map(item => [item.relationship, item]));
  const platformObjects = new Map(platform.objects.map(item => [item.className, item]));
  const platformAttributes = new Map(platform.attributes.map(item => [JSON.stringify([item.className, item.name]), item]));
  const platformRelationships = new Map(platform.relationships.map(item => [item.relationship, item]));
  const adopted = attribution?.status === "verified" && platform.complete ? attribution : null;
  const compareObjects = (): DiffPart<NormalizedObject> => {
    const added = draft.objects.filter(item => !platformObjects.has(item.className));
    const modified = draft.objects.filter(item => {
      const current = platformObjects.get(item.className);
      return current ? stableJson({ className: item.className, showName: item.showName, description: item.description }) !==
        stableJson({ className: current.className, showName: current.showName, description: current.description }) : false;
    });
    const removed = platform.objects.filter(item => !draftObjects.has(item.className) &&
      adopted !== null && verifiedAttributionKey(adopted, objectDefinitionKey(item)));
    const unattributed = platform.objects.filter(item => !draftObjects.has(item.className) &&
      !(adopted !== null && verifiedAttributionKey(adopted, objectDefinitionKey(item))));
    return { added, modified, removed, unattributed };
  };
  const compareAttributes = (): DiffPart<NormalizedAttribute> => {
    const keyOf = (item: NormalizedAttribute) => JSON.stringify([item.className, item.name]);
    const added = draft.attributes.filter(item => !platformAttributes.has(keyOf(item)));
    const modified = draft.attributes.filter(item => {
      const current = platformAttributes.get(keyOf(item));
      return current ? attributeDiffers(item, current) : false;
    });
    const removed = platform.attributes.filter(item => !draftAttributes.has(keyOf(item)) &&
      adopted !== null && verifiedAttributionKey(adopted, attributeDefinitionKey(item)));
    const unattributed = platform.attributes.filter(item => !draftAttributes.has(keyOf(item)) &&
      !(adopted !== null && verifiedAttributionKey(adopted, attributeDefinitionKey(item))));
    return { added, modified, removed, unattributed };
  };
  const compareRelationships = (): DiffPart<NormalizedRelationship> => {
    const added = draft.relationships.filter(item => !platformRelationships.has(item.relationship));
    const modified = draft.relationships.filter(item => {
      const current = platformRelationships.get(item.relationship);
      return current ? relationshipDiffers(item, current) : false;
    });
    const removed = platform.relationships.filter(item => !draftRelationships.has(item.relationship) &&
      adopted !== null && verifiedAttributionKey(adopted, relationshipDefinitionKey(item)));
    const unattributed = platform.relationships.filter(item => !draftRelationships.has(item.relationship) &&
      !(adopted !== null && verifiedAttributionKey(adopted, relationshipDefinitionKey(item))));
    return { added, modified, removed, unattributed };
  };
  return { objects: compareObjects(), attributes: compareAttributes(), relationships: compareRelationships() };
}


function recordArray(value: unknown): JsonObject[] {
  return asArray(value).map(item => asRecord(item)).filter((item): item is JsonObject => item !== null);
}

function draftAttribute(
  raw: JsonObject,
  className: string,
  primaryKeyFields: Set<string>,
  blockers: PublishBlocker[],
  constraints: DraftConstraint[],
  metadata: Set<string>,
): NormalizedAttribute | null {
  const name = technicalAttributeName(raw);
  if (!name) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_KEY_MISSING",
      `对象 ${className} 存在缺少技术名（attr_key）的属性，无法可靠匹配。`,
      "请先在格物工作稿中补齐属性技术名后重新核对；本次未写入。");
    return null;
  }
  if (!NAME_PATTERN.test(name)) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_KEY_INVALID",
      `属性 ${className}.${name} 的技术名不符合平台标识规则。`,
      "请将属性技术名改为字母或下划线开头、仅含字母数字和下划线的名称后重新核对；本次未写入。");
  }
  const primaryKey = bool(raw.primaryKey ?? raw.primary_key ?? raw.is_primary_key, primaryKeyFields.has(name));
  const sourceType = normalizeType(raw.data_type ?? raw.type ?? raw.attribute_type ?? raw.attr_type);
  // Match DataGov's numeric projection only on draft input. Never coerce the
  // platform readback or drop an explicit precision/scale contract.
  const approximate = (sourceType === "decimal" || sourceType === "numeric") &&
    [raw.precision, raw.scale, raw.numeric_precision, raw.numeric_scale].every(value => value == null);
  const type = approximate ? "double" : sourceType;
  if (approximate) metadata.add("定点小数的原类型（平台使用 double，可能损失精度）");
  if (!ATTRIBUTE_TYPES.has(type)) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_TYPE_UNSUPPORTED",
      `属性 ${className}.${name} 的类型无法由平台正式属性接口无损保存。`,
      "请改用平台正式属性类型后重新核对；本次未写入。");
  }
  if (primaryKey && type !== "varchar") {
    addIssue(blockers, "PLATFORM_ONTOLOGY_PRIMARY_KEY_TYPE_UNSUPPORTED",
      `属性 ${className}.${name} 被标记为主键，但平台仅支持启用状态的 varchar 单列主键。`,
      "请修正主键属性类型或主键设置后重新核对；本次未写入。");
  }
  const required = raw.required === true || raw.nullable === false;
  if (required && !primaryKey) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_REQUIRED_UNSUPPORTED",
      `属性 ${className}.${name} 的必填约束无法由平台正式属性接口表达。`,
      "请先确认该必填约束是否可移除或等待平台提供约束接口；本次未写入。");
  }
  const governance = attributeGovernance(raw);
  const governanceSpecified = "governance_spec" in raw || [
    "owner", "synonyms", "businessValue", "business_value", "exposureRule", "exposure_rule",
    "retirementCondition", "retirement_condition", "designDecisions", "design_decisions",
  ].some(key => key in raw);
  const optionsSpecified = ["options", "option_values"].some(key => key in raw);
  const normalized: NormalizedAttribute = {
    className,
    name,
    showName: firstText(raw.showName, raw.show_name, raw.alias, raw.name_zh, raw.name_en, name),
    type,
    description: firstText(raw.description, raw.desc, raw.attrDesc, raw.attr_desc),
    enabled: bool(raw.enabled ?? raw.enable, true),
    primaryKey,
    businessKey: bool(raw.businessKey ?? raw.business_key ?? raw.is_business_key ?? raw.bizzkey),
    options: normalizedOptions(raw.options ?? raw.option_values),
    governance,
    aliases: [],
    businessKeySpecified: ["businessKey", "business_key", "is_business_key", "bizzkey"].some(key => key in raw),
    optionsSpecified,
    governanceSpecified,
  };
  normalized.aliases = attributeAliases(raw, normalized, synonymsOf(governance.synonyms));
  validateDraftOptions(normalized, blockers);
  const constraint = nonEmptyRecord(raw.constraint_spec);
  if (constraint && !(constraint.schema_version === "attribute_contract/v1" && Object.keys(constraint).length === 1)) {
    constraints.push({ key: `attribute:${className}.${name}:constraint`, kind: "attribute_constraint", value: raw.constraint_spec });
  }
  if (nonEmptyRecord(raw.generation_spec)) {
    constraints.push({ key: `attribute:${className}.${name}:generation`, kind: "generation_rule", value: raw.generation_spec });
  }
  const sourceRefs = raw.source_field_refs ?? raw.source_refs ?? raw.source_fields;
  if (nonEmptyRecord(sourceRefs) || nonEmptyStringArray(sourceRefs).length) {
    metadata.add("属性来源字段映射");
  }
  return normalized;
}

function draftRelationship(
  raw: JsonObject,
  blockers: PublishBlocker[],
  constraints: DraftConstraint[],
  metadata: Set<string>,
): NormalizedRelationship | null {
  const relationship = technicalRelationshipName(raw);
  if (!relationship) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_KEY_MISSING",
      "工作稿中存在缺少 relationship_key 的关系，不能按显示名猜测身份。",
      "请先为关系补齐 relationship_key 后重新核对；本次未写入。");
    return null;
  }
  if (!NAME_PATTERN.test(relationship)) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_KEY_INVALID",
      `关系 ${relationship} 的技术名不符合平台标识规则。`,
      "请将 relationship_key 改为字母或下划线开头、仅含字母数字和下划线的名称后重新核对；本次未写入。");
  }
  const fromClass = firstText(raw.fromclass, raw.fromClass, raw.from_class, raw.source_entity_key, raw.source_entity, raw.source_class);
  const toClass = firstText(raw.toclass, raw.toClass, raw.to_class, raw.target_entity_key, raw.target_entity, raw.target_class);
  if (!fromClass || !toClass) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_ENDPOINT_INVALID",
      `关系 ${relationship} 缺少可核对的起点或终点对象。`,
      "请补全关系两端后重新核对；本次未写入。");
  }
  const labelCandidates = [...new Set([
    firstText(raw.description),
    firstText(raw.predicate_zh),
    firstText(raw.predicate_en),
    firstText(raw.edge_alias),
  ].filter(Boolean))];
  if (labelCandidates.length > 1) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_LABEL_AMBIGUOUS",
      `关系 ${relationship} 同时声明了多个不同的说明或谓词，而平台正式关系只有一个 desc 字段。`,
      "请先在格物工作稿中明确要写入平台的关系说明；本次未写入。");
  }
  const description = firstText(raw.description, raw.predicate_zh, raw.predicate_en, raw.edge_alias, raw.desc);
  const fromField = firstText(raw.from_field, raw.fromField, raw.fromFieldName, raw.from_field_name);
  const toField = firstText(raw.to_field, raw.toField, raw.toFieldName, raw.to_field_name);
  const governance = relationshipGovernance(raw);
  const direction = text(raw.direction).toLowerCase();
  if (direction && direction !== "forward") {
    constraints.push({ key: `relationship:${relationship}:direction`, kind: "relationship_direction", value: direction });
  }
  if (text(raw.cardinality)) {
    constraints.push({ key: `relationship:${relationship}:cardinality`, kind: "relationship_cardinality", value: raw.cardinality });
  }
  const relationshipDefinition = nonEmptyRecord(raw.relationship_definition);
  const relationshipRule = nonEmptyRecord(raw.relationship_rule);
  const relationshipMapping = nonEmptyRecord(raw.relationship_mapping);
  const sourceFields = raw.source_field_refs ?? raw.source_fields;
  if (relationshipDefinition) {
    constraints.push({ key: `relationship:${relationship}:definition`, kind: "relationship_definition", value: relationshipDefinition });
  }
  if (relationshipRule) {
    constraints.push({ key: `relationship:${relationship}:rule`, kind: "relationship_rule", value: relationshipRule });
  }
  if (relationshipMapping || nonEmptyRecord(sourceFields) || nonEmptyStringArray(sourceFields).length) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_MAPPING_UNSUPPORTED",
      `关系 ${relationship} 含有平台正式关系字段无法载入的映射或连接规则。`,
      "请先拆分/确认关系定义；本次不会丢失这些字段而直接写入。");
    metadata.add("关系映射与连接规则");
  }
  const normalized: NormalizedRelationship = {
    relationship,
    fromClass,
    toClass,
    description,
    fromField,
    toField,
    owner: governance.owner,
    synonyms: governance.synonyms,
    designDecisions: governance.designDecisions,
    aliases: [],
    governanceSpecified: governance.specified,
  };
  normalized.aliases = relationshipAliases(raw, normalized);
  return normalized;
}

function checkUniqueDefinitions<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
  label: string,
  blockers: PublishBlocker[],
): Map<string, T> {
  const exact = new Map<string, T>();
  const folded = new Map<string, string>();
  for (const item of items) {
    const key = keyOf(item);
    if (exact.has(key)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_DUPLICATE_DEFINITION",
        `${label}存在重复的技术标识，平台映射不会静默覆盖。`,
        "请先在格物工作稿或平台定义中消除重复项后重新核对；本次未写入。");
      continue;
    }
    const lower = key.toLowerCase();
    const previous = folded.get(lower);
    if (previous && previous !== key) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_IDENTITY_AMBIGUOUS",
        `${label}存在仅大小写不同的技术标识，无法可靠区分。`,
        "请先统一技术标识后重新核对；本次未写入。");
    }
    exact.set(key, item);
    folded.set(lower, key);
  }
  return exact;
}

function checkAliasAmbiguities<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
  groupOf: (item: T) => string,
  aliasesOf: (item: T) => readonly string[],
  label: string,
  blockers: PublishBlocker[],
): void {
  const owners = new Map<string, { key: string; alias: string }>();
  for (const item of items) {
    const key = keyOf(item);
    const group = groupOf(item);
    for (const rawAlias of aliasesOf(item)) {
      const alias = rawAlias.trim().toLowerCase().replace(/\s+/gu, " ");
      if (!alias) continue;
      const slot = `${group}\u0000${alias}`;
      const owner = owners.get(slot);
      if (owner && owner.key !== key) {
        addIssue(blockers, "PLATFORM_ONTOLOGY_ALIAS_AMBIGUOUS",
          `${label}的显示名或别名「${rawAlias.trim()}」同时对应多个技术标识，不能按名称猜测。`,
          "请先消除同名/别名歧义后重新核对；本次未写入。");
      } else if (!owner) {
        owners.set(slot, { key, alias });
      }
    }
  }
}

// Source identity expressions compute values in DataGov. They are not platform
// composite keys. Keep the declared id (including its label) and the original
// snapshot digest; remove only the recognized source-generation envelope.
function projectSourceIdentity(raw: JsonObject, metadata: Set<string>): JsonObject {
  const rule = asRecord(raw.identity_rule)!;
  const fields = nonEmptyStringArray(rule.source_key_fields);
  const allowed = new Set(["datasource_id", "id_expression", "object_id_algorithm", "object_type_uid",
    "primary_source_table", "source_key_fields", "row_policy"]);
  if (rule.object_id_algorithm !== "object_id_v2" || !rule.datasource_id || !text(rule.id_expression) ||
      !text(rule.object_type_uid) || !text(rule.primary_source_table) || !fields.length ||
      Object.keys(rule).some(k => !allowed.has(k)) || stableJson(fields) !== stableJson(raw.primary_key_fields) ||
      stableJson(rule) !== stableJson(raw.primary_key)) return raw;
  const attrs = asArray(raw.attributes);
  const generated = recordArray(attrs).find(a => technicalAttributeName(a) === "id" && a.is_primary_key === true &&
    a.generation_rule_ref === "identity_rule" && normalizeType(a.data_type) === "varchar" &&
    stableJson(a.generation_spec) === stableJson({ system_generated: true, identity_attribute_contract: "identity-attribute-rid/v1" }));
  if (!generated || generated.primaryKey === false || generated.primary_key === false) return raw;
  metadata.add("来源标识表达式与主键生成算法");
  return { ...raw, primary_key_fields: [], identity_rule: {}, primary_key: {},
    attributes: attrs.map(a => a === generated ? { ...generated, generation_spec: {} } : a) };
}

// A fieldless semantic edge is part of JSONRule, not an instruction to join
// tables. Only the exact empty-match contract has this interpretation.
function projectSemanticEdge(raw: JsonObject, metadata: Set<string>): JsonObject {
  const mode = text(raw.materialization_mode);
  const key = text(raw.relationship_key);
  const zh = text(raw.predicate_zh);
  const en = text(raw.predicate_en);
  const cardinality = text(raw.cardinality);
  if (!["deferred", "semantic_only"].includes(mode) || !key || !zh || !en ||
      text(raw.edge_name) !== en || text(raw.edge_alias) !== zh || text(raw.direction) !== "forward" ||
      firstText(raw.description, raw.desc, raw.fromField, raw.from_field, raw.toField, raw.to_field,
        raw.fromFieldName, raw.from_field_name, raw.toFieldName, raw.to_field_name) ||
      !["one_to_one", "one_to_many", "many_to_one", "many_to_many"].includes(cardinality) ||
      stableJson(raw.relationship_definition) !== stableJson({ version: "object-relationship/v1", realization: mode, match: {} }) ||
      nonEmptyRecord(raw.relationship_rule) || nonEmptyRecord(raw.relationship_mapping) || nonEmptyRecord(raw.relationship_compilation)) return raw;
  metadata.add("语义关系的实现状态与基数");
  return { ...raw, description: zh + "（" + en + " · " + key + "）", predicate_zh: "", predicate_en: "",
    edge_alias: "", edge_name: "", cardinality: "", relationship_definition: {} };
}

function normalizeDraftModel(
  model: JsonObject,
  scope: { projectId: number; ontologyId: number; version: string; status: string; updatedAt: string; namespace: string },
): DraftModel {
  const blockers: PublishBlocker[] = [];
  const constraints: DraftConstraint[] = [];
  const metadata = new Set<string>();
  const objects: NormalizedObject[] = [];
  const attributes: NormalizedAttribute[] = [];
  const relationships: NormalizedRelationship[] = [];
  const records = recordArray(model.classes ?? model.entities);
  const structuredSnapshot = records.length > 0 && records.every(raw => Number.isInteger(raw.entity_id) &&
    text(raw.entity_key) && raw.entity_key === raw.class_name && Array.isArray(raw.attributes) &&
    Array.isArray(raw.primary_key_fields) && asRecord(raw.identity_rule) && asRecord(raw.primary_key));
  const classRecords = structuredSnapshot ? records.map(raw => projectSourceIdentity(raw, metadata)) : records;
  const classPrimaryKeyFields = new Map<string, Set<string>>();
  const identityRules: Array<{ className: string; rule: JsonObject }> = [];
  const nestedAttributes = classRecords.some(raw => Array.isArray(raw.attributes) || Array.isArray(raw.attrs) || Array.isArray(raw.properties));
  for (const raw of classRecords) {
    const className = technicalObjectName(raw);
    if (!className) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_OBJECT_KEY_MISSING",
        "工作稿中存在缺少 entity_key/class_name 的对象，无法可靠匹配。",
        "请先补齐对象技术名后重新核对；本次未写入。");
      continue;
    }
    if (hasObjectGovernance(raw)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_OBJECT_GOVERNANCE_UNVERIFIED",
        `对象 ${className} 含有的治理字段不在当前平台对象同源读取契约中，无法完整核对。`,
        "请先确认这些对象治理字段是否需要由平台正式模型承载；本次未写入。");
    }
    const identityRule = asRecord(raw.identity_rule) ?? {};
    const primaryKeyRecord = asRecord(raw.primary_key) ?? {};
    const primaryKeyFields = new Set([
      ...nonEmptyStringArray(raw.primary_key_fields),
      ...nonEmptyStringArray(identityRule.source_key_fields),
      ...nonEmptyStringArray(identityRule.source_columns),
      ...nonEmptyStringArray(identityRule.primary_key_fields),
      ...nonEmptyStringArray(primaryKeyRecord.source_key_fields),
      ...nonEmptyStringArray(primaryKeyRecord.source_columns),
    ]);
    const object: NormalizedObject = {
      className,
      showName: firstText(raw.showName, raw.class_alias, raw.name_zh, raw.name_en, raw.className, className),
      description: firstText(raw.description, raw.desc, raw.classDesc),
      aliases: [],
    };
    const objectGov = attributeGovernance(raw);
    object.aliases = objectAliases(raw, object, synonymsOf(objectGov.synonyms));
    objects.push(object);
    const nested = nestedAttributes ? asArray(raw.attributes ?? raw.attrs ?? raw.properties) : [];
    for (const rawAttribute of nested) {
      const attrRecord = asRecord(rawAttribute);
      if (!attrRecord) {
        addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_INVALID",
          `对象 ${className} 的属性列表包含无法识别的条目。`,
          "请核对工作稿属性结构后重新核对；本次未写入。");
        continue;
      }
      const attribute = draftAttribute(attrRecord, className, primaryKeyFields, blockers, constraints, metadata);
      if (attribute) attributes.push(attribute);
    }
    classPrimaryKeyFields.set(className, primaryKeyFields);
    if (nonEmptyRecord(raw.identity_rule) || nonEmptyRecord(raw.primary_key)) {
      identityRules.push({
        className,
        rule: nonEmptyRecord(raw.identity_rule) ?? nonEmptyRecord(raw.primary_key)!,
      });
    }
    const classActions = asArray(raw.actions);
    const classFunctions = asArray(raw.functions);
    if (classActions.length || classFunctions.length) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_CAPABILITIES_UNSUPPORTED",
        `对象 ${className} 还包含动作或函数定义，不能作为对象/属性/关系发布的一部分被丢弃。`,
        "请先将动作/函数从本次正式本体发布范围中拆分；本次未写入。");
    }
    if (nonEmptyRecord(raw.source_refs) || nonEmptyStringArray(raw.source_refs).length || nonEmptyStringArray(raw.source_tables).length || text(raw.source_table)) {
      metadata.add("对象来源引用");
    }
    if (nonEmptyStringArray(raw.evidence_refs).length) metadata.add("对象文档证据引用");
  }
  const flatAttributes = nestedAttributes ? [] : recordArray(model.attributes);
  const objectNames = new Set(objects.map(item => item.className));
  for (const raw of flatAttributes) {
    const className = firstText(raw.className, raw.class_name, raw.entity_key, raw.entityKey);
    if (!className || !objectNames.has(className)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_OWNER_UNKNOWN",
        "存在无法归属到工作稿对象的技术属性，不能可靠发布。",
        "请先在格物工作稿中修正属性归属后重新核对；本次未写入。");
      continue;
    }
    const attribute = draftAttribute(raw, className, classPrimaryKeyFields.get(className) ?? new Set(), blockers, constraints, metadata);
    if (attribute) attributes.push(attribute);
  }
  for (const className of new Set(objects.map(item => item.className))) {
    const localPrimaryKeys = attributes.filter(item => item.className === className && item.primaryKey).map(item => item.name);
    if (localPrimaryKeys.length > 1) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_COMPOSITE_PRIMARY_KEY_UNSUPPORTED",
        `对象 ${className} 声明了多个主键属性，平台正式对象接口仅支持单列主键。`,
        "请先明确单个主键或等待平台提供复合主键能力；本次未写入。");
    }
    const identity = identityRules.find(item => item.className === className)?.rule;
    if (identity && meaningfulIdentityRule(identity, localPrimaryKeys)) {
      constraints.push({ key: `object:${className}:identity`, kind: "identity_rule", value: identity });
    }
  }
  for (const raw of recordArray(model.relationships ?? model.relations ?? model.relationshipDefs)) {
    const projected = structuredSnapshot ? projectSemanticEdge(raw, metadata) : raw;
    const relationship = draftRelationship(projected, blockers, constraints, metadata);
    if (relationship) relationships.push(relationship);
  }
  for (const raw of [...recordArray(model.actions), ...recordArray(model.functions)]) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_CAPABILITIES_UNSUPPORTED",
      "工作稿包含动作或函数定义；当前发布范围只覆盖对象、属性与关系，不能静默丢弃其余定义。",
      "请先将动作/函数从本次正式本体发布范围中拆分；本次未写入。");
  }
  const topConstraints = asArray(model.constraints);
  for (const raw of topConstraints) {
    constraints.push({ key: `model:${digest(raw).slice(0, 16)}`, kind: "model_constraint", value: raw });
  }
  if (constraints.length) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_CONSTRAINTS_UNSUPPORTED",
      `工作稿包含 ${constraints.length} 项约束或关系规则，平台正式读取接口无法核对约束，且当前写入接口无法无损提交这些约束。`,
      "请等待平台提供约束契约与原子写入能力，或先由业务确认移除不可表达的约束；本次未写入。");
  }
  checkUniqueDefinitions(objects, item => item.className, "对象", blockers);
  checkUniqueDefinitions(attributes, item => JSON.stringify([item.className, item.name]), "属性", blockers);
  checkUniqueDefinitions(relationships, item => item.relationship, "关系", blockers);
  checkAliasAmbiguities(objects, item => item.className, () => "objects", item => item.aliases, "对象", blockers);
  checkAliasAmbiguities(attributes, item => JSON.stringify([item.className, item.name]), item => item.className, item => item.aliases, "属性", blockers);
  checkAliasAmbiguities(relationships, item => item.relationship, () => "relationships", item => item.aliases, "关系", blockers);
  return {
    structuredSnapshot,
    projectId: scope.projectId,
    ontologyId: scope.ontologyId,
    version: scope.version,
    status: scope.status,
    updatedAt: scope.updatedAt,
    namespace: scope.namespace,
    objects,
    attributes,
    relationships,
    constraints,
    blockers: dedupeBlockers(blockers),
    workDraftMetadata: [...metadata].sort(),
  };
}

function compareObjectValue(item: NormalizedObject): Record<string, unknown> {
  return { className: item.className, showName: item.showName, description: item.description };
}

function compareAttributeValue(item: NormalizedAttribute): Record<string, unknown> {
  return {
    className: item.className,
    name: item.name,
    showName: item.showName,
    type: item.type,
    description: item.description,
    enabled: item.enabled,
    primaryKey: item.primaryKey,
    businessKey: item.businessKey,
    options: item.options,
    governance: item.governance,
  };
}

function compareRelationshipValue(item: NormalizedRelationship): Record<string, unknown> {
  return {
    relationship: item.relationship,
    fromClass: item.fromClass,
    toClass: item.toClass,
    description: item.description,
    fromField: item.fromField,
    toField: item.toField,
    owner: item.owner,
    synonyms: item.synonyms,
    designDecisions: item.designDecisions,
  };
}

function ownershipDefinitionValue(model: PlatformModel, key: string): Record<string, unknown> | null {
  if (key.startsWith("object:")) {
    const className = key.slice("object:".length);
    const item = model.objects.find(object => object.className === className);
    if (!item) return null;
    const governance = item.governance;
    return {
      className: item.className, showName: item.showName, description: item.description,
      governance: {
        owner: text(governance?.owner), synonyms: normalizeSynonyms(governance?.synonyms),
        modelTier: text(governance?.modelTier), coreLocked: bool(governance?.coreLocked),
        capabilityTags: text(governance?.capabilityTags), lifecycleNotes: text(governance?.lifecycleNotes),
        designDecisions: text(governance?.designDecisions),
      },
    };
  }
  if (key.startsWith("attribute:")) {
    const identity = key.slice("attribute:".length);
    const split = identity.indexOf(".");
    if (split <= 0 || split === identity.length - 1) return null;
    const className = identity.slice(0, split);
    const name = identity.slice(split + 1);
    const item = model.attributes.find(attribute => attribute.className === className && attribute.name === name);
    if (!item) return null;
    return {
      className: item.className, name: item.name, showName: item.showName, type: item.type,
      description: item.description, enabled: item.enabled, primaryKey: item.primaryKey,
      businessKey: item.businessKey, options: normalizedOptions(item.options),
      governance: {
        owner: text(item.governance.owner), synonyms: normalizeSynonyms(item.governance.synonyms),
        businessValue: text(item.governance.businessValue), exposureRule: text(item.governance.exposureRule),
        retirementCondition: text(item.governance.retirementCondition),
        designDecisions: text(item.governance.designDecisions),
      },
    };
  }
  if (key.startsWith("relationship:")) {
    const relationship = key.slice("relationship:".length);
    const item = model.relationships.find(value => value.relationship === relationship);
    if (!item) return null;
    return {
      relationship: item.relationship, fromClass: item.fromClass, toClass: item.toClass,
      description: item.description, fromField: item.fromField, toField: item.toField,
      owner: text(item.owner), synonyms: normalizeSynonyms(item.synonyms),
      designDecisions: text(item.designDecisions),
    };
  }
  return null;
}

function sortModel<T>(items: readonly T[], keyOf: (item: T) => string): T[] {
  return [...items].sort((left, right) => keyOf(left).localeCompare(keyOf(right)));
}

function stablePlatformDigest(model: Pick<PlatformModel, "objects" | "attributes" | "relationships" | "interfaceTypes">): string {
  return digest({
    objects: sortModel(model.objects, item => item.className).map(compareObjectValue),
    attributes: sortModel(model.attributes, item => JSON.stringify([item.className, item.name])).map(compareAttributeValue),
    relationships: sortModel(model.relationships, item => item.relationship).map(compareRelationshipValue),
    interfaceTypes: [...model.interfaceTypes].map(item => stableJson(item)).sort(),
  });
}

function platformAttribute(raw: JsonObject, className: string, blockers: PublishBlocker[]): NormalizedAttribute | null {
  const name = firstText(raw.name, raw.attr_key, raw.attribute_key);
  if (!className || !name) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_VIEW_INCOMPLETE",
      "平台正式属性读取结果缺少所属对象或属性技术名，不能据此判断新增或删除。",
      "请由平台管理员核对本体读取接口与权限范围；本次未写入。");
    return null;
  }
  const governance = attributeGovernance(raw);
  const attribute: NormalizedAttribute = {
    className,
    name,
    showName: firstText(raw.showName, raw.show_name, raw.alias, raw.label, name),
    type: normalizeType(raw.type ?? raw.data_type),
    description: firstText(raw.attrDesc, raw.attr_desc, raw.description, raw.desc),
    enabled: bool(raw.enable ?? raw.enabled, true),
    primaryKey: bool(raw.primaryKey ?? raw.primary_key, false),
    businessKey: bool(raw.businessKey ?? raw.business_key ?? raw.bizzkey, false),
    options: normalizedOptions(raw.options),
    governance,
    aliases: [],
    businessKeySpecified: true,
    optionsSpecified: true,
    governanceSpecified: true,
  };
  attribute.aliases = [...new Set([
    attribute.name,
    attribute.showName,
    ...synonymsOf(attribute.governance.synonyms),
  ].filter(Boolean))];
  return attribute;
}

function platformRelationship(raw: JsonObject, blockers: PublishBlocker[]): NormalizedRelationship | null {
  const relationship = firstText(raw.relationship, raw.relationship_key, raw.relationshipKey);
  const fromClass = firstText(raw.fromclass, raw.from_class, raw.fromClass);
  const toClass = firstText(raw.toclass, raw.to_class, raw.toClass);
  if (!relationship || !fromClass || !toClass) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_VIEW_INCOMPLETE",
      "平台正式关系读取结果缺少关系名或端点对象，不能据此判断关系差异。",
      "请由平台管理员核对本体读取接口与权限范围；本次未写入。");
    return null;
  }
  const normalized: NormalizedRelationship = {
    relationship,
    fromClass,
    toClass,
    description: firstText(raw.desc, raw.description),
    fromField: firstText(raw.fromField, raw.from_field),
    toField: firstText(raw.toField, raw.to_field),
    owner: text(raw.owner),
    synonyms: normalizeSynonyms(raw.synonyms),
    designDecisions: firstText(raw.designDecisions, raw.design_decisions),
    aliases: [],
    governanceSpecified: true,
  };
  normalized.aliases = [...new Set([
    normalized.relationship,
    normalized.description,
    ...synonymsOf(normalized.synonyms),
  ].filter(Boolean))];
  return normalized;
}

function normalizePlatformModel(
  objectTypes: unknown[],
  attributesRaw: unknown[],
  relationshipsRaw: unknown[],
  interfaceTypes: unknown[],
  counts: { objects: number; attributes: number; relationships: number },
): PlatformModel {
  const blockers: PublishBlocker[] = [];
  const objects: NormalizedObject[] = [];
  const attributes: NormalizedAttribute[] = [];
  const relationships: NormalizedRelationship[] = [];
  const objectCounts = new Map<string, { attributes?: number; relationships?: number }>();
  for (const raw of objectTypes) {
    const record = asRecord(raw);
    if (!record) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_VIEW_INCOMPLETE",
        "平台正式对象读取结果包含无法识别的条目。",
        "请由平台管理员核对本体读取接口；本次未写入。");
      continue;
    }
    const className = firstText(record.className, record.class_name);
    if (!className) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_VIEW_INCOMPLETE",
        "平台正式对象读取结果缺少技术名，不能据此判断对象差异。",
        "请由平台管理员核对本体读取接口；本次未写入。");
      continue;
    }
    const object: NormalizedObject = {
      className,
      showName: firstText(record.showName, record.displayLabel, className),
      description: firstText(record.classDesc, record.class_desc, record.description),
      aliases: [],
      governance: {
        owner: text(record.owner), synonyms: normalizeSynonyms(record.synonyms),
        modelTier: text(record.modelTier), coreLocked: bool(record.coreLocked),
        capabilityTags: text(record.capabilityTags), lifecycleNotes: text(record.lifecycleNotes),
        designDecisions: text(record.designDecisions),
      },
    };
    object.aliases = [...new Set([className, object.showName, ...synonymsOf(record.synonyms)].filter(Boolean))];
    objects.push(object);
    objectCounts.set(className, {
      attributes: typeof record.attributeCount === "number" ? record.attributeCount : undefined,
      relationships: typeof record.relationshipCount === "number" ? record.relationshipCount : undefined,
    });
  }
  for (const raw of attributesRaw) {
    const record = asRecord(raw);
    if (!record) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_VIEW_INCOMPLETE",
        "平台正式属性读取结果包含无法识别的条目。",
        "请由平台管理员核对本体读取接口；本次未写入。");
      continue;
    }
    const attribute = platformAttribute(record, firstText(record.className, record.class_name), blockers);
    if (attribute) attributes.push(attribute);
  }
  for (const raw of relationshipsRaw) {
    const record = asRecord(raw);
    if (!record) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_VIEW_INCOMPLETE",
        "平台正式关系读取结果包含无法识别的条目。",
        "请由平台管理员核对本体读取接口；本次未写入。");
      continue;
    }
    const relationship = platformRelationship(record, blockers);
    if (relationship) relationships.push(relationship);
  }
  const objectNames = new Set(objects.map(item => item.className));
  for (const attribute of attributes) {
    if (!objectNames.has(attribute.className)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_DATA_INCOMPLETE",
        `平台属性 ${attribute.className}.${attribute.name} 所属对象当前不可见，不能据此判断差异。`,
        "请核对当前用户的正式本体读取权限；本次未写入。");
    }
  }
  for (const relationship of relationships) {
    if (!objectNames.has(relationship.fromClass) || !objectNames.has(relationship.toClass)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_DATA_INCOMPLETE",
        `平台关系 ${relationship.relationship} 的端点对象当前不可见，不能据此判断差异。`,
        "请核对当前用户的正式本体读取权限；本次未写入。");
    }
  }
  for (const object of objects) {
    const expected = objectCounts.get(object.className);
    const actualAttributes = attributes.filter(item => item.className === object.className).length;
    const actualRelationships = relationships.filter(item =>
      item.fromClass === object.className || item.toClass === object.className).length;
    if (expected?.attributes === undefined || expected.relationships === undefined ||
        expected.attributes !== actualAttributes || expected.relationships !== actualRelationships) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_DATA_INCOMPLETE",
        `平台对象 ${object.className} 声明的属性或关系数量与可见列表不一致，不能据可见部分推断删除。`,
        "请核对当前用户的对象范围、权限和平台读取结果；本次未写入。");
    }
  }
  if (objects.length !== counts.objects || attributes.length !== counts.attributes || relationships.length !== counts.relationships) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_PLATFORM_DATA_INCOMPLETE",
      "平台正式本体总数与列表可见数量不一致，可能受权限范围或数据不完整影响；本次不推断删除。",
      "请使用完整对象范围的权限重新核对；本次未写入。");
  }
  checkUniqueDefinitions(objects, item => item.className, "平台对象", blockers);
  checkUniqueDefinitions(attributes, item => JSON.stringify([item.className, item.name]), "平台属性", blockers);
  checkUniqueDefinitions(relationships, item => item.relationship, "平台关系", blockers);
  checkAliasAmbiguities(objects, item => item.className, () => "objects", item => item.aliases, "平台对象", blockers);
  checkAliasAmbiguities(attributes, item => JSON.stringify([item.className, item.name]), item => item.className, item => item.aliases, "平台属性", blockers);
  checkAliasAmbiguities(relationships, item => item.relationship, () => "relationships", item => item.aliases, "平台关系", blockers);
  const normalized = { objects, attributes, relationships, interfaceTypes };
  return {
    ...normalized,
    counts,
    digest: stablePlatformDigest(normalized),
    complete: blockers.length === 0,
    blockers: dedupeBlockers(blockers),
  };
}

interface DraftRecord {
  projectId: number;
  ontologyId: number;
  source: { version: string; status: string; updatedAt: string; namespace: string; digest: string };
  model: DraftModel;
  rawModel: JsonObject;
}

function governanceHttpError(error: unknown, code: string, message: string): HttpError {
  if (error instanceof HttpError) {
    if (error.status === 401 || error.status === 403) {
      return new HttpError(error.status, "当前用户无权读取所选本体或平台正式定义，未写入任何内容", PLATFORM_ONTOLOGY_READ_FORBIDDEN);
    }
    if (error.status === 404) return new HttpError(409, message, code);
    if (error.status >= 500) return new HttpError(502, message, code);
  }
  return new HttpError(502, message, code);
}

async function readPlatformJson(host: PanelOperationHost, path: string, kind: "array" | "count"): Promise<unknown> {
  let response: Response;
  try {
    response = await host.request(`${DATA_QUERY_GATEWAY}${path}`, { method: "GET" });
  } catch {
    throw new HttpError(502, "平台正式本体读取失败，未写入任何内容", PLATFORM_ONTOLOGY_READ_FAILED);
  }
  if (response.status === 401 || response.status === 403) {
    throw new HttpError(response.status, "当前用户无权读取平台正式本体，未写入任何内容", PLATFORM_ONTOLOGY_READ_FORBIDDEN);
  }
  if (!response.ok) {
    throw new HttpError(502, "平台正式本体读取失败，未写入任何内容", PLATFORM_ONTOLOGY_READ_FAILED);
  }
  const value = await response.json().catch(() => null);
  if (kind === "array" && !Array.isArray(value)) {
    throw new HttpError(502, "平台正式本体读取结果不完整，未写入任何内容", PLATFORM_ONTOLOGY_READ_FAILED);
  }
  if (kind === "count") {
    const record = asRecord(value);
    if (!record || typeof record.total !== "number" || !Number.isInteger(record.total) || record.total < 0) {
      throw new HttpError(502, "平台正式本体计数读取结果不完整，未写入任何内容", PLATFORM_ONTOLOGY_READ_FAILED);
    }
  }
  return value;
}

async function readPlatformFormalOntology(host: PanelOperationHost): Promise<PlatformModel> {
  const [objectTypes, objectCount, attributes, attributeCount, relationships, relationshipCount, interfaceTypes] = await Promise.all([
    readPlatformJson(host, "/ontology/model/object-types", "array"),
    readPlatformJson(host, "/ontology/model/object-types?countOnly=true", "count"),
    readPlatformJson(host, "/ontology/model/attributes", "array"),
    readPlatformJson(host, "/ontology/model/attributes?countOnly=true", "count"),
    readPlatformJson(host, "/ontology/model/relationships", "array"),
    readPlatformJson(host, "/ontology/model/relationships?countOnly=true", "count"),
    readPlatformJson(host, "/ontology/model/interface-types", "array"),
  ]);
  const countValue = (value: unknown) => (value as { total: number }).total;
  return normalizePlatformModel(
    objectTypes as unknown[],
    attributes as unknown[],
    relationships as unknown[],
    interfaceTypes as unknown[],
    {
      objects: countValue(objectCount),
      attributes: countValue(attributeCount),
      relationships: countValue(relationshipCount),
    },
  );
}

async function governanceJson(
  host: PanelOperationHost,
  path: string,
  code: string,
  message: string,
  options: { query?: Record<string, string | undefined> } = {},
): Promise<unknown> {
  try {
    return await governanceApi(host.executor.owner, "GET", path, options);
  } catch (error) {
    throw governanceHttpError(error, code, message);
  }
}

async function readSelectedDraft(host: PanelOperationHost, ontologyId: number): Promise<DraftRecord> {
  if (!Number.isSafeInteger(ontologyId) || ontologyId <= 0) {
    throw new HttpError(400, "请明确选择要发布的格物本体，未写入任何内容", PLATFORM_ONTOLOGY_SELECTION_REQUIRED);
  }
  let session: Awaited<ReturnType<typeof governanceSession>>;
  try {
    session = await governanceSession(host.executor.owner);
  } catch (error) {
    throw governanceHttpError(error, PLATFORM_ONTOLOGY_SELECTION_INVALID, "未能确定当前域对应的数据治理项目，未写入任何内容");
  }
  const rows = await governanceJson(host, "/ontology/", PLATFORM_ONTOLOGY_SELECTION_INVALID,
    "未能读取当前项目的本体列表，未写入任何内容");
  if (!Array.isArray(rows)) {
    throw new HttpError(502, "本体列表读取结果不完整，未写入任何内容", PLATFORM_ONTOLOGY_READ_FAILED);
  }
  const sameId = rows.map(asRecord).filter((row): row is JsonObject => row !== null)
    .filter(row => Number(row.id) === ontologyId);
  if (sameId.length !== 1) {
    throw new HttpError(409,
      sameId.length > 1 ? "所选本体标识存在歧义，请刷新后重新选择；未写入任何内容" : "所选本体不在当前项目的可发布列表中，请刷新后重新选择；未写入任何内容",
      PLATFORM_ONTOLOGY_SELECTION_INVALID);
  }
  const selected = sameId[0]!;
  if (Number(selected.project_id) !== session.projectId) {
    throw new HttpError(409, "所选本体不属于当前域项目，未写入任何内容", PLATFORM_ONTOLOGY_SELECTION_INVALID);
  }
  const detail = asRecord(await governanceJson(host, `/ontology/${ontologyId}`, PLATFORM_ONTOLOGY_SELECTION_INVALID,
    "所选本体详情读取失败，未写入任何内容"));
  if (!detail || Number(detail.id) !== ontologyId || Number(detail.project_id) !== session.projectId) {
    throw new HttpError(409, "所选本体详情与当前域项目不一致，请刷新后重新选择；未写入任何内容", PLATFORM_ONTOLOGY_SELECTION_INVALID);
  }
  let modelRaw: unknown = detail.model_json ?? detail.graph;
  if (typeof modelRaw === "string") {
    try { modelRaw = JSON.parse(modelRaw) as unknown; } catch {
      throw new HttpError(409, "所选本体工作稿结构不可读取，未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
    }
  }
  const model = asRecord(modelRaw);
  if (!model) {
    throw new HttpError(409, "所选本体工作稿缺少可核对的结构数据，未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  const version = firstText(detail.version, selected.version);
  const status = firstText(detail.status, selected.status);
  const namespace = firstText(detail.namespace, selected.namespace, model.namespace);
  const updatedAt = firstText(detail.updated_at, selected.updated_at);
  if (firstText(selected.version) && firstText(detail.version) && firstText(selected.version) !== firstText(detail.version)) {
    throw new HttpError(409, "所选本体在列表与详情中的业务版本不一致，请刷新后重新选择；未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  if (firstText(selected.namespace) && firstText(detail.namespace) && firstText(selected.namespace) !== firstText(detail.namespace)) {
    throw new HttpError(409, "所选本体在列表与详情中的命名空间不一致，请刷新后重新选择；未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  if (firstText(selected.status) && firstText(detail.status) && firstText(selected.status) !== firstText(detail.status)) {
    throw new HttpError(409, "所选本体在列表与详情中的状态不一致，请刷新后重新选择；未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  if (!version) {
    throw new HttpError(409, "所选本体缺少业务版本标识，无法绑定本次确认；未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  if (text(model.version) && text(model.version) !== version) {
    throw new HttpError(409, "本体详情版本与工作稿快照版本不一致，请刷新后重新选择；未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  if (text(model.namespace) && namespace && text(model.namespace) !== namespace) {
    throw new HttpError(409, "本体详情命名空间与工作稿快照不一致，请刷新后重新选择；未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  if (text(model.status) && status && text(model.status) !== status) {
    throw new HttpError(409, "本体详情状态与工作稿快照不一致，请刷新后重新选择；未写入任何内容", PLATFORM_ONTOLOGY_DRAFT_INVALID);
  }
  const scope = { projectId: session.projectId, ontologyId, version, status, updatedAt, namespace };
  const normalized = normalizeDraftModel(model, scope);
  return {
    projectId: session.projectId,
    ontologyId,
    source: { version, status, updatedAt, namespace, digest: digest({ version, status, updatedAt, namespace, model }) },
    model: normalized,
    rawModel: model,
  };
}

const DEFINITION_KEY_PATTERN = /^(?:object|relationship):[A-Za-z_][A-Za-z0-9_]*$|^attribute:[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$/;

function asUnsettledOutcome(outcome: unknown): "in-flight" | "unknown" | null {
  if (outcome == null) return "in-flight";
  const record = asRecord(outcome);
  if (!record) return null;
  if (record.kind === "unknown") return "unknown";
  if (record.kind === "batch" && Array.isArray(record.items) && record.items.some(item =>
    asRecord(asRecord(item)?.outcome)?.kind === "unknown")) return "unknown";
  return null;
}

function publishIntentOntologyId(record: JsonObject): number | null {
  const call = asRecord(record.call);
  const input = asRecord(call?.input);
  const args = asArray(input?.args);
  const value = Number(args[0]);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

function parseStoredConfirmedBasis(value: unknown): PublishBasis | null {
  try {
    return parseConfirmedBasis(value);
  } catch {
    return null;
  }
}

function positivePublishRecord(row: PlatformOntologyPublishIntentRow): PositivePublishRecord | null {
  const raw = asRecord(row.intent);
  const outcome = asRecord(raw?.outcome);
  if (!raw || raw.dispatched !== true || raw.invalidated != null || outcome?.kind !== "success") return null;
  const result = asRecord(asRecord(outcome.data)?.result);
  if (result?.status !== "executed") return null;
  const verification = asRecord(result.verification);
  const attribution = asRecord(result.attribution);
  if (verification?.platformReadback !== true || attribution?.attributable !== true) return null;
  const basis = parseStoredConfirmedBasis(raw.basis);
  if (!basis || publishIntentOntologyId(raw) !== basis.ontologyId ||
      Number(result.projectId) !== basis.projectId || Number(result.ontologyId) !== basis.ontologyId) return null;
  if (attribution.basisDigest !== basis.basisDigest || !Array.isArray(attribution.definitionKeys)) return null;
  const definitionKeys = attribution.definitionKeys;
  if (definitionKeys.length === 0 || definitionKeys.some(key =>
    typeof key !== "string" || !DEFINITION_KEY_PATTERN.test(key))) return null;
  const uniqueKeys = [...new Set(definitionKeys)];
  if (uniqueKeys.length !== definitionKeys.length) return null;
  if (uniqueKeys.length !== basis.definitionKeys.length || uniqueKeys.some(key => !basis.definitionKeys.includes(key))) return null;
  return {
    intentId: String(row.id || raw.intentId || ""),
    projectId: basis.projectId,
    ontologyId: basis.ontologyId,
    definitionKeys: uniqueKeys.sort(),
    basisDigest: basis.basisDigest,
    sourceDigest: basis.sourceDigest,
  };
}

function positivePlanRecord(row: PlatformOntologyPublishIntentRow, platform?: PlatformModel | null): PositivePublishRecord | null {
  if (!platform) return null;
  const raw = asRecord(row.intent);
  const basis = parseStoredConfirmedBasis(raw?.basis);
  const plan = basis?.publishPlan;
  if (!raw || !basis || !plan || !validPublishPlan(plan) || plan.mode !== "staged" ||
      basis.planHash !== plan.hash || basis.projectId !== plan.projectId || basis.ontologyId !== plan.ontologyId ||
      basis.action === "stop") return null;
  const progress = raw.gewuPublishProgress == null ? null : parsePersistedPublishProgress(raw.gewuPublishProgress, plan);
  if (!progress || progress.completed.length === 0) return null;
  const completed = trustedReceiptCompletion(plan, progress);
  if (completed.length === 0) return null;
  const expectedByKey = new Map<string, Record<string, unknown> | null>();
  const owned = new Set<string>();
  for (const item of completed) {
    const step = plan.steps[item.index];
    if (!step) continue;
    for (const expected of step.expectedDefinitions) {
      if (expected.state !== "present" || !expected.value) continue;
      if (!expectedByKey.has(expected.key)) expectedByKey.set(expected.key, ownershipDefinitionValue(platform, expected.key));
      const current = expectedByKey.get(expected.key) ?? null;
      if (current && stableJson(current) === stableJson(expected.value)) owned.add(expected.key);
      else owned.delete(expected.key);
    }
  }
  if (owned.size === 0) return null;
  return {
    intentId: String(row.id || raw.intentId || ""),
    projectId: plan.projectId,
    ontologyId: plan.ontologyId,
    definitionKeys: [...owned].sort(),
    basisDigest: basis.basisDigest,
    sourceDigest: plan.sourceDigest,
  };
}

async function readPositivePublishAttribution(
  host: PanelOperationHost,
  projectId: number,
  ontologyId: number,
  ignoredIntentId?: string,
  platform?: PlatformModel | null,
): Promise<PositivePublishAttribution> {

  let rows: PlatformOntologyPublishIntentRow[];
  try {
    rows = await panelOperationStore.listPlatformOntologyPublishIntents(host.executor.owner);
  } catch {
    const blocker = issue(
      "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_UNAVAILABLE",
      "未能读取发布确认与未结算记录，无法排除同一本体仍有在途或结果未知的写入。本次只读核对，未写入任何内容。",
      "请等待操作存储恢复后重新读取；不要重复提交，系统不会自动重放。",
    );
    return {
      status: "incomplete",
      source: "positive-publish-confirmation",
      recordCount: 0,
      definitionKeys: [],
      conflictingKeys: [],
      unsettled: null,
      digest: digest({ projectId, ontologyId, status: "incomplete", historyQuery: "failed" }),
      blockers: [blocker],
    };
  }
  const positive: PositivePublishRecord[] = [];
  const unsettled: UnsettledPublishIntent[] = [];
  let unrecognizedUnsettled: UnsettledPublishIntent | null = null;
  let incomplete = false;
  for (const row of rows) {
    const raw = asRecord(row.intent);
    const rowIntentId = String(row.id || raw?.intentId || "");
    if (ignoredIntentId && rowIntentId === ignoredIntentId) continue;
    if (!raw) {
      incomplete = true;
      unrecognizedUnsettled ??= { intentId: rowIntentId, state: "unknown" };
      continue;
    }
    const operation = asRecord(raw.operation);
    if (operation?.handlerRef !== "gewu.publishPlatformOntology") continue;
    if (raw.dispatched !== true || raw.invalidated != null) continue;
    const basis = parseStoredConfirmedBasis(raw.basis);
    const callOntologyId = publishIntentOntologyId(raw);
    const targetOntologyId = basis?.ontologyId ?? callOntologyId;
    const targetProjectId = basis?.projectId ?? null;
    const sameTarget = targetOntologyId === ontologyId && (targetProjectId == null || targetProjectId === projectId);
    const state = asUnsettledOutcome(raw.outcome);
    const stagedPlan = Boolean(basis?.publishPlan);
    if (state !== null && raw.writeResolution == null && !stagedPlan) {
      if (sameTarget) unsettled.push({ intentId: String(row.id || raw.intentId || ""), state });
      else if (targetOntologyId == null) unrecognizedUnsettled ??= { intentId: String(row.id || raw.intentId || ""), state };
      continue;
    }
    if (raw.outcome == null) {
      if (targetOntologyId == null) incomplete = true;
      continue;
    }
    const outcome = asRecord(raw.outcome);
    const planRecord = positivePlanRecord(row, platform);
    if (!outcome || outcome.kind !== "success") {
      if (planRecord) positive.push(planRecord);
      continue;
    }
    const record = stagedPlan ? planRecord : positivePublishRecord(row);
    if (!record) {
      const result = asRecord(asRecord(outcome.data)?.result);
      const attribution = asRecord(result?.attribution);
      if (!stagedPlan && (result?.status === "executed" || attribution?.attributable === true)) incomplete = true;
      continue;
    }
    positive.push(record);
  }
  const claims = new Map<string, Set<string>>();
  for (const record of positive) {
    const ownerKey = `${record.projectId}:${record.ontologyId}`;
    for (const key of record.definitionKeys) {
      const set = claims.get(key) ?? new Set<string>();
      set.add(ownerKey);
      claims.set(key, set);
    }
  }
  const currentOwner = `${projectId}:${ontologyId}`;
  const current = positive.filter(record => record.projectId === projectId && record.ontologyId === ontologyId);
  const conflictingKeys = [...claims.entries()]
    .filter(([, owners]) => owners.has(currentOwner) && owners.size > 1)
    .map(([key]) => key)
    .sort();
  const definitionKeys = [...new Set(current.flatMap(record => record.definitionKeys))]
    .filter(key => !conflictingKeys.includes(key))
    .sort();
  const unsettledTarget = unsettled[0] ?? null;
  const blockers: PublishBlocker[] = [];
  if (unsettledTarget) {
    blockers.push(issue(
      "PLATFORM_ONTOLOGY_PUBLISH_UNSETTLED",
      `存在未结算的本体发布（原意图 ${unsettledTarget.intentId}，状态 ${unsettledTarget.state}）。请先只读核对平台正式本体，不要重复提交；系统不会自动重放或结清，未写入任何内容。`,
      "请核对当前平台正式定义、工作稿和原意图回执；确认后再决定后续操作。",
    ));
  }
  if (unrecognizedUnsettled) {
    blockers.push(issue(
      "PLATFORM_ONTOLOGY_PUBLISH_UNSETTLED_UNRECOGNIZED",
      `存在无法识别目标本体的未结算发布记录（原意图 ${unrecognizedUnsettled.intentId}，状态 ${unrecognizedUnsettled.state}），无法排除它属于当前本体。请先只读核对平台正式本体，不要重复提交；系统不会自动重放或结清，未写入任何内容。`,
      "请核对操作记录与当前平台正式定义；确认归属前保持阻止。",
    ));
  }
  const status: PositivePublishAttribution["status"] = incomplete || unrecognizedUnsettled
    ? "incomplete" : current.length ? "verified" : "unavailable";
  const visibleUnsettled = unsettledTarget ?? unrecognizedUnsettled;
  return {
    status,
    source: "positive-publish-confirmation",
    recordCount: current.length,
    definitionKeys: status === "verified" ? definitionKeys : [],
    conflictingKeys,
    unsettled: visibleUnsettled,
    digest: digest({
      projectId, ontologyId, status, conflictingKeys,
      records: current.map(record => ({ intentId: record.intentId, basisDigest: record.basisDigest, definitionKeys: record.definitionKeys })),
      unsettled: visibleUnsettled,
    }),
    blockers,
  };
}

function diffCounts(diff: PlatformOntologyPublishDiff) {
  return {
    added: diff.objects.added.length + diff.attributes.added.length + diff.relationships.added.length,
    modified: diff.objects.modified.length + diff.attributes.modified.length + diff.relationships.modified.length,
    removed: diff.objects.removed.length + diff.attributes.removed.length + diff.relationships.removed.length,
    unattributed: diff.objects.unattributed.length + diff.attributes.unattributed.length + diff.relationships.unattributed.length,
  };
}

function sampleNames<T>(items: readonly T[], nameOf: (item: T) => string): string {
  const names = items.slice(0, 5).map(nameOf).filter(Boolean);
  return names.length ? `：${names.join("、")}${items.length > names.length ? ` 等 ${items.length} 项` : ""}` : "";
}

function diffSummary(diff: PlatformOntologyPublishDiff, constraintsUnknown: number): string {
  const segments: string[] = [];
  if (diff.objects.added.length) segments.push(`新增对象${diff.objects.added.length}${sampleNames(diff.objects.added, item => item.className)}`);
  if (diff.objects.modified.length) segments.push(`修改对象${diff.objects.modified.length}${sampleNames(diff.objects.modified, item => item.className)}`);
  if (diff.objects.removed.length) segments.push(`正向发布记录中删除对象${diff.objects.removed.length}${sampleNames(diff.objects.removed, item => item.className)}`);
  if (diff.objects.unattributed.length) segments.push(`平台未归属对象${diff.objects.unattributed.length}${sampleNames(diff.objects.unattributed, item => item.className)}`);
  if (diff.attributes.added.length) segments.push(`新增属性${diff.attributes.added.length}${sampleNames(diff.attributes.added, item => `${item.className}.${item.name}`)}`);
  if (diff.attributes.modified.length) segments.push(`修改属性${diff.attributes.modified.length}${sampleNames(diff.attributes.modified, item => `${item.className}.${item.name}`)}`);
  if (diff.attributes.removed.length) segments.push(`正向发布记录中删除属性${diff.attributes.removed.length}`);
  if (diff.attributes.unattributed.length) segments.push(`平台未归属属性${diff.attributes.unattributed.length}`);
  if (diff.relationships.added.length) segments.push(`新增关系${diff.relationships.added.length}${sampleNames(diff.relationships.added, item => item.relationship)}`);
  if (diff.relationships.modified.length) segments.push(`修改关系${diff.relationships.modified.length}${sampleNames(diff.relationships.modified, item => item.relationship)}`);
  if (diff.relationships.removed.length) segments.push(`正向发布记录中删除关系${diff.relationships.removed.length}`);
  if (diff.relationships.unattributed.length) segments.push(`平台未归属关系${diff.relationships.unattributed.length}`);
  segments.push(`约束未知（草稿声明 ${constraintsUnknown} 项，平台读取接口不提供可比对契约）`);
  return segments.join("；");
}

function checkCrossAliasAmbiguities(draft: DraftModel, platform: PlatformModel, blockers: PublishBlocker[]): void {
  checkAliasAmbiguities(
    [...platform.objects, ...draft.objects],
    item => item.className,
    () => "objects",
    item => item.aliases,
    "对象（含工作稿与平台）",
    blockers,
  );
  checkAliasAmbiguities(
    [...platform.attributes, ...draft.attributes],
    item => JSON.stringify([item.className, item.name]),
    item => item.className,
    item => item.aliases,
    "属性（含工作稿与平台）",
    blockers,
  );
  checkAliasAmbiguities(
    [...platform.relationships, ...draft.relationships],
    item => item.relationship,
    () => "relationships",
    item => item.aliases,
    "关系（含工作稿与平台）",
    blockers,
  );
}

function expectedCreatedObject(object: NormalizedObject): NormalizedObject {
  return { ...object, aliases: [object.className, object.showName] };
}

function expectedCreatedPrimaryKey(className: string, attribute: NormalizedAttribute): NormalizedAttribute {
  return {
    className,
    name: attribute.name,
    showName: attribute.name,
    type: "varchar",
    description: "",
    enabled: true,
    primaryKey: true,
    businessKey: false,
    options: [],
    governance: { owner: "", synonyms: "", businessValue: "", exposureRule: "", retirementCondition: "", designDecisions: "" },
    aliases: [attribute.name],
    businessKeySpecified: true,
    optionsSpecified: true,
    governanceSpecified: true,
  };
}

function expectedCreatedAttribute(attribute: NormalizedAttribute): NormalizedAttribute {
  return {
    ...attribute,
    aliases: attribute.aliases,
    businessKeySpecified: true,
    optionsSpecified: true,
    governanceSpecified: true,
  };
}

function expectedPostPlatformDigest(platform: PlatformModel, diff: PlatformOntologyPublishDiff, plan: Omit<WritePlan, "basis">): string {
  const objects = [...platform.objects];
  const attributes = [...platform.attributes];
  const relationships = [...platform.relationships];
  if (plan.kind === "create_object") {
    const object = diff.objects.added[0];
    const primaryKey = diff.attributes.added[0];
    if (object && primaryKey) {
      objects.push(expectedCreatedObject(object));
      attributes.push(expectedCreatedPrimaryKey(object.className, primaryKey));
    }
  } else if (plan.kind === "create_attribute") {
    const attribute = diff.attributes.added[0];
    if (attribute) attributes.push(expectedCreatedAttribute(attribute));
  } else if (plan.kind === "create_relationship") {
    const relationship = diff.relationships.added[0];
    if (relationship) relationships.push({ ...relationship });
  }
  return stablePlatformDigest({ objects, attributes, relationships, interfaceTypes: platform.interfaceTypes });
}

function primaryKeyAcceptableForObjectCreate(attribute: NormalizedAttribute): boolean {
  return attribute.primaryKey && attribute.enabled && attribute.type === "varchar" &&
    attribute.showName === attribute.name && attribute.description === "" && !attribute.businessKey &&
    attribute.options.length === 0 &&
    Object.values(attribute.governance).every(value => !text(value));
}

function bodyDigest(body: JsonObject | null): string {
  return digest(body);
}

type CreatedReceiptCheck = { ok: true; reason: null } | { ok: false; reason: string };

function receiptFailure(reason: string): CreatedReceiptCheck {
  return { ok: false, reason };
}

function receiptStringEquals(record: JsonObject, key: string, expected: string): boolean {
  return typeof record[key] === "string" && record[key] === expected;
}

function receiptBooleanEquals(record: JsonObject, key: string, expected: boolean): boolean {
  return typeof record[key] === "boolean" && record[key] === expected;
}

function receiptIntegerEquals(record: JsonObject, key: string, expected: number): boolean {
  return typeof record[key] === "number" && Number.isInteger(record[key]) && record[key] === expected;
}

function validateCreatedReceipt(plan: WritePlan, value: unknown): CreatedReceiptCheck {
  const receipt = asRecord(value);
  const body = asRecord(plan.body);
  if (!receipt) return receiptFailure("not_an_object");
  if (!body) return receiptFailure("missing_request_body");
  if (plan.kind === "create_object") {
    const className = text(body.className);
    const primaryKeyName = text(body.primaryKeyName);
    const showName = text(body.showName);
    const classDesc = text(body.classDesc);
    if (!className || !primaryKeyName) return receiptFailure("missing_request_identity");
    if (!receiptStringEquals(receipt, "className", className) ||
        !receiptStringEquals(receipt, "showName", showName) ||
        !receiptStringEquals(receipt, "classDesc", classDesc)) return receiptFailure("object_identity_mismatch");
    if (!receiptIntegerEquals(receipt, "attributeCount", 1) ||
        !receiptIntegerEquals(receipt, "businessKeyCount", 0) ||
        !receiptIntegerEquals(receipt, "relationshipCount", 0)) return receiptFailure("object_counts_mismatch");
    const primaryKey = asRecord(receipt.primaryKey);
    if (!primaryKey || primaryKey.status !== "ok" || !receiptIntegerEquals(primaryKey, "count", 1) ||
        !receiptStringEquals(primaryKey, "name", primaryKeyName) ||
        !receiptStringEquals(primaryKey, "showName", primaryKeyName)) return receiptFailure("primary_key_mismatch");
    const searchable = receipt.searchableAttributes;
    if (!Array.isArray(searchable) || searchable.some(item => typeof item !== "string") ||
        !searchable.includes(primaryKeyName)) return receiptFailure("searchable_attributes_mismatch");
    return { ok: true, reason: null };
  }
  if (plan.kind === "create_attribute") {
    const expectedStrings: Array<[string, string]> = [
      ["className", text(body.className)], ["name", text(body.name)], ["showName", text(body.showName)],
      ["type", text(body.type)], ["attrDesc", text(body.attrDesc)], ["owner", text(body.owner)],
      ["synonyms", text(body.synonyms)], ["businessValue", text(body.businessValue)],
      ["exposureRule", text(body.exposureRule)], ["retirementCondition", text(body.retirementCondition)],
      ["designDecisions", text(body.designDecisions)],
    ];
    if (!expectedStrings[0]![1] || !expectedStrings[1]![1]) return receiptFailure("missing_request_identity");
    for (const [key, expected] of expectedStrings) {
      if (!receiptStringEquals(receipt, key, expected)) return receiptFailure("attribute_" + key + "_mismatch");
    }
    if (!receiptBooleanEquals(receipt, "enable", body.enable === true) ||
        !receiptBooleanEquals(receipt, "businessKey", body.businessKey === true) ||
        !receiptBooleanEquals(receipt, "primaryKey", body.primaryKey === true)) return receiptFailure("attribute_flags_mismatch");
    if (stableJson(normalizedOptions(receipt.options)) !== stableJson(normalizedOptions(body.options))) {
      return receiptFailure("attribute_options_mismatch");
    }
    return { ok: true, reason: null };
  }
  if (plan.kind === "create_relationship") {
    const expectedStrings: Array<[string, string]> = [
      ["relationship", text(body.relationship)], ["fromclass", text(body.fromclass)],
      ["toclass", text(body.toclass)], ["desc", text(body.desc)],
      ["fromField", text(body.fromField)], ["toField", text(body.toField)],
      ["owner", text(body.owner)], ["synonyms", text(body.synonyms)], ["designDecisions", text(body.designDecisions)],
    ];
    if (!expectedStrings[0]![1] || !expectedStrings[1]![1] || !expectedStrings[2]![1]) {
      return receiptFailure("missing_request_identity");
    }
    for (const [key, expected] of expectedStrings) {
      if (!receiptStringEquals(receipt, key, expected)) return receiptFailure("relationship_" + key + "_mismatch");
    }
    if (typeof receipt.fromShowName !== "string" || typeof receipt.toShowName !== "string") {
      return receiptFailure("relationship_labels_missing");
    }
    return { ok: true, reason: null };
  }
  return receiptFailure("unsupported_create_plan");
}

function validateStepReceipt(step: PublishStep, value: unknown): CreatedReceiptCheck {
  if (step.kind === "append_json_rule") {
    const success = asRecord(value)?.success;
    return success === true ? { ok: true, reason: null } : receiptFailure(success === false ? "schema_refused" : "schema_unverified");
  }
  if (step.kind === "create_object" || step.kind === "create_attribute" || step.kind === "create_relationship") {
    const writePlan: WritePlan = {
      kind: step.kind, operation: step.operation, path: step.path, body: step.body,
      addedKeys: step.definitionKeys, summary: step.summary, basis: null,
    };
    return validateCreatedReceipt(writePlan, value);
  }
  const receipt = asRecord(value);
  const body = asRecord(step.body);
  if (!receipt) return receiptFailure("not_an_object");
  if (!body) return receiptFailure("missing_request_body");
  if (step.kind === "update_object") {
    if (!receiptStringEquals(receipt, "className", text(body.className)) ||
        !receiptStringEquals(receipt, "showName", text(body.showName)) ||
        !receiptStringEquals(receipt, "classDesc", text(body.classDesc))) return receiptFailure("object_identity_mismatch");
    for (const key of ["owner", "synonyms", "modelTier", "capabilityTags", "lifecycleNotes", "designDecisions"]) {
      if (receipt[key] !== undefined && !receiptStringEquals(receipt, key, text(body[key]))) return receiptFailure("object_governance_mismatch");
    }
    if (!asRecord(receipt.primaryKey) || !Number.isInteger(receipt.attributeCount) ||
        !Number.isInteger(receipt.businessKeyCount) || !Number.isInteger(receipt.relationshipCount) ||
        !Array.isArray(receipt.searchableAttributes)) return receiptFailure("object_view_incomplete");
    return { ok: true, reason: null };
  }
  if (step.kind === "update_attribute") {
    for (const key of ["className", "name", "showName", "attrDesc", "owner", "synonyms", "businessValue", "exposureRule",
      "retirementCondition", "designDecisions"]) {
      if (!receiptStringEquals(receipt, key, text(body[key]))) return receiptFailure("attribute_" + key + "_mismatch");
    }
    if (typeof receipt.type !== "string" || !receiptBooleanEquals(receipt, "enable", body.enable === true) ||
        !receiptBooleanEquals(receipt, "businessKey", body.businessKey === true) ||
        !receiptBooleanEquals(receipt, "primaryKey", body.primaryKey === true)) return receiptFailure("attribute_shape_mismatch");
    if (stableJson(normalizedOptions(receipt.options)) !== stableJson(normalizedOptions(body.options))) {
      return receiptFailure("attribute_options_mismatch");
    }
    return { ok: true, reason: null };
  }
  if (step.kind === "update_relationship") {
    for (const key of ["relationship", "desc", "fromField", "toField", "owner", "synonyms", "designDecisions"]) {
      if (!receiptStringEquals(receipt, key, text(body[key]))) return receiptFailure("relationship_" + key + "_mismatch");
    }
    if (typeof receipt.fromclass !== "string" || typeof receipt.toclass !== "string" ||
        typeof receipt.fromShowName !== "string" || typeof receipt.toShowName !== "string") {
      return receiptFailure("relationship_shape_mismatch");
    }
    return { ok: true, reason: null };
  }
  if (step.kind === "delete_relationship" || step.kind === "delete_attribute") {
    return Object.keys(receipt).length === 0 ? { ok: true, reason: null } : receiptFailure("delete_receipt_not_empty");
  }
  if (step.kind === "delete_object") {
    if (!Array.isArray(receipt.relationships) || receipt.relationships.some(item => typeof item !== "string")) {
      return receiptFailure("delete_object_receipt_invalid");
    }
    return receipt.relationships.length === 0 ? { ok: true, reason: null } : receiptFailure("delete_object_cascade_not_empty");
  }
  return receiptFailure("unsupported_step_kind");
}
async function readReceiptBody(response: Response): Promise<{ ok: true; value: unknown } | { ok: false; reason: string }> {
  let raw: string;
  try {
    raw = await response.text();
  } catch {
    return { ok: false, reason: "body_read_failed" };
  }
  if (!raw.trim()) return { ok: false, reason: "empty_body" };
  try {
    return { ok: true, value: JSON.parse(raw) as unknown };
  } catch {
    return { ok: false, reason: "invalid_json" };
  }
}

const DEFINITE_REFUSAL_STATUSES = new Set([400, 401, 403, 404, 405, 409, 410, 422]);

function buildBasis(
  projectId: number,
  ontologyId: number,
  source: DraftRecord,
  platform: PlatformModel,
  attribution: PositivePublishAttribution,
  diff: PlatformOntologyPublishDiff,
  plan: Omit<WritePlan, "basis">,
): PublishBasis {
  const changeSetDigest = digest({
    kind: plan.kind,
    operation: plan.operation,
    path: plan.path,
    bodyDigest: bodyDigest(plan.body),
    addedKeys: plan.addedKeys,
  });
  const expectedAfter = expectedPostPlatformDigest(platform, diff, plan);
  const basis = {
    version: 1 as const,
    projectId,
    ontologyId,
    sourceVersion: source.source.version,
    sourceDigest: source.source.digest,
    platformDigest: platform.digest,
    attributionDigest: attribution.digest,
    changeSetDigest,
    expectedPostPlatformDigest: expectedAfter,
    definitionKeys: [...plan.addedKeys],
  };
  return {
    ...basis,
    basisDigest: digest(basis),
  };
}

function planStepMeta(kind: PublishStepKind): { operation: string; path: string; destructive: boolean; label: string } {
  switch (kind) {
    case "append_json_rule": return { operation: "appendOntologyRule", path: "/admin/setSchema", destructive: false, label: "追加本体定义" };
    case "create_object": return { operation: "createObjectType", path: "/ontology/model/object-type/create", destructive: false, label: "创建对象及其默认主键" };
    case "create_attribute": return { operation: "createAttribute", path: "/ontology/model/attribute/create", destructive: false, label: "追加属性" };
    case "create_relationship": return { operation: "createRelationship", path: "/ontology/model/relationship/create", destructive: false, label: "追加关系" };
    case "update_object": return { operation: "updateObjectType", path: "/ontology/model/object-type/update", destructive: true, label: "修改对象" };
    case "update_attribute": return { operation: "updateAttribute", path: "/ontology/model/attribute/update", destructive: true, label: "修改属性" };
    case "update_relationship": return { operation: "updateRelationship", path: "/ontology/model/relationship/update", destructive: true, label: "修改关系" };
    case "delete_relationship": return { operation: "deleteRelationship", path: "/ontology/model/relationship/delete", destructive: true, label: "删除关系" };
    case "delete_attribute": return { operation: "deleteAttribute", path: "/ontology/model/attribute/delete", destructive: true, label: "删除属性" };
    case "delete_object": return { operation: "deleteObjectType", path: "/ontology/model/object-type/delete", destructive: true, label: "删除对象" };
  }
}

function clonePlatformModelForPlan(platform: PlatformModel): PlatformModel {
  return {
    objects: platform.objects.map(item => ({ ...item, aliases: [...item.aliases] })),
    attributes: platform.attributes.map(item => ({
      ...item, options: [...item.options], governance: { ...item.governance }, aliases: [...item.aliases],
    })),
    relationships: platform.relationships.map(item => ({ ...item, aliases: [...item.aliases] })),
    interfaceTypes: platform.interfaceTypes.map(item => item && typeof item === "object" ? JSON.parse(JSON.stringify(item)) : item),
    counts: { ...platform.counts },
    digest: platform.digest,
    complete: platform.complete,
    blockers: [...platform.blockers],
  };
}

function applyPlanStepToModel(model: PlatformModel, kind: PublishStepKind, body: JsonObject, draft: DraftModel): void {
  if (kind === "create_object") {
    const object = draft.objects.find(item => item.className === text(body.className));
    const primaryKey = draft.attributes.find(item => item.className === text(body.className) && item.name === text(body.primaryKeyName));
    if (object && primaryKey) {
      model.objects.push(expectedCreatedObject(object));
      model.attributes.push(expectedCreatedPrimaryKey(object.className, primaryKey));
    }
    return;
  }
  if (kind === "create_attribute") {
    const attribute = draft.attributes.find(item => item.className === text(body.className) && item.name === text(body.name));
    if (attribute) model.attributes.push(expectedCreatedAttribute(attribute));
    return;
  }
  if (kind === "create_relationship") {
    const relationship = draft.relationships.find(item => item.relationship === text(body.relationship));
    if (relationship) model.relationships.push({ ...relationship, aliases: [...relationship.aliases] });
    return;
  }
  if (kind === "update_object") {
    const className = text(body.className);
    const current = model.objects.find(item => item.className === className);
    if (current) {
      current.showName = text(body.showName);
      current.description = text(body.classDesc);
    }
    return;
  }
  if (kind === "update_attribute") {
    const className = text(body.className);
    const name = text(body.name);
    const current = model.attributes.find(item => item.className === className && item.name === name);
    const draftAttribute = draft.attributes.find(item => item.className === className && item.name === name);
    if (current) {
      current.showName = text(body.showName);
      current.description = text(body.attrDesc);
      current.enabled = body.enable === true;
      current.businessKey = body.businessKey === true;
      current.primaryKey = body.primaryKey === true;
      if (Array.isArray(body.options)) current.options = normalizedOptions(body.options);
      if (draftAttribute) current.aliases = [...draftAttribute.aliases];
      current.governance = {
        owner: text(body.owner), synonyms: text(body.synonyms), businessValue: text(body.businessValue),
        exposureRule: text(body.exposureRule), retirementCondition: text(body.retirementCondition),
        designDecisions: text(body.designDecisions),
      };
    }
    return;
  }
  if (kind === "update_relationship") {
    const relationship = text(body.relationship);
    const current = model.relationships.find(item => item.relationship === relationship);
    const draftRelationship = draft.relationships.find(item => item.relationship === relationship);
    if (current) {
      current.description = text(body.desc);
      current.fromField = text(body.fromField);
      current.toField = text(body.toField);
      current.owner = text(body.owner);
      current.synonyms = normalizeSynonyms(body.synonyms);
      current.designDecisions = text(body.designDecisions);
      if (draftRelationship) current.aliases = [...draftRelationship.aliases];
    }
    return;
  }
  if (kind === "delete_relationship") {
    const relationship = text(body.relationship);
    model.relationships = model.relationships.filter(item => item.relationship !== relationship);
    return;
  }
  if (kind === "delete_attribute") {
    const className = text(body.className);
    const name = text(body.name);
    model.attributes = model.attributes.filter(item => !(item.className === className && item.name === name));
    return;
  }
  if (kind === "delete_object") {
    const className = text(body.className);
    model.objects = model.objects.filter(item => item.className !== className);
    model.attributes = model.attributes.filter(item => item.className !== className);
    model.relationships = model.relationships.filter(item => item.fromClass !== className && item.toClass !== className);
  }
}

function planStepId(index: number, kind: PublishStepKind, definitionKeys: readonly string[]): string {
  return `step-${String(index + 1).padStart(3, "0")}-${kind}-${digest({ definitionKeys, kind }).slice(0, 10)}`;
}
function buildPublishPlanBasis(
  projectId: number,
  ontologyId: number,
  source: DraftRecord,
  platform: PlatformModel,
  attribution: PositivePublishAttribution,
  plan: PublishPlan,
  action: "start" | "resume" | "stop",
  attempt: number,
  confirmedPlatformDigest: string,
): PublishBasis {
  const basis = {
    version: 1 as const,
    projectId,
    ontologyId,
    sourceVersion: source.source.version,
    sourceDigest: source.source.digest,
    platformDigest: confirmedPlatformDigest,
    attributionDigest: attribution.digest,
    changeSetDigest: plan.hash,
    expectedPostPlatformDigest: plan.steps.at(-1)?.afterDigest ?? platform.digest,
    definitionKeys: [...plan.definitionKeys],
    planHash: plan.hash,
    publishPlan: plan,
    action,
    attempt,
  };
  return { ...basis, basisDigest: digest(basis) };
}
function targetAttributionIssue(
  attribution: PositivePublishAttribution,
  key: string,
  label: string,
): PublishBlocker | null {
  if (attribution.conflictingKeys.includes(key)) {
    return issue("PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_CONFLICT",
      `平台${label}同时存在多个本体或项目的正向发布归属记录，无法安全认定为本轮追加目标。`,
      "请先核对平台定义的来源、项目/本体绑定与权限；本次未写入任何内容。");
  }
  if (attribution.status !== "verified" || !attribution.definitionKeys.includes(key)) {
    return issue("PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_REQUIRED",
      `平台存在同名的${label}，但缺少当前域、项目和本体的正向发布确认与正式回读记录，不能把它当作本次追加目标。`,
      "请先核对平台定义的归属、绑定和权限；无法确认时不会追加或自动删除，本次未写入任何内容。");
  }
  return null;
}

// /admin/setSchema replaces the domain rule. Never send a draft as the entire
// rule. Read the raw, permission-scoped metadata (not just getSchema, which
// omits governance fields) and reject anything its Java importer would drop.
interface RuleSnapshot {
  datasetDesc?: unknown;
  classList: string[];
  classDefs: Array<JsonObject & { name: string; attrs: JsonObject[] }>;
  relationshipDefs: Record<string, JsonObject>;
  interfaceList: unknown[];
  interfaceDefs: unknown[];
  interfaceImplementations: unknown[];
}

function ruleGuard(ok: unknown): asserts ok {
  if (!ok) throw new Error("JSONRule cannot be round-tripped safely");
}

function ruleRecord(value: unknown, keys: string): JsonObject {
  const record = asRecord(value);
  const allowed = new Set(keys.split(" "));
  ruleGuard(record && Object.keys(record).every(key => allowed.has(key)));
  return record;
}

function readRuleSnapshot(value: unknown, platform: PlatformModel): RuleSnapshot {
  const raw = ruleRecord(value, "datasetdesc classlist classDef relationship_rule interfaceList interfaceDefs interfaceImplementations");
  ruleGuard(platform.complete && Array.isArray(raw.classlist) && Array.isArray(raw.classDef));
  const relations = asRecord(raw.relationship_rule);
  ruleGuard(relations);
  const relationshipDefs = Object.fromEntries(Object.entries(relations).map(([key, item]) => {
    const { fromclass, toclass, fromdesc, todesc, ...rest } = ruleRecord(item,
      "fromclass toclass fromdesc todesc desc fromField toField type linkTable linkTableFromField linkTableToField");
    ruleGuard(!fromdesc && !todesc && typeof fromclass === "string" && typeof toclass === "string");
    // Java materializes both omitted join fields as null for a semantic edge.
    // Preserve real joins, asymmetric values and all other rule metadata.
    if (rest.fromField === null && rest.toField === null) {
      delete rest.fromField;
      delete rest.toField;
    }
    return [key, { ...rest, fromClass: fromclass, toClass: toclass }];
  }));
  const attributes: JsonObject[] = [];
  const classDefs = raw.classDef.map(item => {
    const c = ruleRecord(item, "className showName classDesc classToCard instanceToCard attrs displayLabel primaryKeyField");
    ruleGuard(typeof c.className === "string" && Array.isArray(c.attrs));
    const attrs = c.attrs.map(item => {
      const { attrDesc, bizzkey, ...rest } = ruleRecord(item,
        "name showName attrDesc type bizzkey enable primaryKey options indicators");
      if (rest.indicators != null) {
        ruleGuard(Array.isArray(rest.indicators));
        for (const indicator of rest.indicators) ruleRecord(indicator, "name desc unit");
      }
      attributes.push({ ...rest, attrDesc, bizzkey, className: c.className });
      return { ...rest, desc: attrDesc, bizzKey: bizzkey };
    });
    return { name: c.className, showName: c.showName, desc: c.classDesc, classToCard: c.classToCard,
      instanceToCard: c.instanceToCard, attrs };
  });
  ruleGuard(stableJson(classDefs.map(c => c.name).sort()) === stableJson([...raw.classlist].sort()));
  const edges = Object.entries(relationshipDefs).map(([relationship, def]) => ({ ...def, relationship }));
  const objects = classDefs.map(c => ({ className: c.name, showName: c.showName, classDesc: c.desc,
    attributeCount: c.attrs.length, relationshipCount: edges.filter(r => r.fromClass === c.name || r.toClass === c.name).length }));
  const actual = normalizePlatformModel(objects, attributes, edges, platform.interfaceTypes, platform.counts);
  ruleGuard(actual.complete && actual.digest === platform.digest);
  const { interfaceList = [], interfaceDefs = [], interfaceImplementations = [] } = raw;
  ruleGuard(Array.isArray(interfaceList) && Array.isArray(interfaceDefs) && Array.isArray(interfaceImplementations));
  return { datasetDesc: raw.datasetdesc, classList: [...raw.classlist], classDefs, relationshipDefs,
    interfaceList, interfaceDefs, interfaceImplementations };
}

// Read-only display for an unresolved append. EpistemeSchema.addRelationships may
// add a reference pair for each new business class on restart. Never use this
// projection for write preconditions, receipt verification, retries or ownership.
function matchesCurrentAppend(rule: RuleSnapshot, platform: PlatformModel, step: PublishStep): boolean {
  if (platform.digest === step.afterDigest) return digest(rule) === step.body.afterRule;
  const mention = rule.classDefs.find(c => c.name === "episteme_mention");
  if (!mention) return false;
  const added = new Set(step.definitionKeys);
  const fields = new Set<string>();
  const edges = new Set<string>();
  const attrs = new Map(mention.attrs.map(a => [a.name, a]));
  for (const c of rule.classDefs) {
    if (!added.has("object:" + c.name) || c.name.startsWith("episteme_") || c.name.startsWith("platform:")) continue;
    const field = "ref_" + createHash("sha256").update(c.name).digest("hex").slice(0, 16);
    const edge = "episteme_business_" + field;
    const label = text(c.showName) || c.name;
    const primary = c.attrs.find(a => a.enable !== false && a.primaryKey === true)?.name ?? "id";
    const attribute = attrs.get(field);
    if (!attribute || stableJson(attribute) !== stableJson({ name: field, showName: "关联" + label,
      type: "varchar", enable: true, primaryKey: false, desc: null, bizzKey: null })) return false;
    if (stableJson(rule.relationshipDefs[edge]) !== stableJson({ fromClass: mention.name, fromField: field,
      toClass: c.name, toField: primary, desc: "知识提及关联" + label })) return false;
    fields.add(field);
    edges.add(edge);
  }
  if (!fields.size) return false;
  // Require BOTH original digests. Any other metadata or business drift fails closed.
  const projected = {
    ...platform,
    attributes: platform.attributes.filter(a => a.className !== mention.name || !fields.has(a.name)),
    relationships: platform.relationships.filter(r => !edges.has(r.relationship)),
  };
  return stablePlatformDigest(projected) === step.afterDigest && digest({
    ...rule,
    classDefs: rule.classDefs.map(c => c !== mention ? c : { ...c, attrs: c.attrs.filter(a => !fields.has(String(a.name))) }),
    relationshipDefs: Object.fromEntries(Object.entries(rule.relationshipDefs).filter(([key]) => !edges.has(key))),
  }) === step.body.afterRule;
}

async function readScopedRule(host: PanelOperationHost, platform: PlatformModel): Promise<RuleSnapshot> {
  const response = await host.request(DATA_QUERY_GATEWAY + "/admin/getMetas", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
  });
  ruleGuard(response.ok);
  const payload = asRecord(await response.json());
  ruleGuard(payload?.success === true);
  return readRuleSnapshot(payload.data, platform);
}

function appendRule(rule: RuleSnapshot, diff: PlatformOntologyPublishDiff): RuleSnapshot {
  const next = structuredClone(rule);
  const classes = new Map(next.classDefs.map(c => [c.name, c]));
  for (const o of diff.objects.added) {
    ruleGuard(!classes.has(o.className));
    const c = { name: o.className, showName: o.showName, desc: o.description, classToCard: false, instanceToCard: false, attrs: [] };
    next.classList.push(c.name);
    next.classDefs.push(c);
    classes.set(c.name, c);
  }
  for (const a of diff.attributes.added) {
    const c = classes.get(a.className);
    ruleGuard(c && !c.attrs.some(existing => existing.name === a.name) &&
      !Object.values(a.governance).some(Boolean) && (!a.primaryKey || (a.enabled && !a.options.length &&
        diff.objects.added.some(o => o.className === a.className))));
    c.attrs.push({ name: a.name, showName: a.showName, desc: a.description, type: a.type, enable: a.enabled,
      bizzKey: a.businessKey, primaryKey: a.primaryKey, ...(a.options.length ? { options: a.options } : {}) });
  }
  for (const r of diff.relationships.added) {
    ruleGuard(!Object.hasOwn(next.relationshipDefs, r.relationship) && r.relationship !== "__proto__" &&
      !r.owner && !r.synonyms && !r.designDecisions && classes.has(r.fromClass) && classes.has(r.toClass) &&
      Boolean(r.fromField) === Boolean(r.toField));
    next.relationshipDefs[r.relationship] = { fromClass: r.fromClass, toClass: r.toClass, desc: r.description,
      ...(r.fromField ? { fromField: r.fromField, toField: r.toField } : {}) };
  }
  return next;
}

function useRuleAppend(draft: DraftModel, diff: PlatformOntologyPublishDiff): boolean {
  const counts = diffCounts(diff);
  return draft.structuredSnapshot && counts.added > 0 && !counts.modified && !counts.removed;
}

function buildPublishPlan(
  draft: DraftModel,
  platform: PlatformModel,
  attribution: PositivePublishAttribution,
  diff: PlatformOntologyPublishDiff,
  baseBlockers: PublishBlocker[],
  owner: { domainId: string; userId: string },
  sourceDigest: string,
  rule?: RuleSnapshot,
  unknownAppendWitness?: string,
): PublishPlan {
  const blockers = [...baseBlockers];
  const steps: PublishStep[] = [];
  const simulated = clonePlatformModelForPlan(platform);
  const constraints = draft.constraints.length
    ? { status: "blocked" as const, declared: draft.constraints.length, platformComparable: false as const, message: CONSTRAINT_MESSAGE }
    : { status: "none_declared" as const, declared: 0, platformComparable: false as const, message: "当前工作稿未声明额外约束；平台正式定义读取接口不提供约束契约，不能将未声明表述为平台约束已核对。" };
  if (draft.constraints.length) addIssue(blockers, "PLATFORM_ONTOLOGY_CONSTRAINTS_UNSUPPORTED",
    `工作稿包含 ${draft.constraints.length} 项约束或关系规则，平台正式接口无法无损写入或回读约束。`,
    "请先移除不可表达的约束或等待平台提供约束接口；本次未写入任何内容。");
  if (!draft.objects.length && !draft.attributes.length && !draft.relationships.length) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_EMPTY_DRAFT",
      "所选本体工作稿没有可发布的对象、属性或关系。",
      "请先在格物工作稿中完成定义后再发布；本次未写入。");
  }
  const finish = (): PublishPlan => {
    const unique = dedupeBlockers(blockers);
    const mode = unique.length ? "blocked" as const : steps.length ? "staged" as const : "noop" as const;
    const definitionKeys = [...new Set(steps.flatMap(step => step.definitionKeys))];
    const destructiveDefinitionKeys = [...new Set(steps.filter(step => step.destructive).flatMap(step => step.definitionKeys))];
    const destructive = steps.some(step => step.destructive);
    const summary = mode === "blocked"
      ? `当前差异无法生成完整分步计划，未写入任何内容。${unique[0]?.message ?? ""}`
      : mode === "noop"
        ? "平台正式定义已与当前工作稿匹配，本次没有需要写入的步骤；不执行写入，也不新增归属。"
        : `分步发布计划共 ${steps.length} 步，按对象、属性、关系及安全删除顺序执行；每步单独回执并同源回读。平台没有原子回滚，执行中断可能部分生效。${destructive ? " 本计划包含已声明归属的修改或删除步骤，需要单独确认。" : ""}`;
    const core = {
      version: 1 as const,
      mode,
      ...(unknownAppendWitness && mode === "staged" ? { unknownAppendWitness } : {}),
      projectId: draft.projectId,
      ontologyId: draft.ontologyId,
      ownerId: owner.userId,
      domainId: owner.domainId,
      sourceVersion: draft.version,
      sourceDigest,
      platformDigest: platform.digest,
      attributionDigest: attribution.digest,
      definitionKeys: mode === "staged" ? definitionKeys : [],
      destructive,
      destructiveDefinitionKeys: mode === "staged" ? destructiveDefinitionKeys : [],
      steps: mode === "staged" ? steps : [],
      blockers: unique,
      constraints,
      platformVersion: { available: false as const, digest: platform.digest },
      summary,
    };
    return { ...core, hash: digest(core) };
  };
  if (blockers.length) return finish();

  const platformObjects = new Map(platform.objects.map(item => [item.className, item]));
  const platformAttributes = new Map(platform.attributes.map(item => [attributeDefinitionKey(item), item]));
  const platformRelationships = new Map(platform.relationships.map(item => [item.relationship, item]));
  const draftRelationships = new Map(draft.relationships.map(item => [item.relationship, item]));
  const objectCreateSteps = new Map<string, PublishStep>();
  const attributeCreateSteps = new Map<string, PublishStep>();
  const relationshipDeleteSteps = new Map<string, PublishStep>();
  const removedObjectClasses = new Set(diff.objects.removed.map(item => item.className));
  const removedRelationshipNames = new Set(diff.relationships.removed.map(item => item.relationship));
  const coveredPrimaryAttributes = new Set<string>();
  const addStep = (
    kind: PublishStepKind,
    body: JsonObject,
    definitionKeys: string[],
    dependsOn: string[],
    summary: string,
  ): PublishStep => {
    const meta = planStepMeta(kind);
    const index = steps.length;
    const id = planStepId(index, kind, definitionKeys);
    const beforeDigest = stablePlatformDigest(simulated);
    if (kind === "append_json_rule") {
      simulated.objects.push(...diff.objects.added);
      simulated.attributes.push(...diff.attributes.added);
      simulated.relationships.push(...diff.relationships.added);
    } else {
      applyPlanStepToModel(simulated, kind, body, draft);
    }
    const afterDigest = stablePlatformDigest(simulated);
    const uniqueDefinitionKeys = [...new Set(definitionKeys)];
    const expectedDefinitions: PublishExpectedDefinition[] = uniqueDefinitionKeys.map(key => {
      const value = ownershipDefinitionValue(simulated, key);
      return value ? { key, state: "present" as const, value } : { key, state: "removed" as const };
    });
    const requestKey = digest({ version: 1, projectId: draft.projectId, ontologyId: draft.ontologyId, stepId: id,
      kind, body, definitionKeys: uniqueDefinitionKeys, expectedDefinitions, beforeDigest, afterDigest });
    const step: PublishStep = {
      id, index, kind, operation: meta.operation, path: meta.path, body,
      definitionKeys: uniqueDefinitionKeys, expectedDefinitions, dependsOn: [...new Set(dependsOn)],
      destructive: meta.destructive, requestKey, beforeDigest, afterDigest, summary,
    };
    steps.push(step);
    return step;
  };

  if (useRuleAppend(draft, diff)) {
    // Only add to new or positively owned definitions. Never claim the rest of
    // the domain in a receipt, even though setSchema consumes the whole rule.
    const addedClasses = new Set(diff.objects.added.map(o => o.className));
    const addedFields = new Set(diff.attributes.added.map(attributeDefinitionKey));
    const referenced = new Set(diff.attributes.added.map(a => a.className));
    for (const r of diff.relationships.added) {
      referenced.add(r.fromClass);
      referenced.add(r.toClass);
      for (const [c, field] of [[r.fromClass, r.fromField], [r.toClass, r.toField]] as const) {
        if (!field) continue;
        const key = "attribute:" + c + "." + field;
        if (!addedFields.has(key)) {
          const failure = targetAttributionIssue(attribution, key, "关联字段 " + c + "." + field);
          if (failure) blockers.push(failure);
          if (!platformAttributes.has(key)) addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_FIELD_MISSING",
            "关系引用了不存在的属性 " + c + "." + field, "请补齐关联属性后再发布。");
        }
      }
    }
    for (const name of referenced) {
      if (addedClasses.has(name)) continue;
      const failure = targetAttributionIssue(attribution, "object:" + name, "对象 " + name);
      if (failure) blockers.push(failure);
    }
    if (blockers.length) return finish();
    try {
      ruleGuard(rule);
      const merged = appendRule(rule, diff);
      const keys = [...diff.objects.added.map(objectDefinitionKey), ...addedFields, ...diff.relationships.added.map(relationshipDefinitionKey)];
      addStep("append_json_rule", { beforeRule: digest(rule), afterRule: digest(merged) }, keys, [],
        "合并新增的 JSONRule 定义，不建表、不写入实例数据。");
    } catch {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RULE_UNSAFE", "现有本体定义无法完整保留，未写入。",
        "请核对本体读取范围、主键及治理字段，不能用工作稿替换整域定义。");
    }
    return finish();
  }
  if (draft.structuredSnapshot && [...diff.relationships.added, ...diff.relationships.modified].some(r => !r.fromField || !r.toField)) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_RULE_MIXED_CHANGES", "语义关系和修改或删除不能合并为一次纯新增发布。",
      "请先单独处理已有定义的修改或删除，未写入任何内容。");
    return finish();
  }
  for (const object of [...diff.objects.added].sort((a, b) => a.className.localeCompare(b.className))) {
    const attrs = draft.attributes.filter(item => item.className === object.className);
    const primaryKeys = attrs.filter(item => item.primaryKey);
    if (primaryKeys.length !== 1 || !primaryKeyAcceptableForObjectCreate(primaryKeys[0]!)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_OBJECT_CREATE_SHAPE_UNSUPPORTED",
        `新增对象 ${object.className} 必须恰有一个可由平台对象接口创建的主键属性（varchar、名称/显示名一致、空描述、无选项和治理字段）。`,
        "请调整该对象的主键属性，或等待平台提供对象与属性原子创建接口；本次未写入任何内容。");
      continue;
    }
    const primaryKey = primaryKeys[0]!;
    const definitionKeys = [objectDefinitionKey(object), attributeDefinitionKey(primaryKey)];
    const body: JsonObject = { className: object.className, primaryKeyName: primaryKey.name, showName: object.showName, classDesc: object.description };
    const step = addStep("create_object", body, definitionKeys, [], `创建对象 ${object.className} 及默认主键 ${primaryKey.name}。`);
    objectCreateSteps.set(object.className, step);
    coveredPrimaryAttributes.add(attributeDefinitionKey(primaryKey));
  }

  for (const object of [...diff.objects.modified].sort((a, b) => a.className.localeCompare(b.className))) {
    const attributionFailure = targetAttributionIssue(attribution, objectDefinitionKey(object), `对象 ${object.className}`);
    if (attributionFailure) { blockers.push(attributionFailure); continue; }
    const currentObject = platformObjects.get(object.className);
    const governance = currentObject?.governance ?? {
      owner: "", synonyms: "", modelTier: "", coreLocked: false, capabilityTags: "", lifecycleNotes: "", designDecisions: "",
    };
    const body: JsonObject = { className: object.className, showName: object.showName, classDesc: object.description,
      owner: governance.owner, synonyms: governance.synonyms, modelTier: governance.modelTier,
      coreLocked: governance.coreLocked, capabilityTags: governance.capabilityTags,
      lifecycleNotes: governance.lifecycleNotes, designDecisions: governance.designDecisions };
    addStep("update_object", body, [objectDefinitionKey(object)], [], `修改对象 ${object.className} 的显示名或说明。`);
  }

  for (const attribute of [...diff.attributes.added].sort((a, b) => attributeDefinitionKey(a).localeCompare(attributeDefinitionKey(b)))) {
    const attributeKey = attributeDefinitionKey(attribute);
    if (coveredPrimaryAttributes.has(attributeKey)) continue;
    const objectStep = objectCreateSteps.get(attribute.className);
    if (!objectStep && !platformObjects.has(attribute.className)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_TARGET_OBJECT_MISSING",
        `属性 ${attribute.className}.${attribute.name} 的目标对象不在平台正式定义中，也没有对象创建步骤。`,
        "请先核对目标对象或重新预检；本次未写入任何内容。");
      continue;
    }
    if (!objectStep) {
      const attributionFailure = targetAttributionIssue(attribution, objectDefinitionKey({ className: attribute.className } as NormalizedObject), `对象 ${attribute.className}`);
      if (attributionFailure) { blockers.push(attributionFailure); continue; }
      if (attribute.primaryKey && platform.attributes.some(item => item.className === attribute.className && item.primaryKey)) {
        addIssue(blockers, "PLATFORM_ONTOLOGY_PRIMARY_KEY_REPLACEMENT_UNSUPPORTED",
          `对象 ${attribute.className} 已有主键；追加主键会同时修改既有主键，不能作为一个安全追加步骤。`,
          "请先明确是否允许替换主键；本次未写入任何内容。");
        continue;
      }
    }
    const body: JsonObject = {
      className: attribute.className, name: attribute.name, showName: attribute.showName, type: attribute.type,
      attrDesc: attribute.description, enable: attribute.enabled, businessKey: attribute.businessKey,
      primaryKey: attribute.primaryKey, options: attribute.options,
      owner: attribute.governance.owner, synonyms: attribute.governance.synonyms,
      businessValue: attribute.governance.businessValue, exposureRule: attribute.governance.exposureRule,
      retirementCondition: attribute.governance.retirementCondition, designDecisions: attribute.governance.designDecisions,
    };
    const step = addStep("create_attribute", body, [attributeKey], objectStep ? [objectStep.id] : [],
      `追加属性 ${attribute.className}.${attribute.name}。`);
    attributeCreateSteps.set(attributeKey, step);
  }

  for (const attribute of [...diff.attributes.modified].sort((a, b) => attributeDefinitionKey(a).localeCompare(attributeDefinitionKey(b)))) {
    const attributeKey = attributeDefinitionKey(attribute);
    const current = platformAttributes.get(attributeKey);
    const attributionFailure = targetAttributionIssue(attribution, attributeKey, `属性 ${attribute.className}.${attribute.name}`);
    if (attributionFailure) { blockers.push(attributionFailure); continue; }
    if (!current) continue;
    if (attribute.type !== current.type) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_TYPE_UPDATE_UNSUPPORTED",
        `属性 ${attribute.className}.${attribute.name} 的类型变更不能由平台属性更新接口无损提交。`,
        "请先确认是否需要删除并重建该属性；本次未写入任何内容。");
      continue;
    }
    if (attribute.primaryKey !== current.primaryKey) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PRIMARY_KEY_CHANGE_UNSUPPORTED",
        `属性 ${attribute.className}.${attribute.name} 的主键身份发生变化，不能自动修改既有主键。`,
        "请先明确主键方案；本次未写入任何内容。");
      continue;
    }
    const effectiveGovernance = attribute.governanceSpecified ? attribute.governance : current.governance;
    const body: JsonObject = {
      className: attribute.className, name: attribute.name, showName: attribute.showName, attrDesc: attribute.description,
      enable: attribute.enabled, businessKey: attribute.businessKeySpecified ? attribute.businessKey : current.businessKey,
      primaryKey: attribute.primaryKey, options: attribute.optionsSpecified ? attribute.options : current.options,
      owner: effectiveGovernance.owner, synonyms: effectiveGovernance.synonyms, businessValue: effectiveGovernance.businessValue,
      exposureRule: effectiveGovernance.exposureRule, retirementCondition: effectiveGovernance.retirementCondition,
      designDecisions: effectiveGovernance.designDecisions,
    };
    addStep("update_attribute", body, [attributeKey], [], `修改属性 ${attribute.className}.${attribute.name}（破坏性变更，需单独确认）。`);
  }

  for (const relationship of [...diff.relationships.modified].sort((a, b) => a.relationship.localeCompare(b.relationship))) {
    const relationshipKey = relationshipDefinitionKey(relationship);
    const current = platformRelationships.get(relationship.relationship);
    const attributionFailure = targetAttributionIssue(attribution, relationshipKey, `关系 ${relationship.relationship}`);
    if (attributionFailure) { blockers.push(attributionFailure); continue; }
    if (!current) continue;
    if (relationship.fromClass !== current.fromClass || relationship.toClass !== current.toClass) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_ENDPOINT_UPDATE_UNSUPPORTED",
        `关系 ${relationship.relationship} 的端点对象发生变化，平台关系更新接口不能安全改接端点。`,
        "请先核对是否需要删除并按新端点重建；本次未写入任何内容。");
      continue;
    }
    const governance = relationship.governanceSpecified
      ? { owner: relationship.owner, synonyms: relationship.synonyms, designDecisions: relationship.designDecisions }
      : { owner: current.owner, synonyms: current.synonyms, designDecisions: current.designDecisions };
    const body: JsonObject = {
      relationship: relationship.relationship, desc: relationship.description, fromField: relationship.fromField,
      toField: relationship.toField, owner: governance.owner, synonyms: governance.synonyms, designDecisions: governance.designDecisions,
    };
    addStep("update_relationship", body, [relationshipKey], [],
      `修改关系 ${relationship.relationship}（破坏性变更，需单独确认）。`);
  }

  for (const relationship of [...diff.relationships.added].sort((a, b) => a.relationship.localeCompare(b.relationship))) {
    if (!relationship.description) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_DESCRIPTION_REQUIRED",
        `关系 ${relationship.relationship} 没有可由平台保存的关系说明。`,
        "请先补充关系说明后重新核对；本次未写入内容。");
      continue;
    }
    if (removedObjectClasses.has(relationship.fromClass) || removedObjectClasses.has(relationship.toClass)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_ENDPOINT_REMOVED",
        `关系 ${relationship.relationship} 引用了计划删除的对象，依赖顺序无法安全确定。`,
        "请先从工作稿移除该关系或重新预检；本次未写入内容。");
      continue;
    }
    const objectsAvailable = new Set(simulated.objects.map(item => item.className));
    const attributesAvailable = new Set(simulated.attributes.map(item => attributeDefinitionKey(item)));
    if (!objectsAvailable.has(relationship.fromClass) || !objectsAvailable.has(relationship.toClass)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_ENDPOINT_MISSING",
        `关系 ${relationship.relationship} 的端点对象在分步模型或平台正式定义中不可见。`,
        "请先补充对象创建步骤或核对可见范围；本次未写入内容。");
      continue;
    }
    if ((relationship.fromField && !attributesAvailable.has(`attribute:${relationship.fromClass}.${relationship.fromField}`)) ||
        (relationship.toField && !attributesAvailable.has(`attribute:${relationship.toClass}.${relationship.toField}`))) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_FIELD_MISSING",
        `关系 ${relationship.relationship} 的连接字段在分步模型或平台正式属性中不可见。`,
        "请先补充属性步骤或核对端点主键；本次未写入内容。");
      continue;
    }
    const endpointAttribution = [
      objectCreateSteps.has(relationship.fromClass) ? null : targetAttributionIssue(attribution, objectDefinitionKey({ className: relationship.fromClass } as NormalizedObject), `起点对象 ${relationship.fromClass}`),
      objectCreateSteps.has(relationship.toClass) ? null : targetAttributionIssue(attribution, objectDefinitionKey({ className: relationship.toClass } as NormalizedObject), `终点对象 ${relationship.toClass}`),
      relationship.fromField && !objectCreateSteps.has(relationship.fromClass) && !attributeCreateSteps.has(`attribute:${relationship.fromClass}.${relationship.fromField}`)
        ? targetAttributionIssue(attribution, `attribute:${relationship.fromClass}.${relationship.fromField}`, `起点字段 ${relationship.fromClass}.${relationship.fromField}`) : null,
      relationship.toField && !objectCreateSteps.has(relationship.toClass) && !attributeCreateSteps.has(`attribute:${relationship.toClass}.${relationship.toField}`)
        ? targetAttributionIssue(attribution, `attribute:${relationship.toClass}.${relationship.toField}`, `终点字段 ${relationship.toClass}.${relationship.toField}`) : null,
    ].filter((item): item is PublishBlocker => item !== null);
    if (endpointAttribution.length) { blockers.push(...endpointAttribution); continue; }
    const dependsOn = [
      objectCreateSteps.get(relationship.fromClass)?.id,
      objectCreateSteps.get(relationship.toClass)?.id,
      relationship.fromField ? (attributeCreateSteps.get(`attribute:${relationship.fromClass}.${relationship.fromField}`)?.id ?? objectCreateSteps.get(relationship.fromClass)?.id) : undefined,
      relationship.toField ? (attributeCreateSteps.get(`attribute:${relationship.toClass}.${relationship.toField}`)?.id ?? objectCreateSteps.get(relationship.toClass)?.id) : undefined,
    ].filter((item): item is string => Boolean(item));
    const body: JsonObject = {
      relationship: relationship.relationship, fromclass: relationship.fromClass, toclass: relationship.toClass,
      desc: relationship.description, fromField: relationship.fromField, toField: relationship.toField,
      owner: relationship.owner, synonyms: relationship.synonyms, designDecisions: relationship.designDecisions,
    };
    addStep("create_relationship", body, [relationshipDefinitionKey(relationship)], dependsOn,
      `追加关系 ${relationship.relationship}。`);
  }

  for (const relationship of [...diff.relationships.removed].sort((a, b) => a.relationship.localeCompare(b.relationship))) {
    const relationshipKey = relationshipDefinitionKey(relationship);
    const attributionFailure = targetAttributionIssue(attribution, relationshipKey, `关系 ${relationship.relationship}`);
    if (attributionFailure) { blockers.push(attributionFailure); continue; }
    const step = addStep("delete_relationship", { relationship: relationship.relationship }, [relationshipKey], [],
      `删除关系 ${relationship.relationship}（破坏性变更，需单独确认）。`);
    relationshipDeleteSteps.set(relationship.relationship, step);
  }

  for (const attribute of [...diff.attributes.removed].sort((a, b) => attributeDefinitionKey(a).localeCompare(attributeDefinitionKey(b)))) {
    const attributeKey = attributeDefinitionKey(attribute);
    if (removedObjectClasses.has(attribute.className)) continue;
    if (attribute.primaryKey) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PRIMARY_KEY_DELETE_UNSUPPORTED",
        `属性 ${attribute.className}.${attribute.name} 是主键，不能在没有替代主键计划时删除。`,
        "请先选择替代主键或删除整个对象；本次未写入内容。");
      continue;
    }
    const attributionFailure = targetAttributionIssue(attribution, attributeKey, `属性 ${attribute.className}.${attribute.name}`);
    if (attributionFailure) { blockers.push(attributionFailure); continue; }
    const referenced = simulated.relationships.some(item =>
      (item.fromClass === attribute.className && item.fromField === attribute.name) ||
      (item.toClass === attribute.className && item.toField === attribute.name));
    if (referenced) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_ATTRIBUTE_REFERENCED_BY_RELATIONSHIP",
        `属性 ${attribute.className}.${attribute.name} 仍被平台关系引用，不能单独删除。`,
        "请先在计划中删除或改接相关关系；本次未写入内容。");
      continue;
    }
    addStep("delete_attribute", { className: attribute.className, name: attribute.name }, [attributeKey], [],
      `删除属性 ${attribute.className}.${attribute.name}（破坏性变更，需单独确认）。`);
  }

  for (const object of [...diff.objects.removed].sort((a, b) => a.className.localeCompare(b.className))) {
    const objectKey = objectDefinitionKey(object);
    const attributionFailure = targetAttributionIssue(attribution, objectKey, `对象 ${object.className}`);
    if (attributionFailure) { blockers.push(attributionFailure); continue; }
    const attrs = platform.attributes.filter(item => item.className === object.className);
    const relationships = platform.relationships.filter(item => item.fromClass === object.className || item.toClass === object.className);
    const unowned = [
      ...attrs.filter(item => !verifiedAttributionKey(attribution, attributeDefinitionKey(item))).map(item => attributeDefinitionKey(item)),
      ...relationships.filter(item => !verifiedAttributionKey(attribution, relationshipDefinitionKey(item))).map(item => relationshipDefinitionKey(item)),
    ];
    if (unowned.length) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_DELETE_UNOWNED_DEPENDENCY",
        `删除对象 ${object.className} 会级联删除未确认归属的定义：${unowned.slice(0, 6).join("、")}。`,
        "请先核对平台定义归属；无法证明归属时不会删除，本次未写入内容。");
      continue;
    }
    const activeRelationships = relationships.filter(item => !removedRelationshipNames.has(item.relationship) || draftRelationships.has(item.relationship));
    if (activeRelationships.length) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_OBJECT_DELETE_HAS_ACTIVE_RELATIONSHIP",
        `对象 ${object.className} 仍有关联关系 ${activeRelationships.map(item => item.relationship).slice(0, 6).join("、")} 不在本次删除计划中。`,
        "请先在工作稿中处理关联关系；本次未写入内容。");
      continue;
    }
    const dependsOn = relationships.map(item => relationshipDeleteSteps.get(item.relationship)?.id).filter((item): item is string => Boolean(item));
    const keys = [objectKey, ...attrs.map(attributeDefinitionKey)];
    addStep("delete_object", { className: object.className }, keys, dependsOn,
      `删除对象 ${object.className} 及其 ${attrs.length} 个属性（破坏性变更，需单独确认）。`);
  }

  return finish();
}
interface PersistedPublishProgress {
  version: 1;
  planHash: string;
  action: "start" | "resume" | "stop";
  attempt: number;
  status: "running" | "completed" | "unknown" | "failed" | "stopped";
  completed: Array<{ id: string; index: number; requestKey: string; afterDigest: string; verifiedBy: "receipt" | "readback" }>;
  currentStep: {
    id: string;
    index: number;
    requestKey: string;
    beforeDigest: string;
    afterDigest: string;
    state: "started" | "unknown" | "failed";
    errorCode?: string;
    errorMessage?: string;
    retryable?: boolean;
  } | null;
  lastError: { code: string; message: string; stepId: string | null } | null;
  platformVersion: { available: false; digest: string };
}

interface PublishPlanAttempt {
  id: string;
  plan: PublishPlan;
  action: "start" | "resume" | "stop";
  attempt: number;
  basis: PublishBasis;
  outcome: unknown;
  progress: PersistedPublishProgress | null;
}

interface PublishAttemptRead {
  ok: boolean;
  attempts: PublishPlanAttempt[];
  malformed: boolean;
}

function parsePersistedPublishProgress(value: unknown, plan: PublishPlan): PersistedPublishProgress | null {
  const record = asRecord(value);
  if (!record || record.version !== 1 || record.planHash !== plan.hash ||
      !["start", "resume", "stop"].includes(text(record.action)) ||
      !Number.isSafeInteger(record.attempt) || Number(record.attempt) < 0 ||
      !["running", "completed", "unknown", "failed", "stopped"].includes(text(record.status)) ||
      !Array.isArray(record.completed) || !asRecord(record.platformVersion)) return null;
  const completed: PersistedPublishProgress["completed"] = [];
  for (const raw of record.completed) {
    const item = asRecord(raw);
    if (!item || typeof item.id !== "string" || !Number.isSafeInteger(item.index) ||
        Number(item.index) !== completed.length ||
        typeof item.requestKey !== "string" || typeof item.afterDigest !== "string" ||
        (item.verifiedBy !== "receipt" && item.verifiedBy !== "readback")) return null;
    const step = plan.steps[Number(item.index)];
    if (!step || step.id !== item.id || step.requestKey !== item.requestKey || step.afterDigest !== item.afterDigest) return null;
    completed.push({
      id: item.id, index: Number(item.index), requestKey: item.requestKey, afterDigest: item.afterDigest,
      verifiedBy: item.verifiedBy,
    });
  }
  let currentStep: PersistedPublishProgress["currentStep"] = null;
  if (record.currentStep != null) {
    const current = asRecord(record.currentStep);
    if (!current || typeof current.id !== "string" || !Number.isSafeInteger(current.index) ||
        typeof current.requestKey !== "string" || typeof current.beforeDigest !== "string" ||
        typeof current.afterDigest !== "string" || !["started", "unknown", "failed"].includes(text(current.state))) return null;
    const step = plan.steps[Number(current.index)];
    if (!step || step.id !== current.id || step.requestKey !== current.requestKey ||
        step.beforeDigest !== current.beforeDigest || step.afterDigest !== current.afterDigest) return null;
    currentStep = {
      id: current.id, index: Number(current.index), requestKey: current.requestKey,
      beforeDigest: current.beforeDigest, afterDigest: current.afterDigest,
      state: current.state as "started" | "unknown" | "failed",
      ...(typeof current.errorCode === "string" && { errorCode: current.errorCode }),
      ...(typeof current.errorMessage === "string" && { errorMessage: current.errorMessage }),
      ...(typeof current.retryable === "boolean" && { retryable: current.retryable }),
    };
  }
  let lastError: PersistedPublishProgress["lastError"] = null;
  if (record.lastError != null) {
    const error = asRecord(record.lastError);
    if (!error || typeof error.code !== "string" || typeof error.message !== "string") return null;
    lastError = { code: error.code, message: error.message, stepId: typeof error.stepId === "string" ? error.stepId : null };
  }
  const persistedStatus = record.status as PersistedPublishProgress["status"];
  if ((persistedStatus === "unknown" || persistedStatus === "failed") && !currentStep) return null;
  const version = asRecord(record.platformVersion);
  if (!version || version.available !== false || typeof version.digest !== "string") return null;
  return {
    version: 1,
    planHash: plan.hash,
    action: record.action as "start" | "resume" | "stop",
    attempt: Number(record.attempt),
    status: persistedStatus,
    completed,
    currentStep,
    lastError,
    platformVersion: { available: false, digest: version.digest },
  };
}

function validPublishPlan(value: unknown): value is PublishPlan {
  const plan = asRecord(value);
  if (!plan || plan.version !== 1 || !["blocked", "noop", "staged"].includes(text(plan.mode)) ||
      typeof plan.hash !== "string" || !BASIS_HASH.test(plan.hash) ||
      !Number.isSafeInteger(plan.projectId) || Number(plan.projectId) <= 0 ||
      !Number.isSafeInteger(plan.ontologyId) || Number(plan.ontologyId) <= 0 ||
      typeof plan.ownerId !== "string" || !plan.ownerId || typeof plan.domainId !== "string" || !plan.domainId ||
      typeof plan.sourceVersion !== "string" || typeof plan.sourceDigest !== "string" || !BASIS_HASH.test(plan.sourceDigest) ||
      typeof plan.platformDigest !== "string" || !BASIS_HASH.test(plan.platformDigest) ||
      typeof plan.attributionDigest !== "string" || !BASIS_HASH.test(plan.attributionDigest) ||
      !Array.isArray(plan.steps) || !Array.isArray(plan.blockers) || typeof plan.summary !== "string" ||
      typeof plan.destructive !== "boolean" || !Array.isArray(plan.destructiveDefinitionKeys) ||
      !Array.isArray(plan.definitionKeys) || !asRecord(plan.constraints) || !asRecord(plan.platformVersion)) return false;
  for (const rawStep of plan.steps) {
    const step = asRecord(rawStep);
    if (!step || typeof step.id !== "string" || typeof step.kind !== "string" || typeof step.operation !== "string" ||
        typeof step.path !== "string" || !asRecord(step.body) || !Array.isArray(step.definitionKeys) ||
        !Array.isArray(step.expectedDefinitions) || !Array.isArray(step.dependsOn) || typeof step.destructive !== "boolean" ||
        typeof step.requestKey !== "string" || !BASIS_HASH.test(step.requestKey) ||
        typeof step.beforeDigest !== "string" || !BASIS_HASH.test(step.beforeDigest) ||
        typeof step.afterDigest !== "string" || !BASIS_HASH.test(step.afterDigest) ||
        typeof step.summary !== "string" || !["append_json_rule", "create_object", "create_attribute", "create_relationship", "update_object",
          "update_attribute", "update_relationship", "delete_relationship", "delete_attribute", "delete_object"].includes(step.kind)) return false;
    if (step.kind === "append_json_rule") {
      const body = asRecord(step.body)!;
      if (plan.steps.length !== 1 || step.path !== "/admin/setSchema" || step.operation !== "appendOntologyRule" ||
          step.destructive || plan.destructive || plan.destructiveDefinitionKeys.length ||
          !BASIS_HASH.test(text(body.beforeRule)) || !BASIS_HASH.test(text(body.afterRule))) return false;
    }
    if (step.expectedDefinitions.length !== step.definitionKeys.length) return false;
    const expectedKeys = new Set<string>();
    const expectedState = step.kind.startsWith("delete_") ? "removed" : "present";
    for (const rawExpected of step.expectedDefinitions) {
      const expected = asRecord(rawExpected);
      if (!expected || typeof expected.key !== "string" || !step.definitionKeys.includes(expected.key) ||
          expectedKeys.has(expected.key) || expected.state !== expectedState ||
          (expected.state === "present" && !asRecord(expected.value)) ||
          (expected.state === "removed" && expected.value !== undefined)) return false;
      expectedKeys.add(expected.key);
    }
    if (expectedKeys.size !== step.definitionKeys.length) return false;
  }
  const { hash: _hash, ...core } = plan;
  return digest(core) === plan.hash;
}

async function readPublishPlanAttempts(host: PanelOperationHost, ignoredIntentId?: string): Promise<PublishAttemptRead> {
  let rows: PlatformOntologyPublishIntentRow[];
  try {
    rows = await panelOperationStore.listPlatformOntologyPublishIntents(host.executor.owner);
  } catch {
    return { ok: false, attempts: [], malformed: false };
  }
  const attempts: PublishPlanAttempt[] = [];
  let malformed = false;
  for (const row of rows) {
    if (ignoredIntentId && row.id === ignoredIntentId) continue;
    const raw = asRecord(row.intent);
    const operation = asRecord(raw?.operation);
    if (!raw || operation?.handlerRef !== "gewu.publishPlatformOntology") continue;
    if (raw.dispatched !== true || raw.invalidated != null) continue;
    const basis = parseStoredConfirmedBasis(raw.basis);
    const plan = basis?.publishPlan;
    if (!basis || !plan) continue;
    if (!validPublishPlan(plan) || basis.planHash !== plan.hash || basis.projectId !== plan.projectId ||
        basis.ontologyId !== plan.ontologyId || basis.sourceVersion !== plan.sourceVersion ||
        basis.sourceDigest !== plan.sourceDigest || basis.definitionKeys.length !== plan.definitionKeys.length) {
      malformed = true;
      continue;
    }
    const progress = raw.gewuPublishProgress == null ? null : parsePersistedPublishProgress(raw.gewuPublishProgress, plan);
    if (raw.gewuPublishProgress != null && !progress) malformed = true;
    attempts.push({
      id: row.id,
      plan,
      action: basis.action === "resume" || basis.action === "stop" ? basis.action : "start",
      attempt: Number.isSafeInteger(basis.attempt) ? Number(basis.attempt) : 0,
      basis,
      outcome: raw.outcome,
      progress,
    });
  }
  return { ok: true, attempts, malformed };
}

function publishPlanProgress(
  plan: PublishPlan,
  attempts: PublishPlanAttempt[],
  platformDigest: string,
  sourceDigest: string,
  owner: { domainId: string; userId: string },
): PublishPlanProgress {
  const relevant = attempts.filter(attempt => attempt.plan.hash === plan.hash && attempt.plan.projectId === plan.projectId &&
    attempt.plan.ontologyId === plan.ontologyId && attempt.plan.ownerId === plan.ownerId && attempt.plan.domainId === plan.domainId)
    .sort((a, b) => a.attempt - b.attempt || a.id.localeCompare(b.id));
  const latest = relevant.at(-1) ?? null;
  const latestOutcome = asRecord(latest?.outcome);
  const latestProgress = latest?.progress ?? null;
  const steps = plan.steps;
  let platformPrefix = -1;
  if (platformDigest === plan.platformDigest) platformPrefix = 0;
  else {
    const matched = steps.findIndex(step => step.afterDigest === platformDigest);
    if (matched >= 0) platformPrefix = matched + 1;
  }
  const prefixMatches = platformPrefix >= 0;
  const sourceMatches = sourceDigest === plan.sourceDigest;
  const ownerMatches = owner.domainId === plan.domainId && owner.userId === plan.ownerId;
  const receiptPrefix: PersistedPublishProgress["completed"] = [];
  for (const item of latestProgress?.completed ?? []) {
    const step = steps[item.index];
    if (item.index !== receiptPrefix.length || item.verifiedBy !== "receipt" || !step ||
        step.id !== item.id || step.requestKey !== item.requestKey || step.afterDigest !== item.afterDigest) break;
    receiptPrefix.push(item);
  }
  const fullReceiptPrefix = Boolean(latestProgress &&
    latestProgress.status === "completed" && latestProgress.completed.length === steps.length &&
    receiptPrefix.length === steps.length && latestOutcome?.kind === "success");
  const legacyResult = asRecord(asRecord(latestOutcome?.data)?.result);
  const legacyExecuted = !latestProgress && latestOutcome?.kind === "success" &&
    text(legacyResult?.status) === "executed" && platformPrefix === steps.length;
  const legacyStopped = !latestProgress && latestOutcome?.kind === "success" &&
    (latest?.action === "stop" || text(legacyResult?.status) === "stopped");
  const alreadyStopped = latestProgress?.status === "stopped" || legacyStopped;
  const completedHistory = fullReceiptPrefix || legacyExecuted;
  const outcomeRecorded = latestOutcome !== null;
  const progressStatus = latestProgress?.status ?? null;
  let status: PublishPlanProgress["status"] = "planned";
  let canResume = false;
  let canStop = false;
  let resumeBlocker: PublishBlocker | null = null;
  let unknownStepIds: string[] = [];
  let failedStepId: string | null = null;
  let lastError: PublishPlanProgress["lastError"] = latestProgress?.lastError ?? null;

  if (alreadyStopped) {
    status = "stopped";
    if (latestProgress?.currentStep) {
      if (latestProgress.currentStep.state === "unknown") unknownStepIds = [latestProgress.currentStep.id];
      if (latestProgress.currentStep.state === "failed") failedStepId = latestProgress.currentStep.id;
    }
    if (!lastError && latestOutcome?.kind === "unknown") {
      lastError = { code: text(latestOutcome.code) || "ACTION_OUTCOME_UNKNOWN",
        message: text(latestOutcome.message) || "步骤结果未知", stepId: unknownStepIds[0] ?? failedStepId };
    }
  } else if (completedHistory) {
    status = "completed";
  } else if (latest && !outcomeRecorded) {
    status = "in-flight";
    resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_IN_FLIGHT",
      "该分步计划仍有写入请求在执行或尚未取得最终回执，请等待原请求结束并只读核对。",
      "不要重复提交；系统不会自动重放。");
  } else if (!latest) {
    if (!prefixMatches) {
      status = "drift";
      resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT",
        "平台正式定义已经偏离该分步计划的任一步骤基线，不能继续执行或重放。",
        "请重新预检并生成新的计划；未写入任何内容。");
    } else if (!sourceMatches) {
      status = "drift";
      resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_SOURCE_CHANGED",
        "当前工作稿版本或摘要已经变化，不能继续执行旧分步计划。",
        "请重新预检并生成新的计划；未写入任何内容。");
    } else {
      status = "planned";
      canResume = ownerMatches;
      if (!ownerMatches) resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_PLAN_FORBIDDEN",
        "该发布计划属于其他用户，当前身份不能继续或停止。", "请使用原用户身份核对；未写入任何内容。");
    }
  } else if (text(latestOutcome?.kind) === "unknown" || progressStatus === "unknown") {
    status = "unknown";
    const current = latestProgress?.currentStep;
    const fallbackId = platformPrefix >= 0 && platformPrefix < steps.length ? steps[platformPrefix]!.id : steps.at(-1)!.id;
    unknownStepIds = [current?.id ?? text(latestProgress?.lastError?.stepId) ?? fallbackId];
    canResume = false;
    resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_UNKNOWN_STEP_UNRECONCILED",
      `步骤 ${unknownStepIds[0]} 的结果未知；缺少可归因的 Java 成功回执，不能仅凭回读记为完成或建立归属。`,
      "请先只读核对平台正式定义；不会自动重放未知步骤。若无法取得可信回执，请停止旧计划后重新预检。");
    lastError ??= {
      code: text(latestOutcome?.code) || "ACTION_OUTCOME_UNKNOWN",
      message: text(latestOutcome?.message) || "步骤结果未知",
      stepId: unknownStepIds[0] ?? null,
    };
  } else if (["refusal", "failure"].includes(text(latestOutcome?.kind)) || progressStatus === "failed") {
    const details = asRecord(latestOutcome?.details);
    const currentIndex = latestProgress?.currentStep?.index;
    const detailsIndex = typeof details?.stepId === "string"
      ? steps.findIndex(step => step.id === details.stepId) : -1;
    const failedIndex = candidateIndex(currentIndex, detailsIndex, platformPrefix);
    failedStepId = failedIndex >= 0 && failedIndex < steps.length ? steps[failedIndex]!.id : null;
    const baselineSafe = prefixMatches && sourceMatches && platformPrefix === receiptPrefix.length;
    status = baselineSafe ? "failed" : "drift";
    canResume = baselineSafe && latestProgress?.currentStep?.state === "failed" &&
      latestProgress.currentStep.retryable === true &&
      failedIndex === platformPrefix && platformPrefix < steps.length;
    if (!canResume) {
      resumeBlocker = !prefixMatches
        ? issue("PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT",
          "平台正式定义已经偏离该分步计划的步骤基线，不能继续或重试旧步骤。", "请只读核对并停止旧计划后重新预检；未写入任何内容。")
        : !sourceMatches
          ? issue("PLATFORM_ONTOLOGY_PUBLISH_SOURCE_CHANGED",
            "当前工作稿版本或摘要已经变化，不能继续或重试旧计划。", "请只读核对并停止旧计划后重新预检；未写入任何内容。")
          : issue("PLATFORM_ONTOLOGY_PUBLISH_RETRY_UNSAFE",
            "该失败步骤未同时满足明确失败、当前平台基线和安全依赖条件，不能自动重试。",
            "请先只读核对平台正式定义；必要时停止该计划并重新预检。");
    }
    lastError ??= {
      code: text(latestOutcome?.code) || "PLATFORM_ONTOLOGY_PUBLISH_FAILED",
      message: text(latestOutcome?.message) || "步骤执行失败",
      stepId: failedStepId,
    };
  } else if (text(latestOutcome?.kind) === "success") {
    status = "drift";
    resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_RETRY_UNSAFE",
      "保存的执行回执缺少完整、可归因的步骤回执，不能据此继续或视作整套完成。",
      "请停止旧计划并重新核对平台正式定义；不会自动重试。");
  } else {
    status = "drift";
    resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_PLAN_INCOMPLETE",
      "分步计划状态无法完整核对，不能继续或重放。", "请只读核对平台正式定义；必要时停止并重新预检。");
  }

  if (!ownerMatches) {
    canResume = false;
    canStop = false;
    if (!resumeBlocker) resumeBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_PLAN_FORBIDDEN",
      "该发布计划属于其他用户，当前身份不能继续或停止。", "请使用原用户身份核对；未写入任何内容。");
  } else if (!alreadyStopped && status !== "completed" && status !== "in-flight" && status !== "planned") {
    canStop = outcomeRecorded;
  }

  const completedCount = status === "completed" ? steps.length : receiptPrefix.length;
  const completedSteps = steps.slice(0, completedCount);
  const pendingSteps = steps.slice(completedCount);
  return {
    planHash: plan.hash,
    planOwnerIntentId: relevant.find(item => item.action === "start")?.id ?? relevant[0]?.id ?? null,
    ownerId: plan.ownerId,
    domainId: plan.domainId,
    projectId: plan.projectId,
    ontologyId: plan.ontologyId,
    status,
    attempts: relevant.length,
    latestIntentId: latest?.id ?? null,
    completedStepIds: completedSteps.map(step => step.id),
    completedDefinitionKeys: [...new Set(completedSteps.filter(step => !step.kind.startsWith("delete_")).flatMap(step => step.definitionKeys))].sort(),
    pendingStepIds: pendingSteps.map(step => step.id),
    pendingDefinitionKeys: [...new Set(pendingSteps.flatMap(step => step.definitionKeys))].sort(),
    unknownStepIds,
    failedStepId,
    remainingDestructiveKeys: [...new Set(pendingSteps.filter(step => step.destructive).flatMap(step => step.definitionKeys))].sort(),
    canResume,
    canStop,
    resumeBlocker,
    lastError,
    platformVersion: { available: false, digest: platformDigest },
    completedCount,
    totalCount: steps.length,
    summary: status === "completed"
      ? `分步发布已完成：${completedCount}/${steps.length} 步均有持久化可信回执并同源回读一致。`
      : status === "stopped"
        ? `分步发布已停止：已确认完成 ${completedCount}/${steps.length} 步，剩余或未知步骤不计为完成。`
        : `分步发布状态：${status}，已确认完成 ${completedCount}/${steps.length} 步；未完成步骤不会自动执行。`,
  };
}

function candidateIndex(...values: Array<number | undefined>): number {
  return values.find(value => typeof value === "number" && Number.isSafeInteger(value) && value >= 0) ?? -1;
}

function activePublishesForTarget(
  attempts: PublishPlanAttempt[],
  projectId: number,
  ontologyId: number,
  platformDigest: string,
  sourceDigest: string,
  owner: { domainId: string; userId: string },
): { progress: PublishPlanProgress; plan: PublishPlan }[] {
  const plans = new Map<string, PublishPlan>();
  for (const attempt of attempts) {
    if (attempt.plan.projectId === projectId && attempt.plan.ontologyId === ontologyId) plans.set(attempt.plan.hash, attempt.plan);
  }
  const active = [...plans.values()].filter(plan => {
    const relevant = attempts.filter(attempt => attempt.plan.hash === plan.hash)
      .sort((a, b) => a.attempt - b.attempt || a.id.localeCompare(b.id));
    const latest = relevant.at(-1);
    const outcome = asRecord(latest?.outcome);
    const result = asRecord(asRecord(outcome?.data)?.result);
    if (latest?.progress?.status === "completed" || latest?.progress?.status === "stopped") return false;
    if (outcome?.kind === "success" && ["executed", "already_synchronized", "stopped"].includes(text(result?.status))) return false;
    if (latest?.action === "stop" && outcome?.kind === "success") return false;
    return true;
  }).map(plan => ({
    plan, progress: publishPlanProgress(plan, attempts, platformDigest, sourceDigest, owner),
  })).filter(item => item.progress.status !== "completed" && item.progress.status !== "stopped");
  active.sort((a, b) => b.progress.attempts - a.progress.attempts || b.plan.hash.localeCompare(a.plan.hash));
  return active;
}

// A new append may use the observed baseline, never the unknown receipt for
// attribution. Bind successors to that proof inside their hashed plans.
function verifiedAppendBaseline(
  attempt: PublishPlanAttempt, history: PublishPlanAttempt[], draft: DraftModel,
  platform: PlatformModel, rule: RuleSnapshot,
): string | null {
  const { plan, progress } = attempt;
  const step = plan.steps[0];
  if (plan.mode !== "staged" || plan.steps.length !== 1 || step?.kind !== "append_json_rule" ||
      attempt.action !== "start" || attempt.attempt !== 0 || asRecord(attempt.outcome)?.kind !== "unknown" ||
      progress?.status !== "unknown" || progress.action !== "start" || progress.attempt !== 0 ||
      progress.currentStep?.state !== "unknown" || progress.completed.length ||
      history.filter(item => item.plan.hash === plan.hash).length !== 1) return null;
  const keys = new Set([...draft.objects.map(objectDefinitionKey), ...draft.attributes.map(attributeDefinitionKey),
    ...draft.relationships.map(relationshipDefinitionKey)]);
  if (!step.definitionKeys.length || step.definitionKeys.some(key => !keys.has(key)) ||
      step.expectedDefinitions.some(def => stableJson(def.value) !== stableJson(ownershipDefinitionValue(platform, def.key)))) return null;
  const witness = digest({ unknownIntentId: attempt.id, planHash: plan.hash });
  const successors = history.filter(item => item.plan.unknownAppendWitness === witness);
  if (!successors.length) return matchesCurrentAppend(rule, platform, step) ? witness : null;
  const verified = successors.filter(item => item.plan.projectId === plan.projectId && item.plan.ontologyId === plan.ontologyId &&
    item.plan.ownerId === plan.ownerId && item.plan.domainId === plan.domainId && item.plan.steps.length === 1 &&
    item.plan.steps[0]?.kind === "append_json_rule" && asRecord(item.outcome)?.kind === "success" &&
    item.progress?.status === "completed" && item.progress.completed.length === 1 &&
    item.progress.completed[0]?.verifiedBy === "receipt" && item.progress.currentStep === null);
  return verified.filter(item => matchesCurrentAppend(rule, platform, item.plan.steps[0]!)).length === 1 ? witness : null;
}

function buildWritePlan(
  draft: DraftModel,
  platform: PlatformModel,
  attribution: PositivePublishAttribution,
  diff: PlatformOntologyPublishDiff,
  blockers: PublishBlocker[],
): WritePlan {
  const blocked = (summary = "当前草稿存在平台无法安全处理的差异，未写入任何内容。"): WritePlan => ({
    kind: "blocked", operation: null, path: null, body: null, addedKeys: [], summary, basis: null,
  });
  if (blockers.length) return blocked();
  if (!draft.objects.length && !draft.attributes.length && !draft.relationships.length) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_EMPTY_DRAFT",
      "所选本体工作稿没有可发布的对象、属性或关系。",
      "请先在格物工作稿中完成定义后再发布；本次未写入。");
    return blocked();
  }
  if (diff.objects.modified.length || diff.attributes.modified.length || diff.relationships.modified.length) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_UPDATE_UNSUPPORTED",
      "检测到对象、属性或关系修改；平台当前没有可将这些修改连同整份定义原子提交的接口。",
      "本次不会逐项盲写。请等待平台提供原子更新能力，或由用户决定是否启用受控分步流程；本次未写入。");
  }
  if (diff.objects.removed.length || diff.attributes.removed.length || diff.relationships.removed.length) {
    addIssue(blockers, "PLATFORM_ONTOLOGY_DELETE_UNSUPPORTED",
      "检测到经正向发布确认归属的定义已从当前工作稿移除；平台当前没有可核验的删除恢复边界。",
      "本次不会自动删除。请等待平台提供原子删除能力或由用户明确决定删除范围；本次未写入。");
  }
  if (blockers.length) return blocked();

  const addedObjects = diff.objects.added;
  const addedAttributes = diff.attributes.added;
  const addedRelationships = diff.relationships.added;
  if (!addedObjects.length && !addedAttributes.length && !addedRelationships.length) {
    const unattributed = diff.objects.unattributed.length + diff.attributes.unattributed.length + diff.relationships.unattributed.length;
    const attributionNote = attribution.status === "verified" && !attribution.conflictingKeys.length
      ? "平台正式定义已与当前工作稿匹配；本次只读核对，不执行写入、不建立新的归属。"
      : "平台中仅有同形定义，未找到完整的正向发布确认与正式回读归属；本次只读匹配，不写入、不建立归属。";
    return {
      kind: "noop", operation: null, path: null, body: null, addedKeys: [], basis: null,
      summary: unattributed
        ? `${attributionNote} 另有 ${unattributed} 项未归属定义保持未动。`
        : attributionNote,
    };
  }

  if (addedObjects.length === 1 && addedAttributes.length === 1 && !addedRelationships.length) {
    const object = addedObjects[0]!;
    const attribute = addedAttributes[0]!;
    const nestedForNewObject = draft.attributes.filter(item => item.className === object.className);
    if (attribute.className !== object.className || nestedForNewObject.length !== 1 ||
        !primaryKeyAcceptableForObjectCreate(attribute)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_OBJECT_CREATE_SHAPE_UNSUPPORTED",
        `对象 ${object.className} 无法由一次平台对象创建完整表达：平台会固定生成 name/showName 相同的空描述 varchar 主键属性。`,
        "请先使该对象只含一个符合平台默认形态的主键属性，或等待平台提供对象与属性的原子批量接口；本次未写入。");
      return blocked();
    }
    const body: JsonObject = {
      className: object.className,
      primaryKeyName: attribute.name,
      showName: object.showName,
      classDesc: object.description,
    };
    return {
      kind: "create_object",
      operation: "createObjectType",
      path: "/ontology/model/object-type/create",
      body,
      addedKeys: [`object:${object.className}`, `attribute:${object.className}.${attribute.name}`],
      basis: null,
      summary: `将一次创建对象“${object.className}”及其平台默认主键属性“${attribute.name}”。`,
    };
  }

  if (!addedObjects.length && addedAttributes.length === 1 && !addedRelationships.length) {
    const attribute = addedAttributes[0]!;
    if (!platform.objects.some(item => item.className === attribute.className)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_TARGET_OBJECT_MISSING",
        `属性 ${attribute.className}.${attribute.name} 的目标对象在平台正式定义中不可见，不能安全追加。`,
        "请先核对对象是否已发布或当前用户是否可见；本次未写入。");
      return blocked();
    }
    const targetObjectIssue = targetAttributionIssue(
      attribution, `object:${attribute.className}`, `对象 ${attribute.className}`,
    );
    if (targetObjectIssue) {
      blockers.push(targetObjectIssue);
      return blocked();
    }
    if (attribute.primaryKey && platform.attributes.some(item => item.className === attribute.className && item.primaryKey)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_PRIMARY_KEY_REPLACEMENT_UNSUPPORTED",
        `对象 ${attribute.className} 已有主键；平台新增主键属性会同时改动既有主键，无法在一次原子范围内只追加。`,
        "请先明确是否允许替换既有主键；本次未写入。");
      return blocked();
    }
    const body: JsonObject = {
      className: attribute.className,
      name: attribute.name,
      showName: attribute.showName,
      type: attribute.type,
      attrDesc: attribute.description,
      enable: attribute.enabled,
      businessKey: attribute.businessKey,
      primaryKey: attribute.primaryKey,
      options: attribute.options,
      owner: attribute.governance.owner,
      synonyms: attribute.governance.synonyms,
      businessValue: attribute.governance.businessValue,
      exposureRule: attribute.governance.exposureRule,
      retirementCondition: attribute.governance.retirementCondition,
      designDecisions: attribute.governance.designDecisions,
    };
    return {
      kind: "create_attribute",
      operation: "createAttribute",
      path: "/ontology/model/attribute/create",
      body,
      addedKeys: [`attribute:${attribute.className}.${attribute.name}`],
      basis: null,
      summary: `将追加属性“${attribute.className}.${attribute.name}”，并在写入后同源回读核对。`,
    };
  }

  if (!addedObjects.length && !addedAttributes.length && addedRelationships.length === 1) {
    const relationship = addedRelationships[0]!;
    const objectNames = new Set(platform.objects.map(item => item.className));
    const attributeNames = new Set(platform.attributes.map(item => JSON.stringify([item.className, item.name])));
    if (!relationship.description) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_DESCRIPTION_REQUIRED",
        `关系 ${relationship.relationship} 没有可由平台保存的关系说明。`,
        "请先补充唯一的关系说明后重新核对；本次未写入。");
      return blocked();
    }
    if (!objectNames.has(relationship.fromClass) || !objectNames.has(relationship.toClass)) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_ENDPOINT_MISSING",
        `关系 ${relationship.relationship} 的端点对象在平台正式定义中不可见。`,
        "请先发布端点对象或核对当前可见范围；本次未写入。");
      return blocked();
    }
    if ((relationship.fromField && !attributeNames.has(JSON.stringify([relationship.fromClass, relationship.fromField]))) ||
        (relationship.toField && !attributeNames.has(JSON.stringify([relationship.toClass, relationship.toField])))) {
      addIssue(blockers, "PLATFORM_ONTOLOGY_RELATIONSHIP_FIELD_MISSING",
        `关系 ${relationship.relationship} 的连接字段在平台正式属性中不可见。`,
        "请先确认端点主键/连接字段已发布；本次未写入。");
      return blocked();
    }
    const endpointIssues = [
      targetAttributionIssue(attribution, `object:${relationship.fromClass}`, `起点对象 ${relationship.fromClass}`),
      targetAttributionIssue(attribution, `object:${relationship.toClass}`, `终点对象 ${relationship.toClass}`),
      relationship.fromField ? targetAttributionIssue(
        attribution, `attribute:${relationship.fromClass}.${relationship.fromField}`,
        `起点字段 ${relationship.fromClass}.${relationship.fromField}`,
      ) : null,
      relationship.toField ? targetAttributionIssue(
        attribution, `attribute:${relationship.toClass}.${relationship.toField}`,
        `终点字段 ${relationship.toClass}.${relationship.toField}`,
      ) : null,
    ].filter((item): item is PublishBlocker => item !== null);
    if (endpointIssues.length) {
      blockers.push(...endpointIssues);
      return blocked();
    }
    const body: JsonObject = {
      relationship: relationship.relationship,
      fromclass: relationship.fromClass,
      toclass: relationship.toClass,
      desc: relationship.description,
      fromField: relationship.fromField,
      toField: relationship.toField,
      owner: relationship.owner,
      synonyms: relationship.synonyms,
      designDecisions: relationship.designDecisions,
    };
    return {
      kind: "create_relationship",
      operation: "createRelationship",
      path: "/ontology/model/relationship/create",
      body,
      addedKeys: [`relationship:${relationship.relationship}`],
      basis: null,
      summary: `将追加关系“${relationship.relationship}”，并在写入后同源回读核对。`,
    };
  }

  addIssue(blockers, "PLATFORM_ONTOLOGY_MULTI_CHANGE_UNSUPPORTED",
    "当前差异需要多次写入才能完成，平台没有整本体原子写入契约，不能逐项盲写或把部分成功报为完成。",
    "请等待平台提供原子批量接口，或由用户明确决定是否采用可回滚的受控分步流程；本次未写入。");
  return blocked();
}

function writePlanFromStep(step: PublishStep): WritePlan {
  return {
    kind: step.kind,
    operation: step.operation,
    path: step.path,
    body: step.body,
    addedKeys: [...step.definitionKeys],
    summary: step.summary,
    basis: null,
  };
}

function writePlanFromPublishPlan(plan: PublishPlan, progress: PublishPlanProgress | null = null): WritePlan {
  if (plan.mode === "blocked") {
    return {
      kind: "blocked", operation: null, path: null, body: null, addedKeys: [],
      summary: plan.blockers[0]?.message ?? "当前差异不能安全分步发布，未写入任何内容。", basis: null,
    };
  }
  if (plan.mode === "noop") {
    return {
      kind: "noop", operation: null, path: null, body: null, addedKeys: [],
      summary: plan.summary, basis: null,
    };
  }
  if (progress && progress.completedCount < plan.steps.length) {
    return writePlanFromStep(plan.steps[progress.completedCount]!);
  }
  return writePlanFromStep(plan.steps[0]!);
}
export interface PlatformOntologyPublishInspectOptions {
  ignoredIntentId?: string;
  action?: "start" | "resume" | "stop";
  planId?: string;
}

export async function inspectPlatformOntologyPublish(
  host: PanelOperationHost,
  ontologyId: number,
  options?: string | PlatformOntologyPublishInspectOptions,
): Promise<PlatformOntologyPublishPreview> {
  const opts: PlatformOntologyPublishInspectOptions = typeof options === "string" ? { ignoredIntentId: options } : options ?? {};
  const action = opts.action ?? "start";
  const source = await readSelectedDraft(host, ontologyId);
  const platform = await readPlatformFormalOntology(host);
  const attribution = await readPositivePublishAttribution(host, source.projectId, source.ontologyId, opts.ignoredIntentId, platform);
  const baseBlockers: PublishBlocker[] = [...source.model.blockers, ...platform.blockers, ...attribution.blockers];
  checkCrossAliasAmbiguities(source.model, platform, baseBlockers);
  const diff = buildPlatformOntologyDiff(source.model, platform, attribution);
  const countsBase = diffCounts(diff);
  const history = await readPublishPlanAttempts(host, opts.ignoredIntentId);
  const stopHistoryOffset = baseBlockers.length;
  if (!history.ok) addIssue(baseBlockers, "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_UNAVAILABLE",
    "未能读取发布计划历史，无法排除同目标已有在途、未知或未完成分步发布。",
    "请等待操作存储恢复后重新读取；本次不会写入或重放。");
  if (history.malformed) addIssue(baseBlockers, "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_INCOMPLETE",
    "发布计划历史中存在无法核验的计划正文，无法证明当前没有同目标未完成发布。",
    "请先核对发布记录与平台正式本体；无法核验时不会自动发布。");
  const owner = host.executor.owner;
  const pending = action === "start"
    ? activePublishesForTarget(history.attempts, source.projectId, source.ontologyId, platform.digest, source.source.digest, owner)
    : [];
  let active: typeof pending[number] | undefined = pending[0];
  let selectedPlan: PublishPlan;
  let selectedProgress: PublishPlanProgress | null = null;
  let basis: PublishBasis | null = null;
  let actionBlocker: PublishBlocker | null = null;
  let currentRuleMatches = false;
  if (action === "start") {
    let rule: RuleSnapshot | undefined;
    let witness: string | null = null;
    const append = useRuleAppend(source.model, diff);
    const unchanged = !countsBase.added && !countsBase.modified && !countsBase.removed;
    if (active && pending.length === 1 && active.progress.status === "unknown" &&
        active.plan.ownerId === owner.userId && active.plan.domainId === owner.domainId &&
        !baseBlockers.length && platform.complete && attribution.status !== "incomplete" && !attribution.conflictingKeys.length &&
        active.plan.steps.length === 1 && active.plan.steps[0]?.kind === "append_json_rule" &&
        (unchanged || (append && active.plan.sourceDigest !== source.source.digest))) {
      const { plan, progress } = active;
      const original = history.attempts.find(item => item.id === progress.latestIntentId && item.plan.hash === plan.hash);
      if (original) {
        try {
          rule = await readScopedRule(host, platform);
          witness = verifiedAppendBaseline(original, history.attempts, source.model, platform, rule);
        } catch {
          // Missing or ambiguous proof never clears a blocker.
        }
      }
      if (witness && append) active = undefined;
      else if (witness && unchanged) {
        currentRuleMatches = history.attempts.some(item => (item === original || item.plan.unknownAppendWitness === witness) &&
          item.plan.sourceDigest === source.source.digest && item.plan.sourceVersion === source.source.version);
      }
    }
    if (active) {
      selectedPlan = active.plan;
      selectedProgress = active.progress;
      const activeOwnedByCurrentUser = active.plan.ownerId === owner.userId && active.plan.domainId === owner.domainId;
      actionBlocker = activeOwnedByCurrentUser
        ? issue("PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN",
          `存在未完成的发布计划（已完成 ${active.progress.completedCount}/${active.progress.totalCount} 步，状态 ${active.progress.status}）。旧计划不会自动重放任何步骤，请使用“继续”“核对”或“停止”入口。`,
          "旧计划不会自动重放；请先核对平台正式定义，再决定继续或停止。")
        : issue("PLATFORM_ONTOLOGY_PUBLISH_PLAN_FORBIDDEN",
          `同一本体存在其他用户发起的未完成发布计划（意图 ${active.progress.latestIntentId ?? "-"}，状态 ${active.progress.status}）；当前身份不能继续、停止或覆盖。`,
          "请由原发起用户核对计划，或由具备权限的管理员只读核对平台正式定义；本次未写入任何内容。");
    } else {
      let rule: RuleSnapshot | undefined;
      if (!rule && !baseBlockers.length && append) {
        try { rule = await readScopedRule(host, platform); } catch {
          addIssue(baseBlockers, "PLATFORM_ONTOLOGY_RULE_UNSAFE", "无法核实当前域的完整 JSONRule，未写入。",
            "请检查当前域读取权限，或检查是否有导入接口无法保留的扩展字段。");
        }
      }
      selectedPlan = buildPublishPlan(source.model, platform, attribution, diff, baseBlockers, owner, source.source.digest, rule, witness ?? undefined);
      if (selectedPlan.mode === "staged" && !dedupeBlockers(baseBlockers).length) {
        const priorAttempts = history.attempts.filter(attempt => attempt.plan.hash === selectedPlan.hash).length;
        basis = buildPublishPlanBasis(source.projectId, source.ontologyId, source, platform, attribution, selectedPlan,
          "start", priorAttempts, platform.digest);
      }
    }
  } else {
    if (!opts.planId) {
      throw new HttpError(400, "请明确选择要继续或停止的分步发布计划；未写入任何内容", "PLATFORM_ONTOLOGY_PUBLISH_PLAN_REQUIRED");
    }
    const found = history.attempts.find(attempt => attempt.plan.hash === opts.planId &&
      attempt.plan.projectId === source.projectId && attempt.plan.ontologyId === source.ontologyId);
    if (!found) {
      throw new HttpError(404, "未找到所选本体对应的分步发布计划；未写入任何内容", "PLATFORM_ONTOLOGY_PUBLISH_PLAN_NOT_FOUND");
    }
    selectedPlan = found.plan;
    if (selectedPlan.domainId !== owner.domainId || selectedPlan.ownerId !== owner.userId) {
      throw new HttpError(403, "该分步发布计划属于其他用户，当前身份不能继续或停止；未写入任何内容", "PLATFORM_ONTOLOGY_PUBLISH_PLAN_FORBIDDEN");
    }
    selectedProgress = publishPlanProgress(selectedPlan, history.attempts, platform.digest, source.source.digest, owner);
    if (action === "resume") {
      if (!selectedProgress.canResume) {
        actionBlocker = selectedProgress.resumeBlocker ?? issue("PLATFORM_ONTOLOGY_PUBLISH_RESUME_BLOCKED",
          "当前分步计划不能安全继续，必须先只读核对平台正式定义。",
          "请使用“核对”查看已生效和未完成范围；不会自动重放未知步骤。");
      } else {
        basis = buildPublishPlanBasis(source.projectId, source.ontologyId, source, platform, attribution, selectedPlan,
          "resume", selectedProgress.attempts, platform.digest);
      }
    } else {
      if (!selectedProgress.canStop) {
        actionBlocker = issue("PLATFORM_ONTOLOGY_PUBLISH_STOP_BLOCKED",
          "当前分步计划仍在执行或已结束，不能标记为停止。",
          "请等待原请求结束或刷新核对；不会自动重写平台定义。");
      } else {
        basis = buildPublishPlanBasis(source.projectId, source.ontologyId, source, platform, attribution, selectedPlan,
          "stop", selectedProgress.attempts, platform.digest);
      }
    }
  }
  const stopHistoryBlockers = action === "stop" ? baseBlockers.slice(stopHistoryOffset) : [];
  const blockers = dedupeBlockers([
    ...(action === "stop" ? stopHistoryBlockers : baseBlockers),
    ...(action === "stop" ? [] : (selectedPlan.blockers ?? [])),
    ...(actionBlocker ? [actionBlocker] : []),
    ...(selectedProgress?.resumeBlocker && action === "resume" ? [selectedProgress.resumeBlocker] : []),
  ]);
  const platformObjectKeys = new Set(platform.objects.map(item => item.className));
  const platformAttributeKeys = new Set(platform.attributes.map(item => JSON.stringify([item.className, item.name])));
  const platformRelationshipKeys = new Set(platform.relationships.map(item => item.relationship));
  const unverifiedMatched = [
    ...source.model.objects.filter(item => platformObjectKeys.has(item.className)).map(objectDefinitionKey),
    ...source.model.attributes.filter(item => platformAttributeKeys.has(JSON.stringify([item.className, item.name]))).map(attributeDefinitionKey),
    ...source.model.relationships.filter(item => platformRelationshipKeys.has(item.relationship)).map(relationshipDefinitionKey),
  ].filter((key, index, all) => all.indexOf(key) === index && !verifiedAttributionKey(attribution, key)).sort();
  const plan = selectedProgress && action !== "start"
    ? writePlanFromPublishPlan(selectedPlan, selectedProgress)
    : writePlanFromPublishPlan(selectedPlan);
  const effectivePlan: WritePlan = blockers.length || actionBlocker ? { ...plan, basis: null } : { ...plan, basis };
  const previewPlan: PublishPlan = { ...selectedPlan, blockers };
  const constraints = {
    status: "unknown" as const,
    platformComparable: false as const,
    draftCount: source.model.constraints.length,
    message: selectedPlan.constraints.message,
  };
  const summary = action === "start" && active
    ? `${selectedPlan.summary} ${active.progress.summary}`
    : action === "start"
      ? `${diffSummary(diff, source.model.constraints.length)}。${selectedPlan.summary}`
      : `${selectedProgress?.summary ?? selectedPlan.summary} ${selectedPlan.summary}`;
  const limitations = [
    "平台正式定义读取接口不返回版本令牌；平台版本记录为不可用，仅记录平台定义摘要。",
    CONSTRAINT_MESSAGE,
    "本流程是受控分步发布，平台没有原子批量提交或回滚能力；中断后可能部分生效，必须继续、核对或停止，不能视为整套原子成功。",
    "每一步仅在 Java 创建/修改/删除回执符合契约、平台正式定义同源回读和并发基线一致时才记为完成；未知步骤不会自动重放。",
  ];
  if (selectedPlan.unknownAppendWitness) limitations.push("旧发布回执仍未知。已独立核对当前平台定义，本次仅追加新定义，不重放旧请求，也不认领历史定义。");
  if (selectedPlan.constraints.status !== "none_declared") limitations.push(selectedPlan.constraints.message);
  if (selectedPlan.destructive) limitations.push("计划包含修改或删除步骤；这些步骤需要单独的破坏性变更确认，且只允许处理已确认归属且有完整回读边界的定义。");
  if (attribution.status === "unavailable") limitations.push("未取得同域、同项目、同本体的正向发布确认与正式回读记录；无法确认归属的平台定义只列为未归属并保持未动，不推断删除。");
  else if (attribution.status === "incomplete") limitations.push("正向发布归属记录不完整或不可验证；本次不据此推断删除，也不能把同名平台定义当作追加目标。");
  if (attribution.conflictingKeys.length) limitations.push(`以下定义存在跨项目/跨本体归属冲突，不能据此认领或删除：${attribution.conflictingKeys.slice(0, 8).join("、")}${attribution.conflictingKeys.length > 8 ? " 等" : ""}。`);
  if (unverifiedMatched.length) limitations.push(`平台中有 ${unverifiedMatched.length} 项与工作稿同名或同标识，但缺少可验证的正向发布归属；它们不会被当作本轮追加目标或删除依据。`);
  if (countsBase.unattributed) limitations.push(`平台已有 ${countsBase.unattributed} 项未归属定义，本次保留未动，也不会覆盖其内容。`);
  if (source.model.workDraftMetadata.length) limitations.push(`${source.model.workDraftMetadata.join("、")}保留在格物工作稿，不作为平台正式对象、属性或关系写入。`);
  if (platform.interfaceTypes.length) limitations.push(`平台已有 ${platform.interfaceTypes.length} 个接口类型，属于未托管定义，本次保持未动。`);
  const preview: PlatformOntologyPublishPreview = {
    projectId: source.projectId,
    ontologyId: source.ontologyId,
    source: source.source,
    sourceVersion: source.source.version,
    namespace: source.source.namespace,
    draftDigest: source.source.digest,
    platform: {
      digest: platform.digest,
      complete: platform.complete,
      versionAvailable: false,
      counts: { objects: platform.objects.length, attributes: platform.attributes.length,
        relationships: platform.relationships.length, interfaceTypes: platform.interfaceTypes.length },
    },
    platformDigest: platform.digest,
    platformVersionAvailable: false,
    attribution: {
      status: attribution.status,
      source: attribution.source,
      recordCount: attribution.recordCount,
      definitionKeyCount: attribution.definitionKeys.length,
      conflictingKeys: [...attribution.conflictingKeys],
      unverifiedMatched,
      unsettled: attribution.unsettled,
      digest: attribution.digest,
    },
    diff,
    constraints,
    counts: { ...countsBase, constraintsUnknown: source.model.constraints.length },
    destructive: selectedPlan.destructive || diff.objects.removed.length + diff.attributes.removed.length + diff.relationships.removed.length > 0,
    publishPlan: previewPlan,
    activePublish: selectedProgress,
    ...(currentRuleMatches ? { currentRuleMatches: true } : {}),
    plan: effectivePlan,
    capability: {
      available: Boolean(basis) && effectivePlan.kind !== "blocked" && blockers.length === 0 && !actionBlocker,
      code: blockers[0]?.code ?? null,
      required: blockers[0]?.nextStep ?? null,
    },
    blocker: blockers[0] ?? null,
    blockers,
    summary,
    limitations: [...new Set(limitations)],
    unmanaged: { interfaceTypes: platform.interfaceTypes.length, workDraftMetadata: source.model.workDraftMetadata },
    basis,
    zeroWrites: true,
  };
  logger.info(
    `platform ontology publish preflight project=${preview.projectId} ontology=${preview.ontologyId} ` +
    `action=${action} plan=${selectedPlan.hash.slice(0, 12)} steps=${selectedPlan.steps.length} completed=${selectedProgress?.completedCount ?? 0} ` +
    `expectedVersion=${preview.sourceVersion || "-"} actualVersion=${preview.sourceVersion || "-"} ` +
    `draftDigest=${preview.draftDigest.slice(0, 12)} platformDigest=${preview.platformDigest.slice(0, 12)} ` +
    `attribution=${preview.attribution.status} records=${preview.attribution.recordCount} ` +
    `added=${preview.counts.added} modified=${preview.counts.modified} removed=${preview.counts.removed} ` +
    `unattributed=${preview.counts.unattributed} constraints=unknown plan=${preview.plan.kind} writes=0`,
  );
  return preview;
}

export function platformOntologyPublishBlocked(preview: PlatformOntologyPublishPreview): HttpError {
  const blocker = preview.blocker ?? {
    code: PLATFORM_ONTOLOGY_PUBLISH_BLOCKED,
    message: "当前差异不在平台可安全原子写入的范围内，未写入任何内容。",
    nextStep: "请核对差异和限制后重新选择；本次不会自动重试。",
  };
  const status = blocker.code === "PLATFORM_ONTOLOGY_SELECTION_REQUIRED"
    ? 400 : blocker.code === "PLATFORM_ONTOLOGY_SELECTION_INVALID" ? 409 : 409;
  return new HttpError(status, blocker.message, blocker.code, { preview });
}




const BASIS_HASH = /^[a-f0-9]{64}$/;

function parseConfirmedBasis(value: unknown): PublishBasis {
  const record = asRecord(value);
  const definitionKeys = Array.isArray(record?.definitionKeys) ? record!.definitionKeys : null;
  if (!record || record.version !== 1 ||
      !Number.isSafeInteger(record.projectId) || Number(record.projectId) <= 0 ||
      !Number.isSafeInteger(record.ontologyId) || Number(record.ontologyId) <= 0 ||
      typeof record.sourceVersion !== "string" ||
      typeof record.sourceDigest !== "string" || !BASIS_HASH.test(record.sourceDigest) ||
      typeof record.platformDigest !== "string" || !BASIS_HASH.test(record.platformDigest) ||
      typeof record.attributionDigest !== "string" || !BASIS_HASH.test(record.attributionDigest) ||
      typeof record.changeSetDigest !== "string" || !BASIS_HASH.test(record.changeSetDigest) ||
      typeof record.expectedPostPlatformDigest !== "string" || !BASIS_HASH.test(record.expectedPostPlatformDigest) ||
      typeof record.basisDigest !== "string" || !BASIS_HASH.test(record.basisDigest) ||
      !definitionKeys || definitionKeys.some(key => typeof key !== "string" || !DEFINITION_KEY_PATTERN.test(key)) ||
      new Set(definitionKeys).size !== definitionKeys.length) {
    throw new HttpError(409, "缺少与本次确认一致的本体基线，请重新核对差异并发起确认；未写入任何内容", PLATFORM_ONTOLOGY_CONFIRMATION_REQUIRED);
  }
  const plan = record.publishPlan === undefined ? null : record.publishPlan;
  let planFields: Record<string, unknown> = {};
  if (plan !== null) {
    if (!validPublishPlan(plan) || typeof record.planHash !== "string" || record.planHash !== plan.hash ||
        (record.action !== "start" && record.action !== "resume" && record.action !== "stop") ||
        typeof record.attempt !== "number" || !Number.isSafeInteger(record.attempt) || record.attempt < 0 ||
        plan.projectId !== Number(record.projectId) || plan.ontologyId !== Number(record.ontologyId) ||
        plan.definitionKeys.length !== definitionKeys.length || plan.definitionKeys.some(key => !definitionKeys.includes(key)) ||
        record.expectedPostPlatformDigest !== (plan.steps.at(-1)?.afterDigest ?? plan.platformDigest)) {
      throw new HttpError(409, "分步发布确认计划已损坏或与本体基线不一致，请重新预检；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
    }
    const sourceMatchesPlan = plan.sourceVersion === record.sourceVersion && plan.sourceDigest === record.sourceDigest;
    const platformMatchesPlanPrefix = plan.platformDigest === record.platformDigest ||
      plan.steps.some(step => step.afterDigest === record.platformDigest);
    if (record.action !== "stop" && (!sourceMatchesPlan ||
        (record.action === "start" && plan.platformDigest !== record.platformDigest) ||
        (record.action === "resume" && !platformMatchesPlanPrefix))) {
      throw new HttpError(409, "分步发布确认依据与原始计划或当前回读基线不一致，请重新核对；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
    }
    planFields = { planHash: record.planHash, publishPlan: plan, action: record.action, attempt: record.attempt };
  } else if (record.planHash !== undefined || record.action !== undefined || record.attempt !== undefined) {
    throw new HttpError(409, "分步发布确认计划缺少计划正文，请重新预检；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  const core = {
    version: 1 as const,
    projectId: Number(record.projectId),
    ontologyId: Number(record.ontologyId),
    sourceVersion: record.sourceVersion,
    sourceDigest: record.sourceDigest,
    platformDigest: record.platformDigest,
    attributionDigest: record.attributionDigest,
    changeSetDigest: record.changeSetDigest,
    expectedPostPlatformDigest: record.expectedPostPlatformDigest,
    definitionKeys: definitionKeys as string[],
    ...planFields,
  };
  if (digest(core) !== record.basisDigest) {
    throw new HttpError(409, "本体确认基线摘要不一致，请重新核对差异并发起确认；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  return { ...core, basisDigest: record.basisDigest } as PublishBasis;
}

function writeLogFacts(
  intentId: string | undefined,
  basis: PublishBasis,
  operation: string | null,
  expectedVersion: string,
  actualVersion: string,
  actualPlatformDigest: string,
  actualSourceDigest: string,
  httpStatus: number | null,
): string {
  return `intent=${intentId || "-"} project=${basis.projectId} ontology=${basis.ontologyId} operation=${operation || "-"} ` +
    `expectedVersion=${expectedVersion || "-"} actualVersion=${actualVersion || "-"} ` +
    `expectedPlatformDigest=${basis.expectedPostPlatformDigest.slice(0, 12)} actualPlatformDigest=${actualPlatformDigest ? actualPlatformDigest.slice(0, 12) : "-"} ` +
    `expectedSourceDigest=${basis.sourceDigest.slice(0, 12)} actualSourceDigest=${actualSourceDigest ? actualSourceDigest.slice(0, 12) : "-"} ` +
    `expectedAttributionDigest=${basis.attributionDigest.slice(0, 12)} httpStatus=${httpStatus === null ? "-" : httpStatus}`;
}

function completedResult(
  live: PlatformOntologyPublishPreview,
  basis: PublishBasis,
  operation: string | null,
  after: PlatformOntologyPublishPreview | null,
  applied: boolean,
  status: "executed" | "already_synchronized",
  attribution: { attributable: boolean; definitionKeys: string[] },
): PlatformOntologyPublishResult {
  const platformDigestAfter = after?.platformDigest ?? basis.expectedPostPlatformDigest;
  const sourceDigestAfter = after?.draftDigest ?? basis.sourceDigest;
  const sourceReadback = Boolean(after) && after!.draftDigest === basis.sourceDigest &&
    after!.source.version === basis.sourceVersion;
  const platformReadback = Boolean(after) && after!.platform.complete &&
    after!.platformDigest === basis.expectedPostPlatformDigest;
  const verification: PublishVerification = {
    complete: sourceReadback && platformReadback,
    platformReadback,
    sourceReadback,
    platformDigestBefore: basis.platformDigest,
    platformDigestAfter,
    sourceDigestBefore: basis.sourceDigest,
    sourceDigestAfter,
    sourceVersionBefore: basis.sourceVersion,
    sourceVersionAfter: after?.source.version ?? live.source.version,
    constraintsVerified: false,
    platformVersionVerified: false,
  };
  const message = status === "already_synchronized"
    ? "平台正式定义当前已与工作稿匹配，本次只读匹配、没有执行写入，不建立归属；约束和平台版本令牌不在可核对范围。"
    : verification.complete
      ? "对象、属性或关系的本次确认变更已写入并从平台同源回读一致；约束和平台版本令牌不在可核对范围。"
      : "平台已回读确认本次快照写入结果，但当前格物工作稿在写入期间已经变化；请刷新核对，未自动重试。";
  return {
    status,
    applied,
    operation,
    projectId: basis.projectId,
    ontologyId: basis.ontologyId,
    sourceVersion: basis.sourceVersion,
    verification,
    message,
    constraints: after?.constraints ?? live.constraints,
    limitations: after?.limitations ?? live.limitations,
    attribution: {
      attributable: attribution.attributable,
      definitionKeys: [...attribution.definitionKeys],
      basisDigest: basis.basisDigest,
    },
  };
}

function publishedStepStatus(step: PublishStep): number {
  return step.kind.startsWith("create_") ? 201 : 200;
}

function completedPrefixForPlan(plan: PublishPlan, platformDigest: string): number {
  if (platformDigest === plan.platformDigest) return 0;
  const index = plan.steps.findIndex(step => step.afterDigest === platformDigest);
  return index >= 0 ? index + 1 : -1;
}

function persistedPublishProgress(
  plan: PublishPlan,
  basis: PublishBasis,
  status: PersistedPublishProgress["status"],
  completed: PersistedPublishProgress["completed"],
  currentStep: PersistedPublishProgress["currentStep"],
  lastError: PersistedPublishProgress["lastError"],
  platformDigest: string,
): PersistedPublishProgress {
  return {
    version: 1,
    planHash: plan.hash,
    action: basis.action ?? "start",
    attempt: basis.attempt ?? 0,
    status,
    completed: completed.map(item => ({ ...item })),
    currentStep: currentStep ? { ...currentStep } : null,
    lastError: lastError ? { ...lastError } : null,
    platformVersion: { available: false, digest: platformDigest },
  };
}

function startedCurrentStep(step: PublishStep): NonNullable<PersistedPublishProgress["currentStep"]> {
  return {
    id: step.id, index: step.index, requestKey: step.requestKey,
    beforeDigest: step.beforeDigest, afterDigest: step.afterDigest, state: "started",
  };
}

function terminalCurrentStep(
  step: PublishStep,
  state: "unknown" | "failed",
  code: string,
  message: string,
  retryable?: boolean,
): NonNullable<PersistedPublishProgress["currentStep"]> {
  return {
    ...startedCurrentStep(step), state, errorCode: code, errorMessage: message,
    ...(typeof retryable === "boolean" ? { retryable } : {}),
  };
}

async function savePublishProgress(
  host: PanelOperationHost,
  intentId: string,
  progress: PersistedPublishProgress,
): Promise<boolean> {
  try {
    return await panelOperationStore.setGewuPublishProgress(host.executor.owner, intentId, progress);
  } catch {
    return false;
  }
}

async function claimPublishProgress(
  host: PanelOperationHost,
  intentId: string,
  planHash: string,
  progress: PersistedPublishProgress,
): Promise<boolean> {
  try {
    return await panelOperationStore.claimGewuPublishExecution(host.executor.owner, intentId, planHash, progress);
  } catch {
    return false;
  }
}

function fallbackPlanState(
  plan: PublishPlan,
  progress: PersistedPublishProgress,
  outcomeKind: string,
  platformDigest: string,
  intentId?: string,
): PublishPlanProgress {
  const completedCount = progress.completed.length;
  const completedSteps = plan.steps.slice(0, completedCount);
  const pendingSteps = plan.steps.slice(completedCount);
  const status: PublishPlanProgress["status"] = progress.status === "completed" ? "completed"
    : progress.status === "stopped" ? "stopped"
      : progress.status === "unknown" ? "unknown"
        : progress.status === "failed" ? "failed"
          : outcomeKind === "unknown" ? "unknown" : "in-flight";
  const unknownStepIds = progress.currentStep?.state === "unknown" || progress.status === "unknown"
    ? [progress.currentStep?.id ?? plan.steps[completedCount]?.id ?? plan.steps.at(-1)?.id].filter((id): id is string => Boolean(id))
    : [];
  const failedStepId = progress.currentStep?.state === "failed" || progress.status === "failed"
    ? progress.currentStep?.id ?? null : null;
  return {
    planHash: plan.hash, planOwnerIntentId: intentId ?? null, ownerId: plan.ownerId, domainId: plan.domainId,
    projectId: plan.projectId, ontologyId: plan.ontologyId, status,
    attempts: progress.attempt + 1, latestIntentId: intentId ?? null,
    completedStepIds: completedSteps.map(step => step.id),
    completedDefinitionKeys: [...new Set(completedSteps.flatMap(step => step.definitionKeys))].sort(),
    pendingStepIds: pendingSteps.map(step => step.id),
    pendingDefinitionKeys: [...new Set(pendingSteps.flatMap(step => step.definitionKeys))].sort(),
    unknownStepIds,
    failedStepId,
    remainingDestructiveKeys: [...new Set(pendingSteps.filter(step => step.destructive).flatMap(step => step.definitionKeys))].sort(),
    canResume: false, canStop: status !== "completed" && status !== "stopped" && status !== "in-flight",
    resumeBlocker: null, lastError: progress.lastError,
    platformVersion: { available: false, digest: platformDigest },
    completedCount, totalCount: plan.steps.length,
    summary: status === "completed"
      ? `分步发布已完成：${completedCount}/${plan.steps.length} 步均已回读一致。`
      : `分步发布状态：${status}，已完成 ${completedCount}/${plan.steps.length} 步；未完成步骤不会自动执行。`,
  };
}

async function planStateAfterAttempt(
  host: PanelOperationHost,
  plan: PublishPlan,
  basis: PublishBasis,
  progress: PersistedPublishProgress,
  outcomeKind: string,
  platformDigest: string,
  sourceDigest: string,
  intentId?: string,
): Promise<PublishPlanProgress> {
  try {
    const read = await readPublishPlanAttempts(host, intentId);
    if (read.ok && !read.malformed) {
      const synthetic: PublishPlanAttempt = {
        id: `\uffff${intentId ?? ""}`, plan, action: basis.action ?? "start", attempt: basis.attempt ?? 0,
        basis, outcome: { kind: outcomeKind }, progress,
      };
      return publishPlanProgress(plan, [...read.attempts, synthetic], platformDigest, sourceDigest, host.executor.owner);
    }
  } catch {
    // Fall back to the durable attempt snapshot below; never infer success from a failed history read.
  }
  return fallbackPlanState(plan, progress, outcomeKind, platformDigest, intentId);
}

function latestPublishAttemptForPlan(attempts: PublishPlanAttempt[], plan: PublishPlan): PublishPlanAttempt | null {
  return attempts.filter(attempt => attempt.plan.hash === plan.hash &&
    attempt.plan.projectId === plan.projectId && attempt.plan.ontologyId === plan.ontologyId &&
    attempt.plan.ownerId === plan.ownerId && attempt.plan.domainId === plan.domainId)
    .sort((a, b) => a.attempt - b.attempt || a.id.localeCompare(b.id))
    .at(-1) ?? null;
}

function trustedReceiptCompletion(
  plan: PublishPlan,
  progress: PersistedPublishProgress | null,
): PersistedPublishProgress["completed"] {
  const completed: PersistedPublishProgress["completed"] = [];
  for (const item of progress?.completed ?? []) {
    const step = plan.steps[item.index];
    if (item.index !== completed.length || item.verifiedBy !== "receipt" || !step ||
        step.id !== item.id || step.requestKey !== item.requestKey || step.afterDigest !== item.afterDigest) break;
    completed.push({ ...item });
  }
  return completed;
}

function stoppedPlanResult(
  basis: PublishBasis,
  plan: PublishPlan,
  state: PublishPlanProgress,
  live: PlatformOntologyPublishPreview,
  drifted: boolean,
): PlatformOntologyPublishResult {
  const sourceReadback = live.draftDigest === basis.sourceDigest && live.sourceVersion === basis.sourceVersion;
  return {
    status: "stopped",
    applied: false,
    operation: "stopPublishPlan",
    projectId: basis.projectId,
    ontologyId: basis.ontologyId,
    sourceVersion: basis.sourceVersion,
    verification: {
      complete: false,
      platformReadback: false,
      sourceReadback,
      platformDigestBefore: basis.platformDigest,
      platformDigestAfter: live.platformDigest,
      sourceDigestBefore: basis.sourceDigest,
      sourceDigestAfter: live.draftDigest,
      sourceVersionBefore: basis.sourceVersion,
      sourceVersionAfter: live.sourceVersion,
      constraintsVerified: false,
      platformVersionVerified: false,
    },
    message: drifted
      ? `分步发布已停止：仅记录停止，原可信完成 ${state.completedCount}/${plan.steps.length} 步，未知或未完成范围继续保留为未完成。当前平台或工作稿已偏离旧计划基线；停止不表示未完成步骤成功，不建立新的归属，也不会回滚或自动重放，请重新预检。`
      : `分步发布已停止：原可信完成 ${state.completedCount}/${plan.steps.length} 步，未知或未完成范围不计为完成；停止只解除旧计划控制，不回滚已生效部分，不建立新的归属，也不会自动继续或重试。`,
    constraints: { status: "unknown", platformComparable: false, message: plan.constraints.message },
    limitations: [
      ...live.limitations,
      "停止操作仅记录旧计划终止，不执行平台删除、回滚、补偿写入或自动重试；未知步骤不会被提升为完成，也不据此建立归属。",
    ],
    attribution: { attributable: false, definitionKeys: [], basisDigest: basis.basisDigest },
    planHash: plan.hash,
    planState: state,
  };
}

function stagedPublishResult(
  basis: PublishBasis,
  plan: PublishPlan,
  source: DraftRecord,
  platform: PlatformModel,
  planState: PublishPlanProgress,
  status: "executed" | "stopped",
  applied: boolean,
  operation: string | null,
  message: string,
): PlatformOntologyPublishResult {
  const sourceReadback = source.source.digest === basis.sourceDigest && source.source.version === basis.sourceVersion;
  const expectedDigest = plan.steps.at(-1)?.afterDigest ?? plan.platformDigest;
  const platformReadback = status === "executed" && platform.complete && platform.digest === expectedDigest;
  const completedKeys = [...new Set(planState.completedStepIds.flatMap(id => {
    const step = plan.steps.find(item => item.id === id);
    return step && !step.kind.startsWith("delete_") ? step.definitionKeys : [];
  }))];
  const complete = platformReadback && sourceReadback && planState.status === "completed";
  return {
    status,
    applied,
    operation,
    projectId: basis.projectId,
    ontologyId: basis.ontologyId,
    sourceVersion: basis.sourceVersion,
    verification: {
      complete,
      platformReadback,
      sourceReadback,
      platformDigestBefore: basis.platformDigest,
      platformDigestAfter: platform.digest,
      sourceDigestBefore: basis.sourceDigest,
      sourceDigestAfter: source.source.digest,
      sourceVersionBefore: basis.sourceVersion,
      sourceVersionAfter: source.source.version,
      constraintsVerified: false,
      platformVersionVerified: false,
    },
    message,
    constraints: { status: "unknown", platformComparable: false, message: plan.constraints.message },
    limitations: [
      "平台正式定义读取接口不返回版本令牌；仅记录平台定义摘要，不冒充平台版本。",
      CONSTRAINT_MESSAGE,
      "这是受控分步发布，平台没有原子回滚；中断后可能部分生效，必须继续、核对或停止。",
      "每一步仅在符合 Java 回执、同源回读、归属和并发基线时记为完成；未知步骤不会自动重放。",
    ],
    attribution: {
      attributable: completedKeys.length > 0,
      definitionKeys: completedKeys,
      basisDigest: basis.basisDigest,
    },
    planHash: plan.hash,
    planState,
  };
}

async function readPlanExecutionState(host: PanelOperationHost, ontologyId: number): Promise<{
  source: DraftRecord;
  platform: PlatformModel;
}> {
  const source = await readSelectedDraft(host, ontologyId);
  const platform = await readPlatformFormalOntology(host);
  return { source, platform };
}

async function publishStagedPlatformOntologyDefinition(
  host: PanelOperationHost,
  ontologyId: number,
  basis: PublishBasis,
  intentId?: string,
): Promise<PlatformOntologyPublishResult> {
  const plan = basis.publishPlan;
  const action = basis.action ?? "start";
  if (!plan || !validPublishPlan(plan) || basis.planHash !== plan.hash) {
    throw new HttpError(409, "分步发布确认计划不完整，请重新预检；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  const owner = host.executor.owner;
  if (plan.ownerId !== owner.userId || plan.domainId !== owner.domainId) {
    throw new HttpError(403, "该分步发布计划属于其他用户或域，当前身份不能执行；未写入任何内容", "PLATFORM_ONTOLOGY_PUBLISH_PLAN_FORBIDDEN");
  }
  if (plan.projectId !== basis.projectId || plan.ontologyId !== basis.ontologyId || plan.ontologyId !== ontologyId) {
    throw new HttpError(409, "分步发布计划的域、项目或本体与当前确认不一致；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  if (!intentId) {
    throw new HttpError(409, "未能绑定本次发布意图，无法安全记录分步进度；未写入任何内容", PLATFORM_ONTOLOGY_CONFIRMATION_REQUIRED);
  }
  const live = await inspectPlatformOntologyPublish(host, ontologyId, {
    ignoredIntentId: intentId,
    action,
    ...(action === "start" ? {} : { planId: plan.hash }),
  });
  if (action === "stop") {
    if (live.blockers.length || live.plan.kind === "blocked" || live.activePublish?.canStop !== true) {
      throw platformOntologyPublishBlocked(live);
    }
    if (!live.basis || stableJson(live.basis) !== stableJson(basis)) {
      throw new HttpError(409, "停止确认所依据的当前工作稿、平台回读或计划进度已经变化，请重新核对；未写入任何内容",
        PLATFORM_ONTOLOGY_BASIS_CHANGED);
    }
    let history: PublishAttemptRead;
    try {
      history = await readPublishPlanAttempts(host, intentId);
    } catch {
      throw new HttpError(409, "未能读取旧发布计划记录，不能安全记录停止；未写入任何内容",
        "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_UNAVAILABLE");
    }
    if (!history.ok || history.malformed) {
      throw new HttpError(409, "旧发布计划历史不完整，不能安全记录停止；未写入任何内容",
        "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_INCOMPLETE");
    }
    const prior = latestPublishAttemptForPlan(history.attempts, plan);
    const completed = trustedReceiptCompletion(plan, prior?.progress ?? null);
    const priorStep = prior?.progress?.currentStep ?? null;
    const preservedCurrent = priorStep && (priorStep.state === "unknown" || priorStep.state === "failed")
      ? { ...priorStep } : null;
    let priorError = prior?.progress?.lastError ? { ...prior.progress.lastError } : null;
    if (!priorError && prior?.outcome) {
      const outcome = asRecord(prior.outcome);
      if (outcome?.kind === "unknown") {
        priorError = { code: text(outcome.code) || "ACTION_OUTCOME_UNKNOWN",
          message: text(outcome.message) || "步骤结果未知", stepId: preservedCurrent?.id ?? null };
      } else if (outcome?.kind === "refusal" || outcome?.kind === "failure") {
        priorError = { code: text(outcome.code) || "PLATFORM_ONTOLOGY_PUBLISH_FAILED",
          message: text(outcome.message) || "步骤执行失败", stepId: preservedCurrent?.id ?? null };
      }
    }
    const stopped = persistedPublishProgress(plan, basis, "stopped", completed, preservedCurrent, priorError, live.platformDigest);
    if (!await claimPublishProgress(host, intentId, plan.hash, stopped)) {
      throw new HttpError(409, "同一目标已有发布请求在途或停止意图已失效，未重复记录；请等待并只读核对",
        "PLATFORM_ONTOLOGY_PUBLISH_IN_FLIGHT", { planHash: plan.hash });
    }
    const state = await planStateAfterAttempt(host, plan, basis, stopped, "success",
      live.platformDigest, live.draftDigest, intentId);
    const expectedCurrentPrefix = completed.length === 0
      ? plan.platformDigest : plan.steps[completed.length - 1]?.afterDigest;
    const drifted = !live.platform.complete || live.platformDigest !== expectedCurrentPrefix ||
      live.draftDigest !== plan.sourceDigest || live.sourceVersion !== plan.sourceVersion;
    logger.info(`platform ontology publish stopped ${writeLogFacts(intentId, basis, "stopPublishPlan", basis.sourceVersion,
      live.sourceVersion, live.platformDigest, live.draftDigest, null)} plan=${plan.hash.slice(0, 12)} trustedCompleted=${completed.length}/${plan.steps.length} unknown=${state.unknownStepIds.length} drifted=${drifted} writes=0`);
    return stoppedPlanResult(basis, plan, state, live, drifted);
  }
  if (live.blockers.length || live.plan.kind === "blocked") throw platformOntologyPublishBlocked(live);
  if (action === "start" && live.plan.kind === "noop") {
    if (live.platform.complete && live.platformDigest === basis.expectedPostPlatformDigest &&
        live.draftDigest === basis.sourceDigest && live.source.version === basis.sourceVersion) {
      return {
        status: "already_synchronized", applied: false, operation: null,
        projectId: basis.projectId, ontologyId: basis.ontologyId, sourceVersion: basis.sourceVersion,
        verification: {
          complete: true, platformReadback: true, sourceReadback: true,
          platformDigestBefore: basis.platformDigest, platformDigestAfter: live.platformDigest,
          sourceDigestBefore: basis.sourceDigest, sourceDigestAfter: live.draftDigest,
          sourceVersionBefore: basis.sourceVersion, sourceVersionAfter: live.source.version,
          constraintsVerified: false, platformVersionVerified: false,
        },
        message: "平台正式定义已与当前工作稿匹配，本次没有执行写入，不建立归属；约束和平台版本令牌不在可核对范围。",
        constraints: { status: "unknown", platformComparable: false, message: plan.constraints.message },
        limitations: live.limitations,
        attribution: { attributable: false, definitionKeys: [], basisDigest: basis.basisDigest },
        planHash: plan.hash, planState: live.activePublish,
      };
    }
    throw new HttpError(409, "平台正式定义或工作稿已变化，分步计划不再适用；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  if (!live.basis || stableJson(live.basis) !== stableJson(basis)) {
    throw new HttpError(409, "分步发布基线在确认后已经变化，请重新核对并发起确认；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  let history: PublishAttemptRead;
  try {
    history = await readPublishPlanAttempts(host, intentId);
  } catch {
    throw new HttpError(409, "未能读取分步发布历史，无法核对可信完成前缀；未写入任何内容",
      "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_UNAVAILABLE");
  }
  if (!history.ok || history.malformed) {
    throw new HttpError(409, "分步发布历史不完整，无法核对可信完成前缀；未写入任何内容",
      "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_INCOMPLETE");
  }
  const prior = latestPublishAttemptForPlan(history.attempts, plan);
  let completed = action === "resume" ? trustedReceiptCompletion(plan, prior?.progress ?? null) : [];
  if (completed.length >= plan.steps.length) {
    throw new HttpError(409, "该计划没有可由继续入口重新执行的未完成步骤，请只读核对；未写入任何内容",
      "PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT");
  }
  let execution = await readPlanExecutionState(host, ontologyId);
  let prefix = completedPrefixForPlan(plan, execution.platform.digest);
  let sourceMatches = execution.source.source.digest === basis.sourceDigest &&
    execution.source.source.version === basis.sourceVersion;
  if (!execution.platform.complete || prefix < 0 || prefix !== completed.length || !sourceMatches) {
    throw new HttpError(409,
      "当前平台正式定义或工作稿已经偏离已确认的可信完成前缀，不能执行或重放；未写入任何内容",
      "PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT", { planHash: plan.hash });
  }
  const initial = persistedPublishProgress(plan, basis, "running", completed, null, null, execution.platform.digest);
  if (!await claimPublishProgress(host, intentId, plan.hash, initial)) {
    throw new HttpError(409, "同一目标已有发布计划在途，或当前意图已终态/失效，本次未重复执行；请只读核对",
      "PLATFORM_ONTOLOGY_PUBLISH_IN_FLIGHT", { planHash: plan.hash });
  }

  // Re-read after the atomic claim so no concurrent writer or external change
  // can advance the trusted receipt prefix without a matching persisted receipt.
  execution = await readPlanExecutionState(host, ontologyId);
  prefix = completedPrefixForPlan(plan, execution.platform.digest);
  sourceMatches = execution.source.source.digest === basis.sourceDigest &&
    execution.source.source.version === basis.sourceVersion;
  if (!execution.platform.complete || prefix < 0 || prefix !== completed.length || !sourceMatches) {
    const failure = persistedPublishProgress(plan, basis, "failed", completed, null,
      { code: "PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT", message: "分步计划基线在派发前发生变化，未执行新的写入。", stepId: null },
      execution.platform.digest);
    await savePublishProgress(host, intentId, failure);
    throw new HttpError(409, "当前平台正式定义或工作稿已经偏离可信完成前缀，未执行新的写入；请重新预检",
      "PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT", { planHash: plan.hash });
  }

  let wroteAny = false;
  let lastOperation: string | null = null;
  for (let index = prefix; index < plan.steps.length; index += 1) {
    const step = plan.steps[index]!;
    const completedIds = new Set(completed.map(item => item.id));
    const missingDependency = step.dependsOn.find(id => !completedIds.has(id));
    let before: { source: DraftRecord; platform: PlatformModel };
    try {
      before = await readPlanExecutionState(host, ontologyId);
    } catch {
      const failure = persistedPublishProgress(plan, basis, "failed", completed,
        terminalCurrentStep(step, "failed", "PLATFORM_ONTOLOGY_PUBLISH_READ_FAILED",
          "写入前回读失败，未派发该步骤。", false),
        { code: "PLATFORM_ONTOLOGY_PUBLISH_READ_FAILED", message: "写入前平台回读失败，未派发该步骤。", stepId: step.id },
        execution.platform.digest);
      await savePublishProgress(host, intentId, failure);
      throw new HttpError(409, "写入前无法核对当前平台正式定义，未派发该步骤；请刷新后重试核对", "PLATFORM_ONTOLOGY_PUBLISH_READ_FAILED");
    }
    const beforeSourceSame = before.source.source.digest === basis.sourceDigest && before.source.source.version === basis.sourceVersion;
    if (!before.platform.complete || before.platform.digest !== step.beforeDigest || !beforeSourceSame || missingDependency) {
      const reason = missingDependency ? "依赖步骤尚未完成" : "平台正式定义或工作稿已偏离该步骤基线";
      const failure = persistedPublishProgress(plan, basis, "failed", completed, null,
        { code: "PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT", message: reason + "，未派发该步骤。", stepId: step.id },
        before.platform.digest);
      await savePublishProgress(host, intentId, failure);
      const state = await planStateAfterAttempt(host, plan, basis, failure, "failure",
        before.platform.digest, before.source.source.digest, intentId);
      throw new HttpError(409, `${reason}，未派发该步骤；请重新预检，不会自动继续`,
        "PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT", { planHash: plan.hash, planState: state, stepId: step.id });
    }

    // Reconstruct from the latest trusted reads, never from a client-supplied
    // rule. Both digests include presentation and non-owned domain metadata.
    let requestBody: JsonObject | RuleSnapshot = step.body;
    if (step.kind === "append_json_rule") {
      try {
        const original = await readScopedRule(host, before.platform);
        const delta = buildPlatformOntologyDiff(before.source.model, before.platform);
        ruleGuard(plan.steps.length === 1 && step.path === "/admin/setSchema" && useRuleAppend(before.source.model, delta));
        const merged = appendRule(original, delta);
        ruleGuard(digest(original) === step.body.beforeRule && digest(merged) === step.body.afterRule);
        requestBody = merged;
      } catch {
        const message = "平台 JSONRule 已变化或无法安全合并，未执行写入，请刷新后重试。";
        await savePublishProgress(host, intentId, persistedPublishProgress(plan, basis, "failed", completed, null,
          { code: PLATFORM_ONTOLOGY_BASIS_CHANGED, message, stepId: step.id }, before.platform.digest));
        throw new HttpError(409, message, PLATFORM_ONTOLOGY_BASIS_CHANGED);
      }
    }
    const started = persistedPublishProgress(plan, basis, "running", completed, startedCurrentStep(step), null, before.platform.digest);
    if (!await savePublishProgress(host, intentId, started)) {
      throw new HttpError(409, "未能记录步骤开始状态，未派发该步骤；请刷新核对", "PLATFORM_ONTOLOGY_PUBLISH_PLAN_INCOMPLETE");
    }
    lastOperation = step.operation;
    logger.info(`platform ontology publish step dispatch ${writeLogFacts(intentId, basis, step.operation, basis.sourceVersion, before.source.source.version, before.platform.digest, before.source.source.digest, null)} plan=${plan.hash.slice(0, 12)} step=${step.id} state=started writes=1`);

    let response: Response | null = null;
    let transportFailed = false;
    try {
      response = await host.request(`${DATA_QUERY_GATEWAY}${step.path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(requestBody),
      });
    } catch {
      transportFailed = true;
    }
    const httpStatus = response?.status ?? null;
    const expectedStatus = publishedStepStatus(step);
    let receiptCheck: CreatedReceiptCheck = {
      ok: false,
      reason: transportFailed ? "transport_failed" : response ? (response.status === expectedStatus ? "body_unreadable" : "non_contract_status") : "no_response",
    };
    if (response && !transportFailed && response.status === expectedStatus) {
      const parsed = await readReceiptBody(response);
      receiptCheck = parsed.ok ? validateStepReceipt(step, parsed.value) : { ok: false, reason: parsed.reason };
    }
    const receiptOk = !transportFailed && response?.status === expectedStatus && receiptCheck.ok;

    let after: { source: DraftRecord; platform: PlatformModel } | null = null;
    try {
      after = await readPlanExecutionState(host, ontologyId);
      if (step.kind === "append_json_rule") {
        const readback = digest(await readScopedRule(host, after.platform));
        ruleGuard(readback === (after.platform.digest === step.afterDigest ? step.body.afterRule : step.body.beforeRule));
      }
    } catch {
      after = null;
    }
    const afterSourceSame = Boolean(after && after.source.source.digest === basis.sourceDigest && after.source.source.version === basis.sourceVersion);
    const platformApplied = Boolean(after && after.platform.complete && after.platform.digest === step.afterDigest);
    const baselineIntact = Boolean(after && after.platform.complete && after.platform.digest === step.beforeDigest && afterSourceSame);
    const definiteRefusal = response !== null && (DEFINITE_REFUSAL_STATUSES.has(response.status) || receiptCheck.reason === "schema_refused");
    const facts = writeLogFacts(intentId, basis, step.operation, basis.sourceVersion, after?.source.source.version ?? "",
      after?.platform.digest ?? "", after?.source.source.digest ?? "", httpStatus);
    const stepLog = `plan=${plan.hash.slice(0, 12)} step=${step.id} index=${index + 1}/${plan.steps.length}`;

    if (receiptOk && platformApplied) {
      wroteAny = true;
      completed = [...completed, {
        id: step.id, index: step.index, requestKey: step.requestKey, afterDigest: step.afterDigest, verifiedBy: "receipt",
      }];
      if (!afterSourceSame) {
        const failure = persistedPublishProgress(plan, basis, "failed", completed, null,
          { code: "PLATFORM_ONTOLOGY_PUBLISH_SOURCE_CHANGED", message: "步骤已写入，但格物工作稿在写入期间发生变化，不能继续旧计划。", stepId: step.id },
          after!.platform.digest);
        await savePublishProgress(host, intentId, failure);
        const state = await planStateAfterAttempt(host, plan, basis, failure, "failure",
          after!.platform.digest, after!.source.source.digest, intentId);
        logger.warn(`platform ontology publish step source-changed ${facts} ${stepLog} complete=${completed.length}/${plan.steps.length}`);
        throw new HttpError(409, "该步骤已回读确认写入，但工作稿在写入期间变化，旧计划不能继续；未自动重试，请刷新核对",
          "PLATFORM_ONTOLOGY_PUBLISH_SOURCE_CHANGED", { planHash: plan.hash, planState: state, stepId: step.id });
      }
      const finalStep = index === plan.steps.length - 1;
      const nextProgress = persistedPublishProgress(plan, basis, finalStep ? "completed" : "running",
        completed, null, null, after!.platform.digest);
      if (!await savePublishProgress(host, intentId, nextProgress)) {
        logger.warn(`platform ontology publish step progress-write-failed ${facts} ${stepLog} complete=${completed.length}/${plan.steps.length}`);
        throw new HttpError(502, "平台步骤已回读生效，但未能持久化完成进度；请只读核对，不要重复提交",
          PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN, { planHash: plan.hash, stepId: step.id });
      }
      execution = after!;
      logger.info(`platform ontology publish step readback ${facts} ${stepLog} attributable=true complete=${finalStep} completed=${completed.length}/${plan.steps.length}`);
      if (finalStep) {
        const state = await planStateAfterAttempt(host, plan, basis, nextProgress, "success",
          after!.platform.digest, after!.source.source.digest, intentId);
        return stagedPublishResult(basis, plan, after!.source, after!.platform, state, "executed", wroteAny,
          step.operation, `分步发布完成：对象、属性、关系共 ${plan.steps.length} 步均已由每步契约回执和同源回读核实；本次在此调用中执行了${wroteAny ? "一个或多个步骤" : "零个步骤"}，平台没有原子回滚，约束和平台版本令牌不在可核对范围。`);
      }
      continue;
    }

    const unknownMessage = platformApplied
      ? "平台已出现与步骤目标一致的正式定义，但本次请求没有可归因的契约成功回执，不能认定本次写入成功。"
      : "写入请求已结束，但平台回读尚未证明该步骤完成，可能仍在执行或延迟生效。";
    if (platformApplied) {
      const unknown = persistedPublishProgress(plan, basis, "unknown", completed,
        terminalCurrentStep(step, "unknown", PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN, unknownMessage, false),
        { code: PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN, message: unknownMessage, stepId: step.id },
        after!.platform.digest);
      await savePublishProgress(host, intentId, unknown);
      const state = await planStateAfterAttempt(host, plan, basis, unknown, "unknown",
        after!.platform.digest, after!.source.source.digest, intentId);
      logger.warn(`platform ontology publish step matched-unattributed ${facts} ${stepLog} receiptValid=${receiptOk} receiptReason=${receiptCheck.reason}`);
      throw new HttpError(502,
        "平台已出现与步骤目标一致的正式定义，但本次没有可归因的成功回执；不能认定是本次写入成功，也不会自动重试。请先只读核对平台正式本体，再决定是否继续或停止。",
        PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN,
        { matched: true, attributable: false, verificationPending: true, planHash: plan.hash, stepId: step.id, planState: state,
          httpStatus, transportFailed, receiptValid: receiptOk, receiptReason: receiptOk ? null : receiptCheck.reason });
    }

    if (definiteRefusal && baselineIntact) {
      const retryable = response!.status === 409 || response!.status === 422;
      const failureMessage = response!.status === 401 || response!.status === 403
        ? "当前用户无权写入平台正式本体；本步骤未生效，请核对权限后重新预检。"
        : "平台明确拒绝了本步骤写入，回读确认基线未变化；本步骤未生效，系统不会自动重试。";
      const failedProgress = persistedPublishProgress(plan, basis, "failed", completed,
        terminalCurrentStep(step, "failed", PLATFORM_ONTOLOGY_WRITE_REFUSED, failureMessage, retryable),
        { code: PLATFORM_ONTOLOGY_WRITE_REFUSED, message: failureMessage, stepId: step.id },
        after!.platform.digest);
      await savePublishProgress(host, intentId, failedProgress);
      const state = await planStateAfterAttempt(host, plan, basis, failedProgress, "failure",
        after!.platform.digest, after!.source.source.digest, intentId);
      logger.warn(`platform ontology publish step refused ${facts} ${stepLog} status=${response!.status} attributable=false`);
      throw new HttpError(receiptCheck.reason === "schema_refused" ? 409 : response!.status, failureMessage, PLATFORM_ONTOLOGY_WRITE_REFUSED,
        { verifiedNotApplied: true, attributable: false, httpStatus: response!.status, planHash: plan.hash, stepId: step.id, planState: state });
    }

    const unknown = persistedPublishProgress(plan, basis, "unknown", completed,
      terminalCurrentStep(step, "unknown", PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN, unknownMessage, false),
      { code: PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN, message: unknownMessage, stepId: step.id },
      after?.platform.digest ?? before.platform.digest);
    await savePublishProgress(host, intentId, unknown);
    const state = await planStateAfterAttempt(host, plan, basis, unknown, "unknown",
      after?.platform.digest ?? before.platform.digest, after?.source.source.digest ?? before.source.source.digest, intentId);
    logger.warn(`platform ontology publish step outcome-unknown ${facts} ${stepLog} transportFailed=${transportFailed} receiptValid=${receiptOk} receiptReason=${receiptCheck.reason} attributable=false`);
    throw new HttpError(502,
      "本步骤写入结果未知：请求可能已到达平台、未生效或延迟生效。系统不会自动重试，请不要重复提交。请先只读核对平台正式本体，再使用继续或停止；若当前步骤尚未被同源回读证明完成，继续会被阻止。",
      PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN,
      { matched: false, attributable: false, httpStatus, transportFailed, receiptValid: receiptOk,
        receiptReason: receiptOk ? null : receiptCheck.reason, planHash: plan.hash, stepId: step.id, planState: state });
  }

  // The loop returns on the final completed step. This is a defensive guard
  // for an unexpected empty plan; it never fabricates success.
  const state = fallbackPlanState(plan, initial, "failure", execution.platform.digest, intentId);
  throw new HttpError(409, "分步计划没有可执行步骤，未写入任何内容", "PLATFORM_ONTOLOGY_PUBLISH_PLAN_INCOMPLETE",
    { planHash: plan.hash, planState: state, operation: lastOperation });
}

export async function publishPlatformOntologyDefinition(
  host: PanelOperationHost,
  ontologyId: number,
  confirmationBasis?: unknown,
  intentId?: string,
): Promise<PlatformOntologyPublishResult> {
  const basis = parseConfirmedBasis(confirmationBasis);
  if (basis.ontologyId !== ontologyId) {
    throw new HttpError(409, "确认快照属于另一个本体，当前请求已拒绝且未写入", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  if (basis.publishPlan) {
    return publishStagedPlatformOntologyDefinition(host, ontologyId, basis, intentId);
  }
  const live = await inspectPlatformOntologyPublish(host, ontologyId, intentId);
  if (live.projectId !== basis.projectId) {
    throw new HttpError(409, "当前域项目与确认快照不一致，请重新发起确认；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  if (live.plan.kind === "blocked") throw platformOntologyPublishBlocked(live);
  if (live.plan.kind === "noop") {
    if (live.platform.complete && live.platformDigest === basis.expectedPostPlatformDigest &&
        live.draftDigest === basis.sourceDigest && live.source.version === basis.sourceVersion) {
      logger.info(`platform ontology publish matched-no-write ${writeLogFacts(intentId, basis, null, basis.sourceVersion, live.source.version, live.platformDigest, live.draftDigest, null)} attributable=false writes=0`);
      return completedResult(live, basis, null, live, false, "already_synchronized",
        { attributable: false, definitionKeys: [] });
    }
    throw new HttpError(409, "平台正式定义或工作稿已变化，确认快照不再适用，请重新核对并发起确认；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  if (!live.basis || stableJson(live.basis) !== stableJson(basis)) {
    throw new HttpError(409, "工作稿、平台正式定义、归属基线或变更集在确认后发生变化，请重新核对并发起确认；未写入任何内容", PLATFORM_ONTOLOGY_BASIS_CHANGED);
  }
  const path = live.plan.path;
  const body = live.plan.body;
  if (!path || !body) throw platformOntologyPublishBlocked(live);
  logger.info(`platform ontology publish dispatch ${writeLogFacts(intentId, basis, live.plan.operation, basis.sourceVersion, live.source.version, live.platformDigest, live.draftDigest, null)} writes=1`);
  let response: Response | null = null;
  let transportFailed = false;
  try {
    response = await host.request(`${DATA_QUERY_GATEWAY}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    transportFailed = true;
  }
  const httpStatus = response?.status ?? null;
  if (response && (response.status === 401 || response.status === 403)) {
    logger.warn(`platform ontology publish forbidden ${writeLogFacts(intentId, basis, live.plan.operation, basis.sourceVersion, live.source.version, live.platformDigest, live.draftDigest, response.status)} attributable=false`);
    throw new HttpError(response.status, "当前用户无权写入平台正式本体，未写入任何内容；请核对权限后重新发起确认。", PLATFORM_ONTOLOGY_WRITE_REFUSED);
  }
  let receiptCheck: CreatedReceiptCheck = {
    ok: false,
    reason: transportFailed ? "transport_failed" : response ? "non_contract_status" : "no_response",
  };
  if (response && response.status === 201 && !transportFailed) {
    const parsed = await readReceiptBody(response);
    receiptCheck = parsed.ok ? validateCreatedReceipt(live.plan, parsed.value) : { ok: false, reason: parsed.reason };
  }
  let after: PlatformOntologyPublishPreview | null = null;
  try {
    after = await inspectPlatformOntologyPublish(host, ontologyId, intentId);
  } catch {
    after = null;
  }
  const platformApplied = Boolean(after && after.platform.complete && after.platformDigest === basis.expectedPostPlatformDigest);
  const sourceSame = Boolean(after && after.draftDigest === basis.sourceDigest && after.source.version === basis.sourceVersion);
  const baselineIntact = Boolean(after && after.platform.complete && after.platformDigest === basis.platformDigest && sourceSame);
  const receiptOk = response?.status === 201 && !transportFailed && receiptCheck.ok;
  const definiteRefusal = response !== null && DEFINITE_REFUSAL_STATUSES.has(response.status);
  const facts = writeLogFacts(intentId, basis, live.plan.operation, basis.sourceVersion,
    after?.source.version ?? "", after?.platformDigest ?? "", after?.draftDigest ?? "", httpStatus);
  if (receiptOk && platformApplied) {
    const result = completedResult(live, basis, live.plan.operation, after, true, "executed",
      { attributable: true, definitionKeys: basis.definitionKeys });
    logger.info(`platform ontology publish readback ${facts} attributable=true complete=${result.verification.complete} receipt=valid`);
    return result;
  }
  if (platformApplied) {
    const receiptFailure = response?.status === 201 && !receiptOk;
    logger.warn(`platform ontology publish matched-unattributed ${facts} transportFailed=${transportFailed} receiptValid=${receiptOk} receiptReason=${receiptCheck.reason} attributable=false`);
    throw new HttpError(502,
      receiptFailure
        ? "平台已出现与确认目标一致的正式定义，但本次创建回执为空、包装错误、缺项或与请求不一致，不能认定是本次写入成功，也不会据此建立归属。请只读核对平台正式本体，不要重复提交，系统不会自动重试。"
        : "平台已出现与确认目标一致的正式定义，但本次请求没有可归因的成功回执（非契约成功状态、超时、传输失败、服务端错误或显式拒绝），不能认定是本次写入成功，也不会据此建立归属。请只读核对平台正式本体，不要重复提交，系统不会自动重试。",
      PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN,
      { matched: true, attributable: false, verificationPending: true, httpStatus, transportFailed,
        receiptValid: receiptOk, receiptReason: receiptOk ? null : receiptCheck.reason });
  }
  if (definiteRefusal && baselineIntact) {
    logger.warn(`platform ontology publish refused ${facts} attributable=false`);
    throw new HttpError(response!.status,
      "平台明确拒绝了本次本体写入（权限、并发冲突或字段校验未通过），回读确认基线未变化；系统不会自动重试。",
      PLATFORM_ONTOLOGY_WRITE_REFUSED, { verifiedNotApplied: true, attributable: false, httpStatus });
  }
  logger.warn(`platform ontology publish outcome unknown ${facts} readback=${after ? "not-matched" : "unavailable"} transportFailed=${transportFailed} receiptValid=${receiptOk} receiptReason=${receiptCheck.reason} attributable=false`);
  throw new HttpError(502,
    "写入请求已结束，但平台回读仍是旧值、与确认快照不一致或暂不可读，可能延迟生效；不能据此认定未写入。请先只读核对平台正式本体，不要重复提交，系统不会自动重试。",
    PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN,
    { matched: false, attributable: false, verificationPending: true, httpStatus, transportFailed,
      receiptValid: receiptOk, receiptReason: receiptOk ? null : receiptCheck.reason });
}

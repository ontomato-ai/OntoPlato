import { z } from "zod";
import { runtimeIdSchema, runtimeTimestampSchema } from "./agent-runtime-values";

export const EGRESS_HTTP_METHODS = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"] as const;
export type EgressHttpMethod = typeof EGRESS_HTTP_METHODS[number];
export const egressHttpMethodSchema = z.enum(EGRESS_HTTP_METHODS);

export const EGRESS_ACTIONS = ["allow", "ask", "deny"] as const;
export type EgressAction = typeof EGRESS_ACTIONS[number];
export const egressActionSchema = z.enum(EGRESS_ACTIONS);

export const EGRESS_DEFAULT_ACTIONS = ["ask", "deny"] as const;
export type EgressDefaultAction = typeof EGRESS_DEFAULT_ACTIONS[number];
export const egressDefaultActionSchema = z.enum(EGRESS_DEFAULT_ACTIONS);

export const EGRESS_SOURCE_KINDS = ["agent_session", "code_execution"] as const;
export type EgressSourceKind = typeof EGRESS_SOURCE_KINDS[number];
export const egressSourceKindSchema = z.enum(EGRESS_SOURCE_KINDS);

export const EGRESS_DECISIONS = ["allow", "deny"] as const;
export type EgressDecision = typeof EGRESS_DECISIONS[number];
export const egressDecisionSchema = z.enum(EGRESS_DECISIONS);

export const EGRESS_DECISION_SOURCES = [
  "deployment_disabled",
  "deployment_rule",
  "deployment_locked_default",
  "domain_rule",
  "default_policy",
  "user_approved_once",
  "user_approved_session",
  "user_denied",
  "approval_unavailable",
  "approval_timeout",
  "approval_cancelled",
  "private_network_blocked",
  "invalid_target",
] as const;
export type EgressDecisionSource = typeof EGRESS_DECISION_SOURCES[number];
export const egressDecisionSourceSchema = z.enum(EGRESS_DECISION_SOURCES);

export const DEFAULT_EGRESS_RETENTION_DAYS = 30;
export const DEFAULT_EGRESS_APPROVAL_TIMEOUT_SECONDS = 180;

const DNS_LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const IPV4_LITERAL = /^\d{1,3}(?:\.\d{1,3}){3}$/;

/**
 * Normalize and strictly validate an egress rule domain.
 * One rule domain (e.g. `example.com`) covers both the domain itself and all its subdomains
 * (`api.example.com`, `a.b.example.com`). Wildcard syntax (`*.`), single-label internal hostnames,
 * schemes, ports, paths, and IP literals are rejected.
 */
export function normalizeEgressDomainPattern(raw: string): string {
  const trimmed = raw.trim().toLowerCase();
  if (!trimmed || trimmed.length > 253) {
    throw new Error("Domain must be a non-empty hostname (max 253 chars)");
  }
  if (/[\s/:@#?[\]*]/.test(trimmed) || trimmed.startsWith(".") || trimmed.endsWith(".") || trimmed.includes("..")) {
    throw new Error(`Invalid domain '${raw}': specify only a domain name such as 'example.com' (covers its subdomains)`);
  }
  if (IPV4_LITERAL.test(trimmed)) {
    throw new Error(`Invalid domain '${raw}': IP literals are not allowed in egress rules`);
  }
  const labels = trimmed.split(".");
  if (labels.length < 2) {
    throw new Error(`Invalid domain '${raw}': domain must contain at least two labels (e.g. 'example.com')`);
  }
  for (const label of labels) {
    if (!DNS_LABEL.test(label)) {
      throw new Error(`Invalid domain '${raw}': invalid DNS label '${label}'`);
    }
  }
  return trimmed;
}

export function normalizeEgressHost(raw: string): string | null {
  const trimmed = raw.trim().toLowerCase().replace(/\.$/, "");
  if (!trimmed || trimmed.length > 253 || /[\s/:@#?[\]]/.test(trimmed) || trimmed.startsWith(".") || trimmed.includes("..")) {
    return null;
  }
  return trimmed;
}

const egressDomainPatternSchema = z.string().min(1).max(253).transform((value, ctx) => {
  try {
    return normalizeEgressDomainPattern(value);
  } catch (error) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: error instanceof Error ? error.message : "Invalid domain pattern",
    });
    return z.NEVER;
  }
});

const egressMethodsListSchema = z.array(egressHttpMethodSchema).transform((methods) => {
  const unique = Array.from(new Set(methods));
  return unique.sort((a, b) => EGRESS_HTTP_METHODS.indexOf(a) - EGRESS_HTTP_METHODS.indexOf(b));
});

export const egressRuleSchema = z.object({
  domain: egressDomainPatternSchema,
  methods: egressMethodsListSchema.optional(),
  action: egressActionSchema,
  note: z.string().trim().max(200).optional(),
}).strict().transform((rule) => ({
  domain: rule.domain,
  ...(rule.methods && rule.methods.length > 0 ? { methods: rule.methods } : {}),
  action: rule.action,
  ...(rule.note ? { note: rule.note } : {}),
}));
export type EgressRule = z.infer<typeof egressRuleSchema>;
export type EgressRuleInput = z.input<typeof egressRuleSchema>;

export const deploymentEgressPolicySchema = z.object({
  version: z.literal(1).default(1),
  enabled: z.boolean().default(true),
  locked: z.boolean().default(false),
  defaultAction: egressDefaultActionSchema.default("ask"),
  allowPrivateNetworks: z.boolean().default(false),
  retentionDays: z.number().int().min(1).max(3650).default(DEFAULT_EGRESS_RETENTION_DAYS),
  approvalTimeoutSeconds: z.number().int().min(10).max(600).default(DEFAULT_EGRESS_APPROVAL_TIMEOUT_SECONDS),
  rules: z.array(egressRuleSchema).max(500).default([]),
}).strict();
export type DeploymentEgressPolicy = z.infer<typeof deploymentEgressPolicySchema>;

export const DEFAULT_DEPLOYMENT_EGRESS_POLICY: DeploymentEgressPolicy = deploymentEgressPolicySchema.parse({});

export const domainEgressPolicySchema = z.object({
  version: z.literal(1).default(1),
  defaultAction: egressDefaultActionSchema.nullable().default(null),
  rules: z.array(egressRuleSchema).max(500).default([]),
}).strict();
export type DomainEgressPolicy = z.infer<typeof domainEgressPolicySchema>;
export type DomainEgressPolicyInput = z.input<typeof domainEgressPolicySchema>;

export const DEFAULT_DOMAIN_EGRESS_POLICY: DomainEgressPolicy = domainEgressPolicySchema.parse({});

export const egressPolicySnapshotSchema = z.object({
  deployment: deploymentEgressPolicySchema,
  domain: domainEgressPolicySchema,
}).strict();
export type EgressPolicySnapshot = z.infer<typeof egressPolicySnapshotSchema>;

export const egressRecordSchema = z.object({
  id: runtimeIdSchema,
  domainId: z.string().min(1),
  createdAt: runtimeTimestampSchema,
  sourceKind: egressSourceKindSchema,
  hostId: z.string().min(1),
  sessionId: runtimeIdSchema.nullable(),
  runId: runtimeIdSchema.nullable(),
  actorUserId: z.string().min(1).nullable(),
  callerKind: z.string().min(1).nullable(),
  callerId: z.string().min(1).nullable(),
  callerName: z.string().min(1).nullable(),
  method: z.string().min(1),
  scheme: z.enum(["http", "https"]),
  host: z.string().min(1),
  port: z.number().int().positive(),
  path: z.string(),
  decision: egressDecisionSchema,
  decisionSource: egressDecisionSourceSchema,
  matchedRule: z.string().nullable(),
  approverUserId: z.string().min(1).nullable(),
  statusCode: z.number().int().nullable(),
  durationMs: z.number().int().nonnegative(),
  errorCode: z.string().nullable(),
}).strict();
export type EgressRecord = z.infer<typeof egressRecordSchema>;

export const egressRecordQuerySchema = z.object({
  decision: egressDecisionSchema.optional(),
  sourceKind: egressSourceKindSchema.optional(),
  host: z.string().trim().min(1).max(253).optional(),
  method: egressHttpMethodSchema.optional(),
  page: z.coerce.number().int().min(1).default(1),
  pageSize: z.coerce.number().int().min(1).max(100).default(20),
}).strict();
export type EgressRecordQuery = z.input<typeof egressRecordQuerySchema>;

export const egressRecordPageSchema = z.object({
  items: z.array(egressRecordSchema),
  total: z.number().int().nonnegative(),
  page: z.number().int().min(1),
  pageSize: z.number().int().min(1),
  retentionDays: z.number().int().min(1),
}).strict();
export type EgressRecordPage = z.infer<typeof egressRecordPageSchema>;

export function parseDeploymentEgressPolicy(raw: string | undefined): DeploymentEgressPolicy {
  if (raw === undefined || raw.trim() === "") {
    return DEFAULT_DEPLOYMENT_EGRESS_POLICY;
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    throw new Error(
      `Invalid SANDBOX_EGRESS_POLICY JSON: ${error instanceof Error ? error.message : String(error)}`,
      { cause: error },
    );
  }
  const result = deploymentEgressPolicySchema.safeParse(parsed);
  if (!result.success) {
    const details = result.error.issues
      .map((issue) => `${issue.path.join(".") || "root"}: ${issue.message}`)
      .join("; ");
    throw new Error(`Invalid SANDBOX_EGRESS_POLICY configuration: ${details}`);
  }
  return result.data;
}

const ACTION_STRICTNESS: Record<EgressAction, number> = {
  deny: 0,
  ask: 1,
  allow: 2,
};

export function stricterEgressAction(left: EgressAction, right: EgressAction): EgressAction {
  return ACTION_STRICTNESS[left] <= ACTION_STRICTNESS[right] ? left : right;
}

export function formatEgressRuleSummary(layer: "deployment" | "domain", rule: EgressRule): string {
  const methods = rule.methods && rule.methods.length > 0 ? ` [${rule.methods.join(",")}]` : "";
  return `${layer}: ${rule.domain}${methods} -> ${rule.action}`;
}

interface MatchedRule {
  rule: EgressRule;
  domainSpecificity: number;
  methodSpecificity: number;
}

/**
 * Match a host against a rule domain: `example.com` matches both `example.com` and any
 * subdomain (`api.example.com`, `a.b.example.com`), returning specificity (domain length) or -1.
 */
export function matchesEgressDomainPattern(pattern: string, host: string): number {
  if (host === pattern || host.endsWith("." + pattern)) {
    return pattern.length;
  }
  return -1;
}

function matchLayerRules(rules: readonly EgressRule[], host: string, method: string): EgressRule | null {
  let best: MatchedRule | null = null;
  for (const rule of rules) {
    const domainSpecificity = matchesEgressDomainPattern(rule.domain, host);
    if (domainSpecificity < 0) continue;
    if (rule.methods && rule.methods.length > 0 && !rule.methods.includes(method as EgressHttpMethod)) {
      continue;
    }
    const methodSpecificity = rule.methods && rule.methods.length > 0 ? 1 : 0;
    if (
      !best
      || domainSpecificity > best.domainSpecificity
      || (domainSpecificity === best.domainSpecificity && methodSpecificity > best.methodSpecificity)
      || (
        domainSpecificity === best.domainSpecificity
        && methodSpecificity === best.methodSpecificity
        && ACTION_STRICTNESS[rule.action] < ACTION_STRICTNESS[best.rule.action]
      )
    ) {
      best = { rule, domainSpecificity, methodSpecificity };
    }
  }
  return best?.rule ?? null;
}

export interface EgressEvaluationResult {
  action: EgressAction;
  source: "deployment_disabled" | "deployment_rule" | "deployment_locked_default" | "domain_rule" | "default_policy";
  matchedRule: string | null;
}

/**
 * Single authoritative three-layer policy evaluator shared by runtime enforcement and UI preview.
 *
 * Merge rule: compute the deployment conclusion and the domain conclusion independently, then take
 * the stricter of the two (`deny > ask > allow`).
 * - Deployment conclusion: matched deployment rule if any; else `deployment.defaultAction` when
 *   `locked: true`; else `null` (delegated to the domain when `locked: false`).
 * - Domain conclusion: matched domain rule if any; else `domain.defaultAction` when explicitly set;
 *   else `null` (follows deployment).
 * - If both layers delegate/follow, fall back to `deployment.defaultAction`.
 * Domains can always tighten further (via explicit rules or domain defaultAction), never relax
 * deployment rules or locked deployment boundaries.
 */
export function evaluateEgressPolicy(
  deployment: DeploymentEgressPolicy,
  domain: DomainEgressPolicy,
  request: { host: string; method: string },
): EgressEvaluationResult {
  if (!deployment.enabled) {
    return { action: "deny", source: "deployment_disabled", matchedRule: null };
  }
  const host = normalizeEgressHost(request.host);
  if (!host) {
    return { action: "deny", source: "default_policy", matchedRule: null };
  }
  const method = request.method.trim().toUpperCase();
  const depRule = matchLayerRules(deployment.rules, host, method);
  const domRule = matchLayerRules(domain.rules, host, method);

  const depConclusion: EgressEvaluationResult | null = depRule
    ? {
        action: depRule.action,
        source: "deployment_rule",
        matchedRule: formatEgressRuleSummary("deployment", depRule),
      }
    : deployment.locked
      ? {
          action: deployment.defaultAction,
          source: "deployment_locked_default",
          matchedRule: null,
        }
      : null;

  const domConclusion: EgressEvaluationResult | null = domRule
    ? {
        action: domRule.action,
        source: "domain_rule",
        matchedRule: formatEgressRuleSummary("domain", domRule),
      }
    : domain.defaultAction !== null
      ? {
          action: domain.defaultAction,
          source: "default_policy",
          matchedRule: null,
        }
      : null;

  if (depConclusion && domConclusion) {
    return ACTION_STRICTNESS[domConclusion.action] < ACTION_STRICTNESS[depConclusion.action]
      ? domConclusion
      : depConclusion;
  }
  if (depConclusion) return depConclusion;
  if (domConclusion) return domConclusion;
  return {
    action: deployment.defaultAction,
    source: "default_policy",
    matchedRule: null,
  };
}

import { z } from "zod";
import { runtimeIdSchema, runtimeTimestampSchema } from "./agent-runtime-values";

export const EGRESS_HTTP_METHODS = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"] as const;
export type EgressHttpMethod = typeof EGRESS_HTTP_METHODS[number];
export const egressHttpMethodSchema = z.enum(EGRESS_HTTP_METHODS);

export const EGRESS_RECORD_METHODS = [...EGRESS_HTTP_METHODS, "CONNECT"] as const;
export type EgressRecordMethod = typeof EGRESS_RECORD_METHODS[number];
export const egressRecordMethodSchema = z.enum(EGRESS_RECORD_METHODS);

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
const STRICT_IPV4_RE = /^(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}$/;
const STRICT_PREFIX_RE = /^(?:0|[1-9]\d{0,2})$/;
const ALL_DIGITS_RE = /^\d+$/;
const NUMERIC_OR_HEX_LABEL_RE = /^(?:\d+|0x[0-9a-f]+)$/;

/**
 * Returns true if a non-IP hostname uses alternate numeric/hex/octal IPv4 spellings
 * (such as `0xc0.0x00.0x02.0x01`, `010.0.0.1`, `10.1`, or an all-decimal final label)
 * that OS resolvers like `getaddrinfo` may interpret numerically as an IPv4 address.
 */
export function isNonCanonicalNumericHost(host: string): boolean {
  const labels = host.split(".");
  if (labels.length === 0) return true;
  if (labels.every((label) => NUMERIC_OR_HEX_LABEL_RE.test(label))) return true;
  return ALL_DIGITS_RE.test(labels[labels.length - 1]!);
}

export type IpClassification = "public" | "private" | "always_blocked";

export type ParsedIpLiteral =
  | {
      readonly family: 4;
      readonly canonical: string;
      readonly octets: readonly [number, number, number, number];
      readonly value: number;
    }
  | {
      readonly family: 6;
      readonly canonical: string;
      readonly groups: readonly [number, number, number, number, number, number, number, number];
      readonly value: bigint;
      readonly ipv4Mapped: string | null;
    };

type ParsedIpCidr =
  | { readonly family: 4; readonly network: number; readonly prefix: number; readonly canonical: string }
  | { readonly family: 6; readonly network: bigint; readonly prefix: number; readonly canonical: string };

function parseIpv4Strict(raw: string): Extract<ParsedIpLiteral, { family: 4 }> | null {
  if (!STRICT_IPV4_RE.test(raw)) return null;
  const parts = raw.split(".");
  const nums = parts.map(Number);
  if (nums.some((n) => n < 0 || n > 255)) return null;
  const [a, b, c, d] = nums as [number, number, number, number];
  const value = ((a << 24) | (b << 16) | (c << 8) | d) >>> 0;
  return {
    family: 4,
    canonical: `${a}.${b}.${c}.${d}`,
    octets: [a, b, c, d],
    value,
  };
}

function formatIpv4Int(value: number): string {
  return `${(value >>> 24) & 0xff}.${(value >>> 16) & 0xff}.${(value >>> 8) & 0xff}.${value & 0xff}`;
}

function formatIpv6Groups(groups: readonly number[]): string {
  let bestStart = -1;
  let bestLen = 0;
  let curStart = -1;
  let curLen = 0;
  for (let i = 0; i < 8; i++) {
    if (groups[i] === 0) {
      if (curStart === -1) curStart = i;
      curLen++;
      if (curLen > bestLen) {
        bestStart = curStart;
        bestLen = curLen;
      }
    } else {
      curStart = -1;
      curLen = 0;
    }
  }
  if (bestLen < 2) {
    return groups.map((g) => g.toString(16)).join(":");
  }
  const head = groups.slice(0, bestStart).map((g) => g.toString(16)).join(":");
  const tail = groups.slice(bestStart + bestLen).map((g) => g.toString(16)).join(":");
  return `${head}::${tail}`;
}

function extractIpv4Mapped(groups: readonly number[]): string | null {
  if (
    groups[0] === 0 &&
    groups[1] === 0 &&
    groups[2] === 0 &&
    groups[3] === 0 &&
    groups[4] === 0 &&
    groups[5] === 0xffff
  ) {
    const hi = groups[6]!;
    const lo = groups[7]!;
    return `${(hi >> 8) & 0xff}.${hi & 0xff}.${(lo >> 8) & 0xff}.${lo & 0xff}`;
  }
  return null;
}

function parseIpv6Strict(raw: string): Extract<ParsedIpLiteral, { family: 6 }> | null {
  if (!raw.includes(":") || /[\s/[\]%@#?*]/.test(raw)) return null;
  const lower = raw.toLowerCase();
  const doubleColonParts = lower.split("::");
  if (doubleColonParts.length > 2) return null;

  const expandHalf = (half: string): number[] | null => {
    if (!half) return [];
    const tokens = half.split(":");
    const groups: number[] = [];
    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i]!;
      if (token.includes(".")) {
        if (i !== tokens.length - 1) return null;
        const ipv4 = parseIpv4Strict(token);
        if (!ipv4) return null;
        const [a, b, c, d] = ipv4.octets;
        groups.push((a << 8) | b, (c << 8) | d);
      } else {
        if (!/^[0-9a-f]{1,4}$/.test(token)) return null;
        groups.push(parseInt(token, 16));
      }
    }
    return groups;
  };

  let groups: number[] | null;
  if (doubleColonParts.length === 1) {
    const expanded = expandHalf(doubleColonParts[0]!);
    groups = expanded && expanded.length === 8 ? expanded : null;
  } else {
    const head = expandHalf(doubleColonParts[0]!);
    const tail = expandHalf(doubleColonParts[1]!);
    if (!head || !tail) return null;
    const missing = 8 - head.length - tail.length;
    if (missing < 1) return null;
    groups = [...head, ...Array<number>(missing).fill(0), ...tail];
  }
  if (!groups || groups.length !== 8) return null;

  const tuple = groups as [number, number, number, number, number, number, number, number];
  let value = 0n;
  for (const g of tuple) {
    value = (value << 16n) | BigInt(g);
  }
  return {
    family: 6,
    canonical: formatIpv6Groups(tuple),
    groups: tuple,
    value,
    ipv4Mapped: extractIpv4Mapped(tuple),
  };
}

/**
 * Parse a strict IPv4 or IPv6 literal (without brackets or zone IDs).
 * Rejects octal/short-form IPv4, IPv4-mapped IPv6 literals, and non-IP strings.
 */
export function parseIpLiteral(raw: string): ParsedIpLiteral | null {
  const ipv4 = parseIpv4Strict(raw);
  if (ipv4) return ipv4;
  const ipv6 = parseIpv6Strict(raw);
  if (ipv6 && !ipv6.ipv4Mapped) return ipv6;
  return null;
}

/**
 * Classify an IPv4 or IPv6 address for SSRF enforcement:
 * - `always_blocked`: loopback, link-local, cloud metadata endpoints (IPv4 169.254.0.0/16,
 *   Alibaba Cloud 100.100.100.200, AWS EC2 IPv6 IMDS fd00:ec2::254), unspecified, multicast, reserved.
 * - `private`: RFC1918, CGNAT 100.64/10, IPv6 ULA fc00::/7 (requires deployment `allowPrivateNetworks: true`).
 * - `public`: globally routable address.
 */
export function classifyIpAddress(ip: string): IpClassification {
  const stripped = ip.trim().toLowerCase().split("%")[0] ?? "";
  const ipv4 = parseIpv4Strict(stripped);
  if (ipv4) {
    const [a, b, c, d] = ipv4.octets;
    if (a === 0 || a === 127) return "always_blocked";
    if (a === 169 && b === 254) return "always_blocked";
    if (a === 100 && b === 100 && c === 100 && d === 200) return "always_blocked";
    if (a >= 224) return "always_blocked";
    if (a === 10) return "private";
    if (a === 172 && b >= 16 && b <= 31) return "private";
    if (a === 192 && b === 168) return "private";
    if (a === 100 && b >= 64 && b <= 127) return "private";
    return "public";
  }
  const ipv6 = parseIpv6Strict(stripped);
  if (ipv6) {
    if (ipv6.ipv4Mapped) return classifyIpAddress(ipv6.ipv4Mapped);
    const { groups } = ipv6;
    const allZero = groups.every((g) => g === 0);
    const isLoopback = groups.slice(0, 7).every((g) => g === 0) && groups[7] === 1;
    if (allZero || isLoopback) return "always_blocked";
    // AWS EC2 IPv6 IMDS (fd00:ec2::254) is always blocked even when allowPrivateNetworks is true.
    if (
      groups[0] === 0xfd00 &&
      groups[1] === 0x0ec2 &&
      groups[2] === 0 &&
      groups[3] === 0 &&
      groups[4] === 0 &&
      groups[5] === 0 &&
      groups[6] === 0 &&
      groups[7] === 0x0254
    ) {
      return "always_blocked";
    }
    const first = groups[0];
    // fe80::/10 link-local, ff00::/8 multicast
    if ((first & 0xffc0) === 0xfe80 || (first & 0xff00) === 0xff00) return "always_blocked";
    // fc00::/7 ULA private
    if ((first & 0xfe00) === 0xfc00) return "private";
    return "public";
  }
  return "always_blocked";
}

function ipv4SubnetMask(prefix: number): number {
  return prefix === 32 ? 0xffffffff : ((0xffffffff << (32 - prefix)) >>> 0);
}

function parseIpCidrParts(raw: string): ParsedIpCidr | null {
  const trimmed = raw.trim().toLowerCase();
  if (!trimmed) return null;
  if (trimmed.includes("/")) {
    const parts = trimmed.split("/");
    if (parts.length !== 2) return null;
    const [addrPart, prefixPart] = parts as [string, string];
    if (!STRICT_PREFIX_RE.test(prefixPart)) return null;
    const prefix = Number(prefixPart);
    const ipv4 = parseIpv4Strict(addrPart);
    if (ipv4 && prefix >= 1 && prefix <= 32) {
      const mask = ipv4SubnetMask(prefix);
      const network = (ipv4.value & mask) >>> 0;
      return { family: 4, network, prefix, canonical: `${formatIpv4Int(network)}/${prefix}` };
    }
    const ipv6 = parseIpv6Strict(addrPart);
    if (ipv6 && !ipv6.ipv4Mapped && prefix >= 1 && prefix <= 128) {
      const shift = BigInt(128 - prefix);
      const network = (ipv6.value >> shift) << shift;
      const groups: number[] = [];
      for (let i = 7; i >= 0; i--) {
        groups.push(Number((network >> BigInt(i * 16)) & 0xffffn));
      }
      return { family: 6, network, prefix, canonical: `${formatIpv6Groups(groups)}/${prefix}` };
    }
    return null;
  }
  const ipv4 = parseIpv4Strict(trimmed);
  if (ipv4) return { family: 4, network: ipv4.value, prefix: 32, canonical: `${ipv4.canonical}/32` };
  const ipv6 = parseIpv6Strict(trimmed);
  if (ipv6 && !ipv6.ipv4Mapped) {
    return { family: 6, network: ipv6.value, prefix: 128, canonical: `${ipv6.canonical}/128` };
  }
  return null;
}

/**
 * Normalize an IPv4/IPv6 address or CIDR range by zeroing host bits (for example,
 * `172.18.0.4/16` -> `172.18.0.0/16`, `fd00:1::4/64` -> `fd00:1::/64`).
 * Rejects `/0` prefixes, IPv4-mapped IPv6 literals, and malformed inputs.
 */
export function normalizeIpCidr(raw: string): string | null {
  return parseIpCidrParts(raw)?.canonical ?? null;
}

/**
 * Returns true if `ip` (including zone-suffixed IPv6 or IPv4-mapped IPv6 addresses)
 * falls inside the given IPv4/IPv6 CIDR range.
 */
export function isIpInCidr(ip: string, cidr: string): boolean {
  const parsedCidr = parseIpCidrParts(cidr);
  if (!parsedCidr) return false;
  const stripped = ip.trim().toLowerCase().split("%")[0] ?? "";
  const ipv4 = parseIpv4Strict(stripped);
  if (ipv4) {
    if (parsedCidr.family !== 4) return false;
    return ((ipv4.value & ipv4SubnetMask(parsedCidr.prefix)) >>> 0) === parsedCidr.network;
  }
  const ipv6 = parseIpv6Strict(stripped);
  if (!ipv6) return false;
  if (ipv6.ipv4Mapped) {
    return isIpInCidr(ipv6.ipv4Mapped, cidr);
  }
  if (parsedCidr.family !== 6) return false;
  const shift = BigInt(128 - parsedCidr.prefix);
  return (ipv6.value >> shift) === (parsedCidr.network >> shift);
}

function parseRuleIpOrCidr(trimmed: string): ParsedIpCidr | null {
  if (trimmed.includes("/")) {
    const parts = trimmed.split("/");
    if (parts.length !== 2) return null;
    const [addrPart, prefixPart] = parts as [string, string];
    if (!STRICT_PREFIX_RE.test(prefixPart)) return null;
    const prefix = Number(prefixPart);
    const ipv4 = parseIpv4Strict(addrPart);
    if (ipv4) {
      if (prefix < 1 || prefix > 32) {
        throw new Error(`Invalid CIDR '${trimmed}': IPv4 prefix length must be between 1 and 32`);
      }
      const mask = ipv4SubnetMask(prefix);
      const network = (ipv4.value & mask) >>> 0;
      if (network !== ipv4.value) {
        throw new Error(
          `Invalid CIDR '${trimmed}': host bits must be zero (use '${formatIpv4Int(network)}/${prefix}')`,
        );
      }
      if (classifyIpAddress(ipv4.canonical) === "always_blocked") {
        throw new Error(
          `Invalid target '${trimmed}': loopback, link-local, metadata, and reserved ranges are permanently blocked`,
        );
      }
      return {
        family: 4,
        network,
        prefix,
        canonical: prefix === 32 ? ipv4.canonical : `${ipv4.canonical}/${prefix}`,
      };
    }
    const ipv6 = parseIpv6Strict(addrPart);
    if (ipv6 && !ipv6.ipv4Mapped) {
      if (prefix < 1 || prefix > 128) {
        throw new Error(`Invalid CIDR '${trimmed}': IPv6 prefix length must be between 1 and 128`);
      }
      const hostMask = (1n << BigInt(128 - prefix)) - 1n;
      if ((ipv6.value & hostMask) !== 0n) {
        throw new Error(`Invalid CIDR '${trimmed}': host bits must be zero`);
      }
      if (classifyIpAddress(ipv6.canonical) === "always_blocked") {
        throw new Error(
          `Invalid target '${trimmed}': loopback, link-local, metadata, and reserved ranges are permanently blocked`,
        );
      }
      return {
        family: 6,
        network: ipv6.value,
        prefix,
        canonical: prefix === 128 ? ipv6.canonical : `${ipv6.canonical}/${prefix}`,
      };
    }
    return null;
  }

  const ipv4 = parseIpv4Strict(trimmed);
  if (ipv4) {
    if (classifyIpAddress(ipv4.canonical) === "always_blocked") {
      throw new Error(
        `Invalid target '${trimmed}': loopback, link-local, metadata, and reserved IP addresses are permanently blocked`,
      );
    }
    return { family: 4, network: ipv4.value, prefix: 32, canonical: ipv4.canonical };
  }
  const ipv6 = parseIpv6Strict(trimmed);
  if (ipv6) {
    if (ipv6.ipv4Mapped) {
      throw new Error(`Invalid target '${trimmed}': use the IPv4 address directly instead of IPv4-mapped IPv6`);
    }
    if (classifyIpAddress(ipv6.canonical) === "always_blocked") {
      throw new Error(
        `Invalid target '${trimmed}': loopback, link-local, metadata, and reserved IP addresses are permanently blocked`,
      );
    }
    return { family: 6, network: ipv6.value, prefix: 128, canonical: ipv6.canonical };
  }
  return null;
}

/**
 * Normalize and strictly validate an egress rule target (`domain` field).
 * Accepts:
 * - Domain names (e.g. `example.com`), covering both the domain itself and all subdomains.
 * - IPv4 / IPv6 addresses (e.g. `10.20.30.40`, `fd00:1::10`).
 * - IPv4 / IPv6 CIDR ranges (e.g. `10.20.30.0/24`, `fd00:1::/64`) with zero host bits.
 *
 * Rejects wildcard syntax (`*.`), single-label internal hostnames, `localhost`, schemes, ports,
 * URL paths, and permanently blocked ranges (loopback, link-local, cloud metadata, multicast).
 */
export function normalizeEgressDomainPattern(raw: string): string {
  const trimmed = raw.trim().toLowerCase();
  if (!trimmed || trimmed.length > 253) {
    throw new Error("Target must be a non-empty domain, IP address, or CIDR range (max 253 chars)");
  }

  const ipOrCidr = parseRuleIpOrCidr(trimmed);
  if (ipOrCidr) {
    return ipOrCidr.canonical;
  }

  if (/[\s/:@#?[\]*]/.test(trimmed) || trimmed.startsWith(".") || trimmed.endsWith(".") || trimmed.includes("..")) {
    throw new Error(
      `Invalid target '${raw}': specify a domain (e.g. 'example.com'), IP (e.g. '10.20.30.40'), or CIDR (e.g. '10.20.30.0/24')`,
    );
  }
  const labels = trimmed.split(".");
  if (labels.length < 2) {
    throw new Error(`Invalid target '${raw}': domain must contain at least two labels (e.g. 'example.com')`);
  }
  if (trimmed === "localhost" || trimmed.endsWith(".localhost")) {
    throw new Error(`Invalid target '${raw}': localhost is permanently blocked`);
  }
  for (const label of labels) {
    if (!DNS_LABEL.test(label)) {
      throw new Error(`Invalid target '${raw}': invalid DNS label '${label}'`);
    }
  }
  if (isNonCanonicalNumericHost(trimmed)) {
    throw new Error(`Invalid target '${raw}': malformed or non-canonical numeric IP address`);
  }
  return trimmed;
}

/**
 * Normalize an incoming request host (domain, IPv4 literal, or optional-bracketed IPv6 literal).
 */
export function normalizeEgressHost(raw: string): string | null {
  const trimmed = raw.trim().toLowerCase();
  if (!trimmed || trimmed.length > 253) return null;

  if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
    const inner = trimmed.slice(1, -1);
    const ipv6 = parseIpv6Strict(inner);
    return ipv6 && !ipv6.ipv4Mapped ? ipv6.canonical : null;
  }
  if (trimmed.includes(":")) {
    const ipv6 = parseIpv6Strict(trimmed);
    return ipv6 && !ipv6.ipv4Mapped ? ipv6.canonical : null;
  }

  const ipv4 = parseIpv4Strict(trimmed);
  if (ipv4) return ipv4.canonical;

  const stripped = trimmed.replace(/\.$/, "");
  if (!stripped || /[\s/:@#?[\]*]/.test(stripped) || stripped.startsWith(".") || stripped.includes("..")) {
    return null;
  }
  return stripped;
}

const egressDomainPatternSchema = z.string().min(1).max(253).transform((value, ctx) => {
  try {
    return normalizeEgressDomainPattern(value);
  } catch (error) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: error instanceof Error ? error.message : "Invalid egress target",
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
  method: egressRecordMethodSchema.optional(),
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
 * Match a normalized request host against a normalized rule target:
 * - Domain pattern (`example.com`) matches `example.com` and any subdomain (`api.example.com`),
 *   returning pattern length as specificity.
 * - IP / CIDR pattern (`10.20.30.40`, `10.20.30.0/24`, `fd00:1::/64`) matches IP literals of
 *   the same family within the range, returning prefix length (`32`/`128` for exact IP) as specificity.
 */
export function matchesEgressDomainPattern(pattern: string, host: string): number {
  const hostIp = parseIpLiteral(host);
  if (hostIp) {
    const ruleCidr = parseIpCidrParts(pattern);
    if (!ruleCidr || ruleCidr.family !== hostIp.family) return -1;
    if (hostIp.family === 4 && ruleCidr.family === 4) {
      return ((hostIp.value & ipv4SubnetMask(ruleCidr.prefix)) >>> 0) === ruleCidr.network ? ruleCidr.prefix : -1;
    }
    if (hostIp.family === 6 && ruleCidr.family === 6) {
      const shift = BigInt(128 - ruleCidr.prefix);
      return (hostIp.value >> shift) === (ruleCidr.network >> shift) ? ruleCidr.prefix : -1;
    }
    return -1;
  }
  if (pattern.includes("/") || pattern.includes(":") || parseIpv4Strict(pattern) !== null) {
    return -1;
  }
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

const METHOD_INSPECTION_PROBES: readonly string[] = [...EGRESS_HTTP_METHODS, "__OTHER__"];

/**
 * Determines whether HTTPS traffic to `rawHost` requires TLS termination to inspect HTTP methods.
 *
 * TLS is terminated ONLY when the effective policy outcome for `rawHost` depends on the HTTP
 * method (i.e. an effective matching rule restricts by HTTP method). Otherwise, HTTPS CONNECT
 * tunnels are decided at CONNECT time and forwarded verbatim so client-side certificate checks
 * (including private enterprise CAs) remain intact.
 */
export function requiresEgressHttpMethodInspection(
  deployment: DeploymentEgressPolicy,
  domain: DomainEgressPolicy,
  rawHost: string,
): boolean {
  if (!deployment.enabled) return false;
  const host = normalizeEgressHost(rawHost);
  if (!host) return false;

  const hasMethodRule = (rules: readonly EgressRule[]) =>
    rules.some(
      (rule) =>
        Boolean(rule.methods && rule.methods.length > 0) &&
        matchesEgressDomainPattern(rule.domain, host) >= 0,
    );

  if (!hasMethodRule(deployment.rules) && !hasMethodRule(domain.rules)) {
    return false;
  }

  const evaluations = METHOD_INSPECTION_PROBES.map((method) =>
    evaluateEgressPolicy(deployment, domain, { host, method }),
  );
  const firstAction = evaluations[0]!.action;
  return evaluations.some((ev) => ev.action !== firstAction);
}

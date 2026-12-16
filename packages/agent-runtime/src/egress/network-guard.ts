import { lookup as dnsLookup } from "node:dns/promises";
import { existsSync as fsExistsSync, readFileSync as fsReadFileSync } from "node:fs";
import { networkInterfaces as osNetworkInterfaces, type NetworkInterfaceInfo } from "node:os";
import {
  classifyIpAddress,
  isIpInCidr,
  isNonCanonicalNumericHost,
  normalizeEgressHost,
  normalizeIpCidr,
  parseIpLiteral,
  type IpClassification,
} from "@ontomato/contracts/sandbox-egress";

export { classifyIpAddress, type IpClassification };

export interface ResolvedAddress {
  address: string;
  family: 4 | 6;
}

export type HostResolver = (host: string) => Promise<readonly ResolvedAddress[]>;

export const defaultHostResolver: HostResolver = async (host) => {
  const results = await dnsLookup(host, { all: true, verbatim: true });
  return results.map((item) => ({
    address: item.address,
    family: item.family === 6 ? 6 : 4,
  }));
};

export const INVALID_EGRESS_HOST = "<invalid>";

export interface ContainerNetworkDetectionDeps {
  readonly platform?: NodeJS.Platform;
  readonly env?: NodeJS.ProcessEnv;
  readonly existsSync?: (path: string) => boolean;
  readonly readFileSync?: (path: string, encoding: "utf8") => string;
  readonly networkInterfaces?: () => NodeJS.Dict<NetworkInterfaceInfo[]>;
}

const CONTAINER_CGROUP_RE = /\b(?:docker|containerd|kubepods|podman|libpod|crio|lxc)\b/i;

function netmaskToPrefixLength(netmask: string, family: 4 | 6): number | null {
  const parsed = parseIpLiteral(netmask.trim());
  if (!parsed || parsed.family !== family) return null;
  if (parsed.family === 4) {
    let value = parsed.value;
    let prefix = 0;
    while ((value & 0x80000000) !== 0) {
      prefix++;
      value = (value << 1) >>> 0;
    }
    return value === 0 ? prefix : null;
  }
  const highBit = 1n << 127n;
  const mask128 = (1n << 128n) - 1n;
  let value = parsed.value;
  let prefix = 0;
  while ((value & highBit) !== 0n) {
    prefix++;
    value = (value << 1n) & mask128;
  }
  return value === 0n ? prefix : null;
}

function isRunningInContainer(deps?: ContainerNetworkDetectionDeps): boolean {
  const platform = deps?.platform ?? process.platform;
  if (platform !== "linux") return false;
  const exists = deps?.existsSync ?? fsExistsSync;
  if (exists("/.dockerenv") || exists("/run/.containerenv")) return true;
  const env = deps?.env ?? process.env;
  if (env.KUBERNETES_SERVICE_HOST || env.container) return true;
  const readFile = deps?.readFileSync ?? fsReadFileSync;
  try {
    return CONTAINER_CGROUP_RE.test(readFile("/proc/1/cgroup", "utf8"));
  } catch {
    return false;
  }
}

/**
 * Extracts normalized CIDR subnets from non-internal network interfaces (excluding addresses
 * already permanently blocked such as loopback and link-local ranges).
 */
export function extractInterfaceSubnets(
  interfaces: NodeJS.Dict<NetworkInterfaceInfo[]>,
): readonly string[] {
  const subnets = new Set<string>();
  for (const entries of Object.values(interfaces)) {
    if (!entries) continue;
    for (const entry of entries) {
      if (entry.internal) continue;
      if (classifyIpAddress(entry.address) === "always_blocked") continue;

      let rawCidr: string;
      if (entry.cidr) {
        rawCidr = entry.cidr.replace(/%[^/]+/, "");
      } else {
        const strippedAddr = entry.address.trim().toLowerCase().split("%")[0] ?? "";
        const parsedAddr = parseIpLiteral(strippedAddr);
        if (!parsedAddr) continue;
        const prefix = netmaskToPrefixLength(entry.netmask, parsedAddr.family);
        if (prefix === 0) continue;
        rawCidr = `${parsedAddr.canonical}/${prefix ?? (parsedAddr.family === 4 ? 32 : 128)}`;
      }

      const normalized = normalizeIpCidr(rawCidr);
      if (normalized) subnets.add(normalized);
    }
  }
  return Array.from(subnets).sort();
}

export function normalizeProtectedSubnets(cidrs: readonly string[]): readonly string[] {
  const subnets = new Set<string>();
  for (const raw of cidrs) {
    const normalized = normalizeIpCidr(raw);
    if (!normalized) {
      throw new Error(`Invalid protected subnet CIDR '${raw}'`);
    }
    subnets.add(normalized);
  }
  return Array.from(subnets).sort();
}

/**
 * Detects the deployment's own container subnets from the runtime container's non-loopback
 * network interfaces so sandboxed code cannot reach platform services over container IPs
 * even when `allowPrivateNetworks` is enabled.
 */
export function detectDeploymentContainerSubnets(
  deps?: ContainerNetworkDetectionDeps,
): readonly string[] {
  if (!isRunningInContainer(deps)) return [];
  const interfaces = (deps?.networkInterfaces ?? osNetworkInterfaces)();
  return extractInterfaceSubnets(interfaces);
}

export type TargetValidationResult =
  | { ok: true; host: string; port: number; resolved: ResolvedAddress }
  | {
      ok: false;
      host: string;
      port: number;
      reason: "invalid_target" | "private_network_blocked" | "dns_failed";
      permanentlyBlocked?: boolean;
      detail: string;
    };

function checkIpAgainstGuard(
  ip: string,
  source: "target" | "resolved",
  allowPrivateNetworks: boolean,
  protectedSubnets: readonly string[],
  allowLoopbackForTests: boolean,
): { permanentlyBlocked: boolean; detail: string } | null {
  const cls = classifyIpAddress(ip);
  if (cls === "always_blocked") {
    if (source === "resolved" && allowLoopbackForTests && (ip === "127.0.0.1" || ip === "::1")) {
      return null;
    }
    return {
      permanentlyBlocked: true,
      detail:
        source === "target"
          ? `Target address ${ip} is permanently blocked`
          : `Resolved address ${ip} is permanently blocked`,
    };
  }
  if (protectedSubnets.some((cidr) => isIpInCidr(ip, cidr))) {
    return {
      permanentlyBlocked: true,
      detail:
        source === "target"
          ? `Target address ${ip} is in a permanently protected deployment container subnet`
          : `Resolved address ${ip} is in a permanently protected deployment container subnet`,
    };
  }
  if (cls === "private" && !allowPrivateNetworks) {
    return {
      permanentlyBlocked: false,
      detail:
        source === "target"
          ? `Private network address ${ip} is blocked unless allowPrivateNetworks is enabled`
          : `Resolved private network address ${ip} is blocked unless allowPrivateNetworks is enabled`,
    };
  }
  return null;
}

export async function validateAndResolveEgressTarget(
  rawHost: string,
  port: number,
  allowPrivateNetworks: boolean,
  resolver: HostResolver = defaultHostResolver,
  allowLoopbackForTests = false,
  defaultPort = 443,
  protectedSubnets: readonly string[] = [],
): Promise<TargetValidationResult> {
  const safePort = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : defaultPort;
  const host = normalizeEgressHost(rawHost);
  if (!host || !Number.isInteger(port) || port < 1 || port > 65535) {
    return {
      ok: false,
      host: host ?? INVALID_EGRESS_HOST,
      port: safePort,
      reason: "invalid_target",
      detail: "Invalid target host or port",
    };
  }

  const normalizedProtectedSubnets =
    protectedSubnets.length > 0 ? normalizeProtectedSubnets(protectedSubnets) : [];

  // Direct IP literals: enforce always_blocked and deployment container subnets permanently,
  // and gate other private ranges on allowPrivateNetworks.
  const ipLiteral = parseIpLiteral(host);
  if (ipLiteral) {
    const blocked = checkIpAgainstGuard(
      ipLiteral.canonical,
      "target",
      allowPrivateNetworks,
      normalizedProtectedSubnets,
      false,
    );
    if (blocked) {
      return {
        ok: false,
        host: ipLiteral.canonical,
        port,
        reason: "private_network_blocked",
        permanentlyBlocked: blocked.permanentlyBlocked,
        detail: blocked.detail,
      };
    }
    return {
      ok: true,
      host: ipLiteral.canonical,
      port,
      resolved: { address: ipLiteral.canonical, family: ipLiteral.family },
    };
  }

  // Reject single-label internal hostnames (e.g. localhost, postgres, data-engine) and non-canonical numeric IP spellings.
  const labels = host.split(".");
  if (
    labels.length < 2 ||
    host === "localhost" ||
    host.endsWith(".localhost") ||
    isNonCanonicalNumericHost(host)
  ) {
    return {
      ok: false,
      host,
      port,
      reason: "invalid_target",
      detail: "Single-label internal hostnames and non-canonical numeric addresses are forbidden",
    };
  }

  let addresses: readonly ResolvedAddress[];
  try {
    addresses = await resolver(host);
  } catch (error) {
    return {
      ok: false,
      host,
      port,
      reason: "dns_failed",
      detail: error instanceof Error ? error.message : "DNS resolution failed",
    };
  }
  if (!addresses.length) {
    return { ok: false, host, port, reason: "dns_failed", detail: "DNS returned no addresses" };
  }

  // Evaluate every resolved IP so permanent blocks (container subnets, loopback, metadata)
  // always take precedence over private-network denials regardless of DNS answer order.
  let privateBlock: { detail: string } | null = null;
  for (const entry of addresses) {
    const blocked = checkIpAgainstGuard(
      entry.address,
      "resolved",
      allowPrivateNetworks,
      normalizedProtectedSubnets,
      allowLoopbackForTests,
    );
    if (blocked?.permanentlyBlocked) {
      return {
        ok: false,
        host,
        port,
        reason: "private_network_blocked",
        permanentlyBlocked: true,
        detail: blocked.detail,
      };
    }
    if (blocked && !privateBlock) {
      privateBlock = { detail: blocked.detail };
    }
  }
  if (privateBlock) {
    return {
      ok: false,
      host,
      port,
      reason: "private_network_blocked",
      permanentlyBlocked: false,
      detail: privateBlock.detail,
    };
  }

  const preferred = addresses.find((a) => a.family === 4) ?? addresses[0]!;
  return { ok: true, host, port, resolved: preferred };
}

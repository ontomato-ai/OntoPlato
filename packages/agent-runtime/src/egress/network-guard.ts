import { lookup as dnsLookup } from "node:dns/promises";
import net from "node:net";
import { normalizeEgressHost } from "@ontomato/contracts/sandbox-egress";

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

function parseIpv4Octets(ip: string): [number, number, number, number] | null {
  const parts = ip.split(".");
  if (parts.length !== 4) return null;
  const nums = parts.map((p) => Number(p));
  if (nums.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return null;
  return [nums[0]!, nums[1]!, nums[2]!, nums[3]!];
}

function parseIpv6Groups(ip: string): number[] | null {
  const stripped = ip.toLowerCase().split("%")[0]!;
  const doubleColonParts = stripped.split("::");
  if (doubleColonParts.length > 2) return null;

  const expandHalf = (half: string): number[] | null => {
    if (!half) return [];
    const tokens = half.split(":");
    const groups: number[] = [];
    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i]!;
      if (token.includes(".")) {
        if (i !== tokens.length - 1) return null;
        const octets = parseIpv4Octets(token);
        if (!octets) return null;
        groups.push((octets[0] << 8) | octets[1], (octets[2] << 8) | octets[3]);
      } else {
        if (!/^[0-9a-f]{1,4}$/.test(token)) return null;
        groups.push(parseInt(token, 16));
      }
    }
    return groups;
  };

  if (doubleColonParts.length === 1) {
    const groups = expandHalf(doubleColonParts[0]!);
    return groups && groups.length === 8 ? groups : null;
  }
  const head = expandHalf(doubleColonParts[0]!);
  const tail = expandHalf(doubleColonParts[1]!);
  if (!head || !tail) return null;
  const missing = 8 - head.length - tail.length;
  if (missing < 1) return null;
  return [...head, ...Array<number>(missing).fill(0), ...tail];
}

function isIpv4MappedIpv6(groups: readonly number[]): string | null {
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

export type IpClassification = "public" | "private" | "always_blocked";

/**
 * Classify a resolved IP address for SSRF enforcement:
 * - `always_blocked`: loopback, link-local, cloud metadata endpoints (IPv4 169.254.0.0/16,
 *   Alibaba Cloud 100.100.100.200, AWS EC2 IPv6 IMDS fd00:ec2::254), unspecified, multicast, reserved.
 * - `private`: RFC1918, CGNAT 100.64/10, IPv6 ULA fc00::/7 (requires deployment `allowPrivateNetworks: true`).
 * - `public`: globally routable address.
 */
export function classifyIpAddress(ip: string): IpClassification {
  const version = net.isIP(ip);
  if (version === 4) {
    const octets = parseIpv4Octets(ip);
    if (!octets) return "always_blocked";
    const [a, b, c, d] = octets;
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
  if (version === 6) {
    const groups = parseIpv6Groups(ip);
    if (!groups) return "always_blocked";
    const mapped = isIpv4MappedIpv6(groups);
    if (mapped) return classifyIpAddress(mapped);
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
    const first = groups[0]!;
    // fe80::/10 link-local, ff00::/8 multicast
    if ((first & 0xffc0) === 0xfe80 || (first & 0xff00) === 0xff00) return "always_blocked";
    // fc00::/7 ULA private
    if ((first & 0xfe00) === 0xfc00) return "private";
    return "public";
  }
  return "always_blocked";
}

export const INVALID_EGRESS_HOST = "<invalid>";

export type TargetValidationResult =
  | { ok: true; host: string; port: number; resolved: ResolvedAddress }
  | { ok: false; host: string; port: number; reason: "invalid_target" | "private_network_blocked" | "dns_failed"; detail: string };

export async function validateAndResolveEgressTarget(
  rawHost: string,
  port: number,
  allowPrivateNetworks: boolean,
  resolver: HostResolver = defaultHostResolver,
  allowLoopbackForTests = false,
  defaultPort = 443,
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
  // Reject bare IP literals and single-label internal hostnames (e.g. localhost, postgres, data-engine).
  if (net.isIP(host) !== 0 || !host.includes(".") || host === "localhost" || host.endsWith(".localhost")) {
    return {
      ok: false,
      host,
      port,
      reason: "invalid_target",
      detail: "Direct IP literals and single-label internal hostnames are forbidden",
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

  for (const entry of addresses) {
    const cls = classifyIpAddress(entry.address);
    if (cls === "always_blocked") {
      if (allowLoopbackForTests && (entry.address === "127.0.0.1" || entry.address === "::1")) {
        continue;
      }
      return {
        ok: false,
        host,
        port,
        reason: "private_network_blocked",
        detail: `Resolved address ${entry.address} is blocked`,
      };
    }
    if (cls === "private" && !allowPrivateNetworks) {
      return {
        ok: false,
        host,
        port,
        reason: "private_network_blocked",
        detail: `Resolved private network address ${entry.address} is blocked unless allowPrivateNetworks is enabled`,
      };
    }
  }

  const preferred = addresses.find((a) => a.family === 4) ?? addresses[0]!;
  return { ok: true, host, port, resolved: preferred };
}

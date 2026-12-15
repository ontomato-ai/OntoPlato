import { lookup as dnsLookup } from "node:dns/promises";
import {
  classifyIpAddress,
  isNonCanonicalNumericHost,
  normalizeEgressHost,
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

  // Direct IP literals: enforce always_blocked permanently and gate private ranges on allowPrivateNetworks.
  const ipLiteral = parseIpLiteral(host);
  if (ipLiteral) {
    const cls = classifyIpAddress(ipLiteral.canonical);
    if (cls === "always_blocked") {
      return {
        ok: false,
        host: ipLiteral.canonical,
        port,
        reason: "private_network_blocked",
        detail: `Target address ${ipLiteral.canonical} is permanently blocked`,
      };
    }
    if (cls === "private" && !allowPrivateNetworks) {
      return {
        ok: false,
        host: ipLiteral.canonical,
        port,
        reason: "private_network_blocked",
        detail: `Private network address ${ipLiteral.canonical} is blocked unless allowPrivateNetworks is enabled`,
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

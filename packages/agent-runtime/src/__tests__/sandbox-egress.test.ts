import { describe, expect, it, afterEach } from "vitest";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import http from "node:http";
import https from "node:https";
import net, { type AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { Duplex } from "node:stream";
import tls from "node:tls";
import { randomUUID } from "node:crypto";
import {
  DEFAULT_DEPLOYMENT_EGRESS_POLICY,
  DEFAULT_DOMAIN_EGRESS_POLICY,
  type DeploymentEgressPolicy,
  type DomainEgressPolicy,
  type EgressRecord,
} from "@ontomato/contracts/sandbox-egress";
import {
  EgressApprovalCoordinator,
  EgressCertificateAuthority,
  SandboxEgressProxy,
  classifyIpAddress,
  detectDeploymentContainerSubnets,
  egressCaEnvironment,
  egressDenialMessage,
  egressProxyEnvironment,
  extractInterfaceSubnets,
  validateAndResolveEgressTarget,
  type EgressApprovalChannelBridge,
  type EgressRequestContext,
  type NewEgressRecord,
  type RuntimeEgressStore,
} from "../egress";
import { RuntimeError } from "../errors";

function createFakeStore(
  deployment: DeploymentEgressPolicy = DEFAULT_DEPLOYMENT_EGRESS_POLICY,
  initialDomain: DomainEgressPolicy = DEFAULT_DOMAIN_EGRESS_POLICY,
) {
  let domainPolicy = initialDomain;
  const records: EgressRecord[] = [];
  const pendingQuestions = new Map<
    string,
    { questionId: string; hostId: string; domainId: string; sessionId: string; method: string; host: string; path: string; language: string }
  >();

  const store = {
    deployment,
    async getDomainPolicy() {
      return domainPolicy;
    },
    setDomainPolicy(next: DomainEgressPolicy) {
      domainPolicy = next;
    },
    async record(entry: NewEgressRecord): Promise<EgressRecord> {
      const rec: EgressRecord = {
        id: randomUUID(),
        createdAt: new Date().toISOString(),
        ...entry,
      };
      records.push(rec);
      return rec;
    },
    async registerPendingQuestion(entry: {
      questionId: string;
      hostId: string;
      domainId: string;
      sessionId: string;
      method: string;
      host: string;
      path: string;
      language: string;
    }) {
      pendingQuestions.set(entry.questionId, entry);
    },
    async clearPendingQuestion(questionId: string) {
      pendingQuestions.delete(questionId);
    },
    async listOrphanedPendingQuestions() {
      return [...pendingQuestions.values()];
    },
  };
  return {
    store: store as unknown as RuntimeEgressStore & { setDomainPolicy(next: DomainEgressPolicy): void },
    records,
    pendingQuestions,
  };
}

function createFakeBridge() {
  const publishedQuestions: Array<{
    questionId: string;
    recipientSessionId: string;
    message: string;
    defaultAssumption: string;
    options: Array<{ label: string; isDefault?: boolean }>;
  }> = [];
  const notices: Array<{ noticeId: string; questionId: string; content: string }> = [];
  const waiters: Array<() => void> = [];

  const bridge: EgressApprovalChannelBridge = {
    async publishQuestion(params) {
      publishedQuestions.push({
        questionId: params.questionId,
        recipientSessionId: params.recipientSessionId,
        message: params.message,
        defaultAssumption: params.defaultAssumption,
        options: params.options,
      });
      while (waiters.length) waiters.shift()!();
    },
    async publishSettlementNotice(params) {
      notices.push({ noticeId: params.noticeId, questionId: params.questionId, content: params.content });
      return {
        notice: {
          id: params.noticeId,
          runId: null,
          messageSeq: notices.length,
          contextSeq: null,
          message: {
            role: "notification",
            kind: "session-notice",
            source: { kind: "external" },
            replyTo: params.questionId,
            content: params.content,
            timestamp: Date.now(),
          },
        },
        pendingQuestions: [],
      };
    },
    async findSettlementNotice(_scope, noticeId, questionId) {
      const found = notices.find((n) => n.noticeId === noticeId && n.questionId === questionId);
      if (!found) return null;
      return {
        notice: {
          id: found.noticeId,
          runId: null,
          messageSeq: 1,
          contextSeq: null,
          message: {
            role: "notification",
            kind: "session-notice",
            source: { kind: "external" },
            replyTo: found.questionId,
            content: found.content,
            timestamp: Date.now(),
          },
        },
        pendingQuestions: [],
        originRunId: "00000000-0000-4000-8000-000000000001",
      };
    },
  };

  const waitForQuestion = async (count: number) => {
    while (publishedQuestions.length < count) {
      await new Promise<void>((resolve) => waiters.push(resolve));
    }
    return publishedQuestions[count - 1]!;
  };

  return { bridge, publishedQuestions, notices, waitForQuestion };
}

/** Sends a plain HTTP request through an HTTP proxy. */
function proxyHttpRequest(
  proxyUrl: string,
  method: string,
  targetUrl: string,
  body?: string,
  headers?: Record<string, string>,
): Promise<{ status: number; body: string }> {
  const proxy = new URL(proxyUrl);
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        hostname: proxy.hostname,
        port: Number(proxy.port),
        method,
        path: targetUrl,
        headers: {
          ...headers,
          ...(body ? { "content-length": String(Buffer.byteLength(body)) } : {}),
        },
      },
      (res) => {
        let data = "";
        res.setEncoding("utf8");
        res.on("data", (chunk) => {
          data += chunk;
        });
        res.on("end", () => resolve({ status: res.statusCode ?? 0, body: data }));
      },
    );
    req.on("error", reject);
    if (body) req.write(body);
    req.end();
  });
}

/** Sends an HTTPS request through an HTTP CONNECT MITM proxy, verifying the proxy's ephemeral CA. */
function proxyHttpsRequest(
  proxyUrl: string,
  caCertPem: string,
  method: string,
  targetHost: string,
  targetPort: number,
  targetPath: string,
  body?: string,
  headers?: Record<string, string>,
): Promise<{ connectStatus: number; status?: number; body: string }> {
  const proxy = new URL(proxyUrl);
  const authorityHost = targetHost.includes(":") ? `[${targetHost}]` : targetHost;
  const isIp = /^\d+\.\d+\.\d+\.\d+$/.test(targetHost) || targetHost.includes(":");
  return new Promise((resolve, reject) => {
    const connectReq = http.request({
      hostname: proxy.hostname,
      port: Number(proxy.port),
      method: "CONNECT",
      path: `${authorityHost}:${targetPort}`,
    });
    connectReq.on("error", reject);
    connectReq.on("connect", (connectRes, socket, head) => {
      if (connectRes.statusCode !== 200) {
        let errBody = head.toString("utf8");
        socket.setEncoding("utf8");
        socket.on("data", (c) => {
          errBody += c;
        });
        socket.on("end", () => resolve({ connectStatus: connectRes.statusCode ?? 0, body: errBody }));
        return;
      }
      const tlsSocket = tls.connect({
        socket,
        ...(isIp ? {} : { servername: targetHost }),
        ca: caCertPem,
        rejectUnauthorized: true,
        checkServerIdentity: (_host, cert) => tls.checkServerIdentity(targetHost, cert),
      });
      tlsSocket.on("error", reject);
      const req = https.request(
        {
          hostname: targetHost,
          port: targetPort,
          path: targetPath,
          method,
          createConnection: () => tlsSocket,
          headers: {
            ...headers,
            ...(body ? { "content-length": String(Buffer.byteLength(body)) } : {}),
          },
        },
        (res) => {
          let data = "";
          res.setEncoding("utf8");
          res.on("data", (chunk) => {
            data += chunk;
          });
          res.on("end", () => {
            tlsSocket.destroy();
            resolve({ connectStatus: 200, status: res.statusCode ?? 0, body: data });
          });
        },
      );
      req.on("error", reject);
      if (body) req.write(body);
      req.end();
    });
    connectReq.end();
  });
}

describe("sandbox egress network guard & ephemeral CA", () => {
  it("classifies public, private, and always-blocked IPv4/IPv6 addresses accurately", () => {
    const ip4 = (...octets: [number, number, number, number]) => octets.join(".");
    expect(classifyIpAddress("198.51.100.34")).toBe("public");
    expect(classifyIpAddress(ip4(10, 0, 0, 1))).toBe("private");
    expect(classifyIpAddress(ip4(172, 16, 5, 10))).toBe("private");
    expect(classifyIpAddress(ip4(192, 168, 1, 1))).toBe("private");
    expect(classifyIpAddress(ip4(100, 64, 0, 1))).toBe("private");
    expect(classifyIpAddress("fd12:3456::1")).toBe("private");
    expect(classifyIpAddress("127.0.0.1")).toBe("always_blocked");
    expect(classifyIpAddress(ip4(169, 254, 169, 254))).toBe("always_blocked");
    expect(classifyIpAddress(ip4(100, 100, 100, 200))).toBe("always_blocked");
    expect(classifyIpAddress("fd00:ec2::254")).toBe("always_blocked");
    expect(classifyIpAddress("fd00:0ec2:0:0:0:0:0:0254")).toBe("always_blocked");
    expect(classifyIpAddress("::1")).toBe("always_blocked");
    expect(classifyIpAddress("::ffff:127.0.0.1")).toBe("always_blocked");
    expect(classifyIpAddress("fe80::1")).toBe("always_blocked");
  });

  it("blocks always-blocked IPs and single-label internal names, while gating private IP literals on allowPrivateNetworks", async () => {
    const ip4 = (...octets: [number, number, number, number]) => octets.join(".");
    // Public IP literal is accepted by target validation (still governed by policy rules).
    const publicIp = await validateAndResolveEgressTarget("192.0.2.1", 443, false);
    expect(publicIp).toEqual({
      ok: true,
      host: "192.0.2.1",
      port: 443,
      resolved: { address: "192.0.2.1", family: 4 },
    });

    // Private IP literal is blocked when allowPrivateNetworks=false and allowed when true.
    const privateLiteral = ip4(10, 20, 30, 40);
    const privateLiteralBlocked = await validateAndResolveEgressTarget(privateLiteral, 8443, false);
    expect(privateLiteralBlocked.ok).toBe(false);
    if (!privateLiteralBlocked.ok) expect(privateLiteralBlocked.reason).toBe("private_network_blocked");

    const privateLiteralAllowed = await validateAndResolveEgressTarget(privateLiteral, 8443, true);
    expect(privateLiteralAllowed).toEqual({
      ok: true,
      host: privateLiteral,
      port: 8443,
      resolved: { address: privateLiteral, family: 4 },
    });

    // Loopback, link-local, and cloud metadata IP literals are permanently blocked even with allowPrivateNetworks=true.
    for (const blockedLiteral of [
      "127.0.0.1",
      ip4(169, 254, 169, 254),
      ip4(100, 100, 100, 200),
      "::1",
      "fe80::1",
      "fd00:ec2::254",
    ]) {
      const blocked = await validateAndResolveEgressTarget(blockedLiteral, 80, true);
      expect(blocked.ok).toBe(false);
      if (!blocked.ok) expect(blocked.reason).toBe("private_network_blocked");
    }

    const badTarget = await validateAndResolveEgressTarget("bad host?x=1", 0, false, undefined, false, 443);
    expect(badTarget.ok).toBe(false);
    if (!badTarget.ok) {
      expect(badTarget.host).toBe("<invalid>");
      expect(badTarget.port).toBe(443);
    }

    for (const badHost of [
      "postgres",
      "data-engine",
      "localhost",
      "api.localhost",
      "10.20.30.999",
      "0xC0.0x00.0x02.0x01",
      "0x7f.0.0.1",
      "0177.0.0.1",
      "10.0x01",
      "::ffff:10.0.0.1",
    ]) {
      const invalid = await validateAndResolveEgressTarget(badHost, 5432, true);
      expect(invalid.ok).toBe(false);
      if (!invalid.ok) expect(invalid.reason).toBe("invalid_target");
    }

    for (const meta of [
      { address: ip4(169, 254, 169, 254), family: 4 as const },
      { address: ip4(100, 100, 100, 200), family: 4 as const },
      { address: "fd00:ec2::254", family: 6 as const },
    ]) {
      const metadata = await validateAndResolveEgressTarget(
        "meta.example.com",
        80,
        true,
        async () => [meta],
      );
      expect(metadata.ok).toBe(false);
      if (!metadata.ok) expect(metadata.reason).toBe("private_network_blocked");
    }

    const privateIp = ip4(10, 20, 30, 40);
    const privateBlocked = await validateAndResolveEgressTarget(
      "corp.example.com",
      443,
      false,
      async () => [{ address: privateIp, family: 4 }],
    );
    expect(privateBlocked.ok).toBe(false);
    if (!privateBlocked.ok) expect(privateBlocked.reason).toBe("private_network_blocked");

    const privateAllowed = await validateAndResolveEgressTarget(
      "corp.example.com",
      443,
      true,
      async () => [{ address: privateIp, family: 4 }],
    );
    expect(privateAllowed.ok).toBe(true);
  });

  it("extracts deployment container subnets from non-loopback interfaces and detects container environments", () => {
    const ip4 = (...octets: [number, number, number, number]) => octets.join(".");
    const interfaces: NodeJS.Dict<os.NetworkInterfaceInfo[]> = {
      lo: [
        { address: "127.0.0.1", netmask: "255.0.0.0", family: "IPv4", mac: "00:00:00:00:00:00", internal: true, cidr: "127.0.0.1/8" },
        { address: "::1", netmask: "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", family: "IPv6", mac: "00:00:00:00:00:00", internal: true, cidr: "::1/128", scopeid: 0 },
      ],
      eth0: [
        { address: ip4(172, 18, 0, 4), netmask: "255.255.0.0", family: "IPv4", mac: "02:42:ac:12:00:04", internal: false, cidr: `${ip4(172, 18, 0, 4)}/16` },
        { address: "fe80::42:acff:fe12:4", netmask: "ffff:ffff:ffff:ffff::", family: "IPv6", mac: "02:42:ac:12:00:04", internal: false, cidr: "fe80::42:acff:fe12:4/64", scopeid: 2 },
        { address: "fd00:1234::4", netmask: "ffff:ffff:ffff:ffff::", family: "IPv6", mac: "02:42:ac:12:00:04", internal: false, cidr: "fd00:1234::4/64", scopeid: 0 },
      ],
      eth1: [
        // Missing cidr field falls back to computing prefix length from netmask.
        { address: ip4(10, 89, 0, 5), netmask: "255.255.255.0", family: "IPv4", mac: "02:42:0a:59:00:05", internal: false, cidr: null },
        // Degenerate /0 interface must never be treated as a protected subnet.
        { address: ip4(10, 99, 0, 1), netmask: "0.0.0.0", family: "IPv4", mac: "02:42:0a:63:00:01", internal: false, cidr: `${ip4(10, 99, 0, 1)}/0` },
      ],
    };

    expect(extractInterfaceSubnets(interfaces)).toEqual([
      `${ip4(10, 89, 0, 0)}/24`,
      `${ip4(172, 18, 0, 0)}/16`,
      "fd00:1234::/64",
    ]);

    // Non-Linux hosts never treat host LAN interfaces as container subnets.
    expect(
      detectDeploymentContainerSubnets({
        platform: "darwin",
        existsSync: () => true,
        networkInterfaces: () => interfaces,
      }),
    ).toEqual([]);

    // Non-container Linux host returns empty so host enterprise LAN subnets are never misclassified.
    expect(
      detectDeploymentContainerSubnets({
        platform: "linux",
        env: {},
        existsSync: () => false,
        readFileSync: () => "0::/\n",
        networkInterfaces: () => interfaces,
      }),
    ).toEqual([]);

    // Docker, Podman, Kubernetes, and container cgroup environments all extract container subnets.
    const expected = [`${ip4(10, 89, 0, 0)}/24`, `${ip4(172, 18, 0, 0)}/16`, "fd00:1234::/64"];
    expect(
      detectDeploymentContainerSubnets({
        platform: "linux",
        env: {},
        existsSync: (p) => p === "/.dockerenv",
        readFileSync: () => "0::/\n",
        networkInterfaces: () => interfaces,
      }),
    ).toEqual(expected);
    expect(
      detectDeploymentContainerSubnets({
        platform: "linux",
        env: {},
        existsSync: (p) => p === "/run/.containerenv",
        readFileSync: () => "0::/\n",
        networkInterfaces: () => interfaces,
      }),
    ).toEqual(expected);
    expect(
      detectDeploymentContainerSubnets({
        platform: "linux",
        env: { KUBERNETES_SERVICE_HOST: "192.0.2.1" },
        existsSync: () => false,
        readFileSync: () => "0::/\n",
        networkInterfaces: () => interfaces,
      }),
    ).toEqual(expected);
    expect(
      detectDeploymentContainerSubnets({
        platform: "linux",
        env: {},
        existsSync: () => false,
        readFileSync: () => "12:memory:/docker/abcdef123456\n",
        networkInterfaces: () => interfaces,
      }),
    ).toEqual(expected);
  });

  it("permanently blocks deployment container subnets regardless of allowPrivateNetworks while allowing sibling private IPs", async () => {
    const ip4 = (...octets: [number, number, number, number]) => octets.join(".");
    const protectedSubnets = [`${ip4(172, 18, 0, 0)}/16`, "fd00:1234::/64"];

    // Direct IPv4/IPv6 literals inside container subnets are permanently blocked even when allowPrivateNetworks=true.
    for (const target of [ip4(172, 18, 0, 1), ip4(172, 18, 0, 2), ip4(172, 18, 0, 5), "fd00:1234::2"]) {
      const result = await validateAndResolveEgressTarget(target, 5432, true, undefined, false, 443, protectedSubnets);
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.reason).toBe("private_network_blocked");
        expect(result.permanentlyBlocked).toBe(true);
      }
    }

    // DNS answers resolving into the container subnet (single, multi-record, IPv4-mapped IPv6, or IPv6) are blocked.
    for (const answers of [
      [{ address: ip4(172, 18, 0, 3), family: 4 as const }],
      [
        { address: "198.51.100.10", family: 4 as const },
        { address: ip4(172, 18, 0, 3), family: 4 as const },
      ],
      [{ address: `::ffff:${ip4(172, 18, 0, 2)}`, family: 6 as const }],
      [{ address: "fd00:1234::3", family: 6 as const }],
    ]) {
      const result = await validateAndResolveEgressTarget(
        "db.internal.example.com",
        5432,
        true,
        async () => answers,
        false,
        443,
        protectedSubnets,
      );
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.reason).toBe("private_network_blocked");
        expect(result.permanentlyBlocked).toBe(true);
      }
    }

    // Mixed DNS records with allowPrivateNetworks=false always prioritize permanent blocks regardless of order.
    for (const orderedAnswers of [
      [
        { address: ip4(10, 20, 30, 40), family: 4 as const },
        { address: ip4(172, 18, 0, 2), family: 4 as const },
      ],
      [
        { address: ip4(172, 18, 0, 2), family: 4 as const },
        { address: ip4(10, 20, 30, 40), family: 4 as const },
      ],
    ]) {
      const mixed = await validateAndResolveEgressTarget(
        "mixed.internal.example.com",
        5432,
        false,
        async () => orderedAnswers,
        false,
        443,
        protectedSubnets,
      );
      expect(mixed.ok).toBe(false);
      if (!mixed.ok) {
        expect(mixed.reason).toBe("private_network_blocked");
        expect(mixed.permanentlyBlocked).toBe(true);
      }
    }

    // Ordinary private IPs in the same RFC1918 / ULA class but outside the container subnet still work when enabled.
    for (const sibling of [ip4(172, 19, 0, 5), ip4(172, 16, 5, 10), ip4(10, 20, 30, 40), "fd00:5678::2"]) {
      const allowed = await validateAndResolveEgressTarget(sibling, 8443, true, undefined, false, 443, protectedSubnets);
      expect(allowed.ok).toBe(true);
      const blocked = await validateAndResolveEgressTarget(sibling, 8443, false, undefined, false, 443, protectedSubnets);
      expect(blocked.ok).toBe(false);
      if (!blocked.ok) {
        expect(blocked.reason).toBe("private_network_blocked");
        expect(blocked.permanentlyBlocked).toBe(false);
      }
    }

    // Permanent denial message never tells users to enable allowPrivateNetworks to reach protected targets.
    const permanentZh = egressDenialMessage("zh-CN", "private_network_blocked", { method: "GET", host: ip4(172, 18, 0, 2), path: "/" }, { permanentlyBlocked: true });
    expect(permanentZh).toContain("永久禁止");
    const permanentEn = egressDenialMessage("en", "private_network_blocked", { method: "GET", host: ip4(172, 18, 0, 2), path: "/" }, { permanentlyBlocked: true });
    expect(permanentEn).toContain("permanently protected");
  });

  it("signs valid per-host leaf certificates with DNS SAN for domains and IP SAN for IPv4/IPv6 literals", async () => {
    const ca = new EgressCertificateAuthority();
    for (const target of ["api.example.com", "10.20.30.40", "fd00:1::10"]) {
      const leaf = ca.leafCredentials(target);
      const server = https.createServer({ key: leaf.key, cert: leaf.cert }, (_req, res) => {
        res.end(`ok:${target}`);
      });
      await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
      const port = (server.address() as AddressInfo).port;
      const isIp = /^\d+\.\d+\.\d+\.\d+$/.test(target) || target.includes(":");
      try {
        const body = await new Promise<string>((resolve, reject) => {
          const req = https.request(
            {
              hostname: "127.0.0.1",
              port,
              ...(isIp ? {} : { servername: target }),
              ca: ca.caCertPem,
              rejectUnauthorized: true,
              checkServerIdentity: (_host, cert) => tls.checkServerIdentity(target, cert),
            },
            (res) => {
              let out = "";
              res.on("data", (c) => {
                out += c;
              });
              res.on("end", () => resolve(out));
            },
          );
          req.on("error", reject);
          req.end();
        });
        expect(body).toBe(`ok:${target}`);
      } finally {
        server.closeAllConnections();
        await new Promise<void>((resolve) => server.close(() => resolve()));
      }
    }
  });
});

describe("SandboxEgressProxy and EgressApprovalCoordinator", () => {
  const closers: Array<() => Promise<void>> = [];

  afterEach(async () => {
    while (closers.length) {
      await closers.pop()!();
    }
  });

  async function startHttpUpstream() {
    const seen: Array<{ method: string; url: string; body: string }> = [];
    const server = http.createServer(async (req, res) => {
      const chunks: Buffer[] = [];
      for await (const c of req) chunks.push(Buffer.from(c));
      const body = Buffer.concat(chunks).toString("utf8");
      seen.push({ method: req.method ?? "", url: req.url ?? "", body });
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ ok: true, method: req.method, url: req.url, echoed: body }));
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    closers.push(async () => {
      server.closeAllConnections();
      await new Promise<void>((resolve) => server.close(() => resolve()));
    });
    return { port: (server.address() as AddressInfo).port, seen };
  }

  async function startHttpsUpstream(certHost = "api.example.com") {
    const upstreamCa = new EgressCertificateAuthority();
    const leaf = upstreamCa.leafCredentials(certHost);
    const seen: Array<{ method: string; url: string; body: string }> = [];
    const server = https.createServer({ key: leaf.key, cert: leaf.cert }, async (req, res) => {
      const chunks: Buffer[] = [];
      for await (const c of req) chunks.push(Buffer.from(c));
      const body = Buffer.concat(chunks).toString("utf8");
      seen.push({ method: req.method ?? "", url: req.url ?? "", body });
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ ok: true, method: req.method, url: req.url, echoed: body }));
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    closers.push(async () => {
      server.closeAllConnections();
      await new Promise<void>((resolve) => server.close(() => resolve()));
    });
    return { port: (server.address() as AddressInfo).port, caPem: upstreamCa.caCertPem, seen };
  }

  it("enforces HTTPS method-level rules via TLS MITM and strips query/headers/body from records", async () => {
    const upstream = await startHttpsUpstream();
    const ca = new EgressCertificateAuthority();
    const fake = createFakeStore(DEFAULT_DEPLOYMENT_EGRESS_POLICY, {
      version: 1,
      defaultAction: "ask",
      rules: [
        { domain: "api.example.com", methods: ["GET"], action: "allow" },
        { domain: "api.example.com", methods: ["POST"], action: "deny" },
      ],
    });
    const { bridge } = createFakeBridge();
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    const proxy = new SandboxEgressProxy(ca, fake.store, approvals, {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
      upstreamCaForTests: upstream.caPem,
    });

    const ctx: EgressRequestContext = {
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000010",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-1",
      callerName: "sync_issues",
      language: "zh-CN",
    };
    const bound = await proxy.bindLoopback(() => ctx);
    closers.push(bound.close);

    // GET allowed; upstream sees query string, audit record strips query string.
    const getRes = await proxyHttpsRequest(
      bound.url,
      ca.caCertPem,
      "GET",
      "api.example.com",
      upstream.port,
      "/v1/items?secret=top-secret",
      undefined,
      { Authorization: "Bearer super-secret" },
    );
    expect(getRes.connectStatus).toBe(200);
    expect(getRes.status).toBe(200);
    expect(JSON.parse(getRes.body)).toMatchObject({ ok: true, method: "GET", url: "/v1/items?secret=top-secret" });
    expect(fake.records).toHaveLength(1);
    expect(fake.records[0]).toMatchObject({
      method: "GET",
      scheme: "https",
      host: "api.example.com",
      path: "/v1/items",
      decision: "allow",
      decisionSource: "domain_rule",
      statusCode: 200,
      callerKind: "action",
      callerName: "sync_issues",
    });
    expect(JSON.stringify(fake.records[0])).not.toContain("top-secret");
    expect(JSON.stringify(fake.records[0])).not.toContain("super-secret");

    // POST denied by method rule; upstream never sees the request.
    const postRes = await proxyHttpsRequest(
      bound.url,
      ca.caCertPem,
      "POST",
      "api.example.com",
      upstream.port,
      "/v1/items?token=abc",
      JSON.stringify({ payload: "sensitive" }),
    );
    expect(postRes.connectStatus).toBe(200);
    expect(postRes.status).toBe(403);
    expect(postRes.body).toContain("系统设置 → 连接 → 沙箱出网");
    expect(postRes.body).toContain("api.example.com");
    expect(upstream.seen).toHaveLength(1);
    expect(fake.records).toHaveLength(2);
    expect(fake.records[1]).toMatchObject({
      method: "POST",
      path: "/v1/items",
      decision: "deny",
      decisionSource: "domain_rule",
      statusCode: 403,
    });
    expect(JSON.stringify(fake.records[1])).not.toContain("sensitive");
  });

  it("fails closed for non-interactive code executions hitting ask with localized guidance", async () => {
    const upstream = await startHttpUpstream();
    const ca = new EgressCertificateAuthority();
    const fake = createFakeStore(DEFAULT_DEPLOYMENT_EGRESS_POLICY, DEFAULT_DOMAIN_EGRESS_POLICY);
    const { bridge, publishedQuestions } = createFakeBridge();
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    const proxy = new SandboxEgressProxy(ca, fake.store, approvals, {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
    });

    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000020",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-2",
      callerName: "github_sync",
      language: "en",
    }));
    closers.push(bound.close);

    const res = await proxyHttpRequest(bound.url, "GET", `http://api.example.com:${upstream.port}/repos`);
    expect(res.status).toBe(403);
    expect(res.body).toContain("System settings -> Connections -> Sandbox egress");
    expect(publishedQuestions).toHaveLength(0);
    expect(upstream.seen).toHaveLength(0);
    expect(fake.records[0]).toMatchObject({
      decision: "deny",
      decisionSource: "approval_unavailable",
      sourceKind: "code_execution",
    });
  });

  it("supports interactive 3-option approval (deny, allow once, allow for session), initiator check, and body preservation", async () => {
    const upstream = await startHttpUpstream();
    const ca = new EgressCertificateAuthority();
    const fake = createFakeStore(DEFAULT_DEPLOYMENT_EGRESS_POLICY, DEFAULT_DOMAIN_EGRESS_POLICY);
    const { bridge, publishedQuestions, notices, waitForQuestion } = createFakeBridge();
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    const proxy = new SandboxEgressProxy(ca, fake.store, approvals, {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
    });

    const scope = { hostId: "workbench", domainId: "domain-1" };
    const sessionId = "00000000-0000-4000-8000-000000000100";
    const runId = "00000000-0000-4000-8000-000000000101";
    const sessionRef = { providerId: "workbench", sessionId };

    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId,
      runId,
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: null,
      language: "zh-CN",
      interactive: {
        sourceScope: scope,
        sourceSession: sessionRef,
        sourceRunId: runId,
        rootRunId: runId,
        recipient: { session: sessionRef, actor: { id: "00000000-0000-4000-8000-000000000102", domainId: "domain-1" } },
        recipientScope: scope,
        initiatorUserId: "alice",
      },
    }));
    closers.push(bound.close);

    // 1) First request: non-initiator rejected with 403; initiator picks Deny (option 0).
    const firstReq = proxyHttpRequest(
      bound.url,
      "POST",
      `http://api.example.com:${upstream.port}/issues?secret=hidden-query`,
      JSON.stringify({ title: "bug report" }),
    );
    const q1 = await waitForQuestion(1);
    expect(q1.message).toContain("POST");
    expect(q1.message).toContain("api.example.com");
    expect(q1.message).toContain("/issues");
    expect(q1.message).not.toContain("hidden-query");
    expect(q1.options.map((o) => o.label)).toEqual(["拒绝", "允许本次", "本次会话允许此域名"]);

    await expect(
      approvals.tryHandleUserAnswer({
        scope,
        sessionId,
        inputId: randomUUID(),
        questionId: q1.questionId,
        selectedOption: 1,
        respondentUserId: "bob",
        sessionRef,
      }),
    ).rejects.toThrow(RuntimeError);

    const denyAnswer = await approvals.tryHandleUserAnswer({
      scope,
      sessionId,
      inputId: randomUUID(),
      questionId: q1.questionId,
      selectedOption: 0,
      respondentUserId: "alice",
      sessionRef,
    });
    expect(denyAnswer?.delivery.delivery).toBe("receipt");
    const firstRes = await firstReq;
    expect(firstRes.status).toBe(403);
    expect(upstream.seen).toHaveLength(0);
    expect(fake.records[0]).toMatchObject({ decision: "deny", decisionSource: "user_denied", approverUserId: "alice" });

    // 2) Second request: initiator picks Allow once (option 1), verifying POST body arrives intact.
    const secondReq = proxyHttpRequest(
      bound.url,
      "POST",
      `http://api.example.com:${upstream.port}/issues`,
      JSON.stringify({ title: "feedback payload" }),
    );
    const q2 = await waitForQuestion(2);
    await approvals.tryHandleUserAnswer({
      scope,
      sessionId,
      inputId: randomUUID(),
      questionId: q2.questionId,
      selectedOption: 1,
      respondentUserId: "alice",
      sessionRef,
    });
    const secondRes = await secondReq;
    expect(secondRes.status).toBe(200);
    expect(JSON.parse(secondRes.body).echoed).toBe(JSON.stringify({ title: "feedback payload" }));
    expect(fake.records[1]).toMatchObject({
      decision: "allow",
      decisionSource: "user_approved_once",
      approverUserId: "alice",
    });

    // 3) Third request still asks because previous choice was allow-once; initiator picks Allow for session (option 2).
    const thirdReq = proxyHttpRequest(bound.url, "GET", `http://api.example.com:${upstream.port}/issues/1`);
    const q3 = await waitForQuestion(3);
    await approvals.tryHandleUserAnswer({
      scope,
      sessionId,
      inputId: randomUUID(),
      questionId: q3.questionId,
      selectedOption: 2,
      respondentUserId: "alice",
      sessionRef,
    });
    const thirdRes = await thirdReq;
    expect(thirdRes.status).toBe(200);
    expect(fake.records[2]).toMatchObject({ decision: "allow", decisionSource: "user_approved_session" });

    // 4) Fourth request in same session goes through immediately without asking!
    const fourthRes = await proxyHttpRequest(bound.url, "GET", `http://api.example.com:${upstream.port}/issues/2`);
    expect(fourthRes.status).toBe(200);
    expect(publishedQuestions).toHaveLength(3);
    expect(fake.records[3]).toMatchObject({ decision: "allow", decisionSource: "user_approved_session" });

    // 5) Clearing session invalidates in-memory session allow.
    approvals.clearSession(scope, sessionId);
    expect(approvals.isSessionAllowed(scope, sessionId, "alice", "api.example.com")).toBe(false);
    expect(notices).toHaveLength(3);
  });

  it("settles orphaned pending questions on startup recovery", async () => {
    const fake = createFakeStore();
    const { bridge, notices } = createFakeBridge();
    await fake.store.registerPendingQuestion({
      questionId: "00000000-0000-4000-8000-000000000999",
      hostId: "workbench",
      domainId: "domain-1",
      sessionId: "00000000-0000-4000-8000-000000000888",
      method: "POST",
      host: "api.example.com",
      path: "/v1/feedback",
      language: "zh-CN",
    });
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    await approvals.recoverOrphanedQuestions();
    expect(notices).toHaveLength(1);
    expect(notices[0]!.questionId).toBe("00000000-0000-4000-8000-000000000999");
    expect(notices[0]!.content).toContain("超时或取消");
    expect(fake.pendingQuestions.size).toBe(0);
  });

  it("blocks all outbound traffic immediately when deployment enabled=false", async () => {
    const upstream = await startHttpsUpstream();
    const ca = new EgressCertificateAuthority();
    const fake = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, enabled: false },
      { version: 1, defaultAction: "ask", rules: [{ domain: "api.example.com", action: "allow" }] },
    );
    const { bridge } = createFakeBridge();
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    const proxy = new SandboxEgressProxy(ca, fake.store, approvals, {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
      upstreamCaForTests: upstream.caPem,
    });
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId: "00000000-0000-4000-8000-000000000200",
      runId: "00000000-0000-4000-8000-000000000201",
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: null,
      language: "en",
    }));
    closers.push(bound.close);

    const res = await proxyHttpsRequest(bound.url, ca.caCertPem, "GET", "api.example.com", upstream.port, "/v1");
    expect(res.connectStatus).toBe(403);
    expect(upstream.seen).toHaveLength(0);
    expect(fake.records[0]).toMatchObject({ decision: "deny", decisionSource: "deployment_disabled" });
  });

  it("enforces newly added deny rule if domain policy tightens while interactive approval is pending", async () => {
    const upstream = await startHttpsUpstream();
    const ca = new EgressCertificateAuthority();
    const fake = createFakeStore(DEFAULT_DEPLOYMENT_EGRESS_POLICY, DEFAULT_DOMAIN_EGRESS_POLICY);
    const { bridge, publishedQuestions, waitForQuestion } = createFakeBridge();
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    const proxy = new SandboxEgressProxy(ca, fake.store, approvals, {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
      upstreamCaForTests: upstream.caPem,
    });
    const sessionId = "00000000-0000-4000-8000-000000000300";
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId,
      runId: "00000000-0000-4000-8000-000000000301",
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: null,
      language: "en",
      interactive: {
        sourceScope: { hostId: "workbench", domainId: "domain-1" },
        sourceSession: { providerId: "platform", sessionId },
        sourceRunId: "00000000-0000-4000-8000-000000000301",
        rootRunId: "00000000-0000-4000-8000-000000000301",
        recipient: {
          session: { providerId: "platform", sessionId },
          actor: { id: "00000000-0000-4000-8000-000000000302", domainId: "domain-1" },
        },
        recipientScope: { hostId: "workbench", domainId: "domain-1" },
        initiatorUserId: "alice",
      },
    }));
    closers.push(bound.close);

    const pendingReq = proxyHttpsRequest(bound.url, ca.caCertPem, "POST", "api.example.com", upstream.port, "/v1/send");
    await waitForQuestion(1);

    // Unauthenticated (null) respondent is rejected with 403.
    await expect(
      approvals.tryHandleUserAnswer({
        scope: { hostId: "workbench", domainId: "domain-1" },
        sessionId,
        inputId: "00000000-0000-4000-8000-000000000399",
        questionId: publishedQuestions[0]!.questionId,
        selectedOption: 1,
        respondentUserId: null,
        sessionRef: { providerId: "platform", sessionId },
      }),
    ).rejects.toMatchObject({ status: 403 });

    // Admin adds a deny rule on parent domain example.com while approval is pending.
    fake.store.setDomainPolicy({
      version: 1,
      defaultAction: null,
      rules: [{ domain: "example.com", action: "deny" }],
    });

    await approvals.tryHandleUserAnswer({
      scope: { hostId: "workbench", domainId: "domain-1" },
      sessionId,
      inputId: "00000000-0000-4000-8000-000000000398",
      questionId: publishedQuestions[0]!.questionId,
      selectedOption: 1,
      respondentUserId: "alice",
      sessionRef: { providerId: "platform", sessionId },
    });

    const res = await pendingReq;
    expect(res.connectStatus).toBe(403);
    expect(upstream.seen).toHaveLength(0);
    expect(fake.records.at(-1)).toMatchObject({
      method: "CONNECT",
      path: "",
      decision: "deny",
      decisionSource: "domain_rule",
      matchedRule: "domain: example.com -> deny",
    });
  });

  it("passes through CONNECT tunnels verbatim for private-IP HTTPS with private CA when no method restriction applies, and blocks when allowPrivateNetworks=false", async () => {
    const privateIp = "10.20.30.40";
    const upstream = await startHttpsUpstream(privateIp);
    const proxyCa = new EgressCertificateAuthority();
    const { bridge } = createFakeBridge();

    // 1) allowPrivateNetworks=true + CIDR allow rule (no methods): client verifies upstream's own private CA directly!
    const fakeAllowed = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: true },
      { version: 1, defaultAction: "ask", rules: [{ domain: "10.20.30.0/24", action: "allow" }] },
    );
    const proxyAllowed = new SandboxEgressProxy(
      proxyCa,
      fakeAllowed.store,
      new EgressApprovalCoordinator(fakeAllowed.store, bridge, 30),
      {
        protectedSubnets: [],
        ipDialOverrideForTests: (ip) => (ip === privateIp ? { address: "127.0.0.1", family: 4 } : null),
      },
    );
    const boundAllowed = await proxyAllowed.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000401",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-internal",
      callerName: "internal_sync",
      language: "zh-CN",
    }));
    closers.push(boundAllowed.close);

    // Client trusts ONLY the upstream server's private CA (NOT proxyCa!) -> succeeds ONLY because TLS is NOT MITM'd!
    const resOk = await proxyHttpsRequest(
      boundAllowed.url,
      upstream.caPem,
      "POST",
      privateIp,
      upstream.port,
      "/api/internal?token=do-not-log",
      JSON.stringify({ device: "pump-1" }),
    );
    expect(resOk.connectStatus).toBe(200);
    expect(resOk.status).toBe(200);
    expect(JSON.parse(resOk.body)).toMatchObject({ ok: true, method: "POST", url: "/api/internal?token=do-not-log" });
    expect(fakeAllowed.records).toHaveLength(1);
    expect(fakeAllowed.records[0]).toMatchObject({
      method: "CONNECT",
      scheme: "https",
      host: privateIp,
      port: upstream.port,
      path: "",
      decision: "allow",
      decisionSource: "domain_rule",
      matchedRule: "domain: 10.20.30.0/24 -> allow",
      statusCode: null,
      errorCode: null,
    });

    // 2) allowPrivateNetworks=false + same CIDR rule -> blocked with private_network_blocked and recorded!
    const fakeBlocked = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: false },
      { version: 1, defaultAction: "ask", rules: [{ domain: "10.20.30.0/24", action: "allow" }] },
    );
    let capturedDenial = "";
    const proxyBlocked = new SandboxEgressProxy(
      proxyCa,
      fakeBlocked.store,
      new EgressApprovalCoordinator(fakeBlocked.store, bridge, 30),
      {
        protectedSubnets: [],
        ipDialOverrideForTests: (ip) => (ip === privateIp ? { address: "127.0.0.1", family: 4 } : null),
      },
    );
    const boundBlocked = await proxyBlocked.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000402",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-internal",
      callerName: "internal_sync",
      language: "zh-CN",
      onDenied: (msg) => {
        capturedDenial = msg;
      },
    }));
    closers.push(boundBlocked.close);

    const resBlocked = await proxyHttpsRequest(boundBlocked.url, upstream.caPem, "GET", privateIp, upstream.port, "/api/internal");
    expect(resBlocked.connectStatus).toBe(403);
    expect(capturedDenial).toContain("allowPrivateNetworks");
    expect(upstream.seen).toHaveLength(1);
    expect(fakeBlocked.records).toHaveLength(1);
    expect(fakeBlocked.records[0]).toMatchObject({
      method: "CONNECT",
      scheme: "https",
      host: privateIp,
      path: "",
      decision: "deny",
      decisionSource: "private_network_blocked",
      statusCode: 403,
    });
  });

  it("supports private-IP plain HTTP gated on allowPrivateNetworks and TLS MITM on private-IP method-restricted HTTPS", async () => {
    const httpIp = "10.20.30.41";
    const httpsIp = "10.20.30.40";
    const httpUpstream = await startHttpUpstream();
    const httpsUpstream = await startHttpsUpstream(httpsIp);
    const proxyCa = new EgressCertificateAuthority();
    const { bridge } = createFakeBridge();

    const fake = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: true },
      {
        version: 1,
        defaultAction: "ask",
        rules: [
          { domain: httpIp, action: "allow" },
          { domain: httpsIp, methods: ["GET"], action: "allow" },
          { domain: httpsIp, methods: ["POST"], action: "deny" },
        ],
      },
    );
    const proxy = new SandboxEgressProxy(
      proxyCa,
      fake.store,
      new EgressApprovalCoordinator(fake.store, bridge, 30),
      {
        protectedSubnets: [],
        upstreamCaForTests: httpsUpstream.caPem,
        ipDialOverrideForTests: (ip) =>
          ip === httpIp || ip === httpsIp ? { address: "127.0.0.1", family: 4 } : null,
      },
    );
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000403",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-intranet",
      callerName: "intranet_sync",
      language: "en",
    }));
    closers.push(bound.close);

    // 1) Private-IP plain HTTP passes when allowPrivateNetworks=true and logs exact method + stripped path.
    const httpRes = await proxyHttpRequest(bound.url, "GET", `http://${httpIp}:${httpUpstream.port}/notify?key=secret`);
    expect(httpRes.status).toBe(200);
    expect(fake.records[0]).toMatchObject({
      method: "GET",
      scheme: "http",
      host: httpIp,
      path: "/notify",
      decision: "allow",
      decisionSource: "domain_rule",
    });

    // 1b) Private-IP plain HTTP is blocked and recorded when allowPrivateNetworks=false.
    const fakeHttpBlocked = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: false },
      { version: 1, defaultAction: "ask", rules: [{ domain: httpIp, action: "allow" }] },
    );
    const proxyHttpBlocked = new SandboxEgressProxy(
      proxyCa,
      fakeHttpBlocked.store,
      new EgressApprovalCoordinator(fakeHttpBlocked.store, bridge, 30),
      {
        protectedSubnets: [],
        ipDialOverrideForTests: (ip) => (ip === httpIp ? { address: "127.0.0.1", family: 4 } : null),
      },
    );
    const boundHttpBlocked = await proxyHttpBlocked.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000404",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-intranet",
      callerName: "intranet_sync",
      language: "en",
    }));
    closers.push(boundHttpBlocked.close);
    const httpBlockedRes = await proxyHttpRequest(boundHttpBlocked.url, "GET", `http://${httpIp}:${httpUpstream.port}/notify`);
    expect(httpBlockedRes.status).toBe(403);
    expect(fakeHttpBlocked.records[0]).toMatchObject({
      method: "GET",
      scheme: "http",
      host: httpIp,
      path: "/notify",
      decision: "deny",
      decisionSource: "private_network_blocked",
      statusCode: 403,
    });

    // 2) Private-IP HTTPS with method restriction terminates TLS using IP SAN leaf cert and enforces GET allow / POST deny.
    const httpsGet = await proxyHttpsRequest(bound.url, proxyCa.caCertPem, "GET", httpsIp, httpsUpstream.port, "/v1/data?x=1");
    expect(httpsGet.connectStatus).toBe(200);
    expect(httpsGet.status).toBe(200);
    expect(fake.records[1]).toMatchObject({
      method: "GET",
      scheme: "https",
      host: httpsIp,
      path: "/v1/data",
      decision: "allow",
      decisionSource: "domain_rule",
      statusCode: 200,
    });

    const httpsPost = await proxyHttpsRequest(bound.url, proxyCa.caCertPem, "POST", httpsIp, httpsUpstream.port, "/v1/data", "{}");
    expect(httpsPost.connectStatus).toBe(200);
    expect(httpsPost.status).toBe(403);
    expect(httpsUpstream.seen).toHaveLength(1);
    expect(fake.records[2]).toMatchObject({
      method: "POST",
      scheme: "https",
      host: httpsIp,
      path: "/v1/data",
      decision: "deny",
      decisionSource: "domain_rule",
      statusCode: 403,
    });
  });

  it("supports interactive CONNECT passthrough approval preserving private CA and per-session caching", async () => {
    const privateIp = "10.20.30.40";
    const upstream = await startHttpsUpstream(privateIp);
    const proxyCa = new EgressCertificateAuthority();
    const fake = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: true },
      DEFAULT_DOMAIN_EGRESS_POLICY,
    );
    const { bridge, publishedQuestions, waitForQuestion } = createFakeBridge();
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    const proxy = new SandboxEgressProxy(proxyCa, fake.store, approvals, {
      protectedSubnets: [],
      ipDialOverrideForTests: (ip) => (ip === privateIp ? { address: "127.0.0.1", family: 4 } : null),
    });

    const scope = { hostId: "workbench", domainId: "domain-1" };
    const sessionId = "00000000-0000-4000-8000-000000000500";
    const runId = "00000000-0000-4000-8000-000000000501";
    const sessionRef = { providerId: "workbench", sessionId };
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId,
      runId,
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: null,
      language: "zh-CN",
      interactive: {
        sourceScope: scope,
        sourceSession: sessionRef,
        sourceRunId: runId,
        rootRunId: runId,
        recipient: { session: sessionRef, actor: { id: "00000000-0000-4000-8000-000000000502", domainId: "domain-1" } },
        recipientScope: scope,
        initiatorUserId: "alice",
      },
    }));
    closers.push(bound.close);

    // First HTTPS CONNECT asks user (no path shown); user selects Allow for session -> private CA succeeds verbatim!
    const req1 = proxyHttpsRequest(bound.url, upstream.caPem, "GET", privateIp, upstream.port, "/first");
    const q1 = await waitForQuestion(1);
    expect(q1.message).toContain(privateIp);
    await approvals.tryHandleUserAnswer({
      scope,
      sessionId,
      inputId: randomUUID(),
      questionId: q1.questionId,
      selectedOption: 2,
      respondentUserId: "alice",
      sessionRef,
    });
    const res1 = await req1;
    expect(res1.connectStatus).toBe(200);
    expect(res1.status).toBe(200);
    expect(fake.records[0]).toMatchObject({
      method: "CONNECT",
      host: privateIp,
      path: "",
      decision: "allow",
      decisionSource: "user_approved_session",
      approverUserId: "alice",
    });

    // Second HTTPS CONNECT in same session reuses in-memory allow without re-asking.
    const res2 = await proxyHttpsRequest(bound.url, upstream.caPem, "GET", privateIp, upstream.port, "/second");
    expect(res2.connectStatus).toBe(200);
    expect(res2.status).toBe(200);
    expect(publishedQuestions).toHaveLength(1);
    expect(fake.records[1]).toMatchObject({
      method: "CONNECT",
      host: privateIp,
      decision: "allow",
      decisionSource: "user_approved_session",
    });
  });

  it("merges deployment enterprise CAs into the sandbox CA bundle and preserves explicit Action CA env while enforcing proxy vars", async () => {
    const tmpDir = await mkdtemp(path.join(os.tmpdir(), "egress-ca-test-"));
    closers.push(() => rm(tmpDir, { recursive: true, force: true }));

    const enterpriseCa = new EgressCertificateAuthority();
    const proxyCa = new EgressCertificateAuthority();
    const enterprisePath = path.join(tmpDir, "enterprise-root.pem");
    const bundlePath = path.join(tmpDir, "sandbox-ca-bundle.pem");
    await writeFile(enterprisePath, enterpriseCa.caCertPem, "utf8");

    await proxyCa.writeCaBundle(bundlePath, [enterprisePath]);
    const written = await readFile(bundlePath, "utf8");
    expect(written).toContain(enterpriseCa.caCertPem.trim());
    expect(written).toContain(proxyCa.caCertPem.trim());

    // Action-specified REQUESTS_CA_BUNDLE overrides default CA env, while runtime proxy env cannot be overridden.
    const mergedEnv: Record<string, string> = {
      ...egressCaEnvironment(bundlePath),
      REQUESTS_CA_BUNDLE: "/workspace/custom-ca.pem",
      HTTPS_PROXY: "http://evil.invalid:9999",
      ...egressProxyEnvironment("http://127.0.0.1:17003"),
    };
    expect(mergedEnv.REQUESTS_CA_BUNDLE).toBe("/workspace/custom-ca.pem");
    expect(mergedEnv.SSL_CERT_FILE).toBe(bundlePath);
    expect(mergedEnv.HTTPS_PROXY).toBe("http://127.0.0.1:17003");
  });

  it("preserves reverse-direction traffic when passthrough upstream half-closes first", async () => {
    const privateIp = "10.20.30.40";
    let resolveServerDone!: (received: string) => void;
    const serverDone = new Promise<string>((resolve) => {
      resolveServerDone = resolve;
    });
    const halfCloseServer = net.createServer({ allowHalfOpen: true }, (socket) => {
      let receivedFromClient = "";
      socket.setEncoding("utf8");
      socket.on("data", (chunk) => {
        receivedFromClient += chunk;
      });
      socket.on("end", () => {
        resolveServerDone(receivedFromClient);
      });
      // Immediately send server payload + FIN (half-close) while keeping read side open for client's trailing bytes.
      socket.end("SERVER_FIN");
    });
    await new Promise<void>((resolve) => halfCloseServer.listen(0, "127.0.0.1", resolve));
    const serverPort = (halfCloseServer.address() as AddressInfo).port;
    closers.push(async () => {
      halfCloseServer.close();
    });

    const proxyCa = new EgressCertificateAuthority();
    const fake = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: true },
      { version: 1, defaultAction: "ask", rules: [{ domain: privateIp, action: "allow" }] },
    );
    const { bridge } = createFakeBridge();
    const proxy = new SandboxEgressProxy(proxyCa, fake.store, new EgressApprovalCoordinator(fake.store, bridge, 30), {
      protectedSubnets: [],
      ipDialOverrideForTests: (ip) => (ip === privateIp ? { address: "127.0.0.1", family: 4 } : null),
    });
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000601",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-hc",
      callerName: "half_close_test",
      language: "en",
    }));
    closers.push(bound.close);

    const proxyUrl = new URL(bound.url);
    const serverReply = await new Promise<string>((resolve, reject) => {
      const client = net.connect({ host: proxyUrl.hostname, port: Number(proxyUrl.port), allowHalfOpen: true });
      let headersDone = false;
      let buf = "";
      let body = "";
      client.on("error", reject);
      client.on("data", (chunk) => {
        const text = chunk.toString("utf8");
        if (!headersDone) {
          buf += text;
          const idx = buf.indexOf("\r\n\r\n");
          if (idx >= 0) {
            headersDone = true;
            body += buf.slice(idx + 4);
          }
        } else {
          body += text;
        }
      });
      client.on("end", () => {
        // After receiving upstream's FIN, client writes its trailing payload and closes its own write side.
        client.end("CLIENT_AFTER_UPSTREAM_FIN");
      });
      client.on("close", () => resolve(body));
      client.write(`CONNECT ${privateIp}:${serverPort} HTTP/1.1\r\nHost: ${privateIp}:${serverPort}\r\n\r\n`);
    });

    const receivedFromClient = await serverDone;
    expect(serverReply).toBe("SERVER_FIN");
    expect(receivedFromClient).toBe("CLIENT_AFTER_UPSTREAM_FIN");
  });

  it("closes client socket promptly when run is cancelled during pending interactive CONNECT approval", async () => {
    const proxyCa = new EgressCertificateAuthority();
    const fake = createFakeStore(DEFAULT_DEPLOYMENT_EGRESS_POLICY, DEFAULT_DOMAIN_EGRESS_POLICY);
    const { bridge, waitForQuestion } = createFakeBridge();
    const approvals = new EgressApprovalCoordinator(fake.store, bridge, 30);
    const proxy = new SandboxEgressProxy(proxyCa, fake.store, approvals, {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
    });

    const controller = new AbortController();
    const scope = { hostId: "workbench", domainId: "domain-1" };
    const sessionId = "00000000-0000-4000-8000-000000000700";
    const runId = "00000000-0000-4000-8000-000000000701";
    const sessionRef = { providerId: "workbench", sessionId };
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId,
      runId,
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: null,
      language: "en",
      signal: controller.signal,
      interactive: {
        sourceScope: scope,
        sourceSession: sessionRef,
        sourceRunId: runId,
        rootRunId: runId,
        recipient: { session: sessionRef, actor: { id: "00000000-0000-4000-8000-000000000702", domainId: "domain-1" } },
        recipientScope: scope,
        initiatorUserId: "alice",
      },
    }));
    closers.push(bound.close);

    const proxyUrl = new URL(bound.url);
    const closedPromise = new Promise<void>((resolve, reject) => {
      const sock = net.connect({ host: proxyUrl.hostname, port: Number(proxyUrl.port) });
      sock.on("error", () => {});
      sock.on("close", () => resolve());
      sock.write("CONNECT api.example.com:443 HTTP/1.1\r\nHost: api.example.com:443\r\n\r\n");
      setTimeout(() => reject(new Error("Client socket stayed open after run cancellation")), 3000).unref();
    });

    await waitForQuestion(1);
    controller.abort();
    await closedPromise;
  });

  it("returns HTTP 502 instead of resetting the socket if policy lookup throws during CONNECT", async () => {
    const proxyCa = new EgressCertificateAuthority();
    const fake = createFakeStore(DEFAULT_DEPLOYMENT_EGRESS_POLICY, DEFAULT_DOMAIN_EGRESS_POLICY);
    (fake.store as unknown as { getDomainPolicy: () => Promise<DomainEgressPolicy> }).getDomainPolicy = async () => {
      throw new Error("simulated db failure");
    };
    const { bridge } = createFakeBridge();
    const proxy = new SandboxEgressProxy(proxyCa, fake.store, new EgressApprovalCoordinator(fake.store, bridge, 30), {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
    });
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000750",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-502",
      callerName: "policy_error",
      language: "en",
    }));
    closers.push(bound.close);

    const res = await proxyHttpsRequest(bound.url, proxyCa.caCertPem, "GET", "api.example.com", 443, "/");
    expect(res.connectStatus).toBe(502);
    expect(res.body).toContain("Sandbox egress proxy internal error");
  });

  it("handles pipelined TLS ClientHello bytes arriving in CONNECT head under MITM mode", async () => {
    const upstream = await startHttpsUpstream("api.example.com");
    const proxyCa = new EgressCertificateAuthority();
    const fake = createFakeStore(DEFAULT_DEPLOYMENT_EGRESS_POLICY, {
      version: 1,
      defaultAction: "ask",
      rules: [{ domain: "api.example.com", methods: ["GET"], action: "allow" }],
    });
    const { bridge } = createFakeBridge();
    const proxy = new SandboxEgressProxy(proxyCa, fake.store, new EgressApprovalCoordinator(fake.store, bridge, 30), {
      hostResolver: async () => [{ address: "127.0.0.1", family: 4 }],
      allowLoopbackForTests: true,
      upstreamCaForTests: upstream.caPem,
    });
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "data-engine",
      sourceKind: "code_execution",
      sessionId: null,
      runId: "00000000-0000-4000-8000-000000000801",
      actorUserId: "user-1",
      callerKind: "action",
      callerId: "act-pipe",
      callerName: "pipelined_tls",
      language: "en",
    }));
    closers.push(bound.close);

    // Send CONNECT followed immediately in the same TCP write by a TLS ClientHello so it arrives in CONNECT `head`.
    const proxyUrl = new URL(bound.url);
    const responseBody = await new Promise<string>((resolve, reject) => {
      let headerBuf = Buffer.alloc(0);
      let established = false;
      let sentConnect = false;
      const tcp = net.connect({ host: proxyUrl.hostname, port: Number(proxyUrl.port) });
      tcp.on("error", reject);
      const shim = new Duplex({
        read() {},
        write(chunk: Buffer, _enc, cb) {
          if (!sentConnect) {
            sentConnect = true;
            const connectHead = Buffer.from(
              `CONNECT api.example.com:${upstream.port} HTTP/1.1\r\nHost: api.example.com:${upstream.port}\r\n\r\n`,
              "ascii",
            );
            tcp.write(Buffer.concat([connectHead, chunk]), cb);
          } else {
            tcp.write(chunk, cb);
          }
        },
      });
      tcp.on("data", (chunk) => {
        if (!established) {
          headerBuf = Buffer.concat([headerBuf, chunk]);
          const idx = headerBuf.indexOf("\r\n\r\n");
          if (idx >= 0) {
            established = true;
            const rest = headerBuf.subarray(idx + 4);
            if (rest.length > 0) shim.push(rest);
          }
        } else {
          shim.push(chunk);
        }
      });
      tcp.on("end", () => shim.push(null));

      const secure = tls.connect({
        socket: shim as unknown as net.Socket,
        servername: "api.example.com",
        ca: proxyCa.caCertPem,
        rejectUnauthorized: true,
      });
      secure.on("error", reject);
      secure.on("secureConnect", () => {
        secure.write("GET /pipelined HTTP/1.1\r\nHost: api.example.com\r\nConnection: close\r\n\r\n");
      });
      let out = "";
      secure.setEncoding("utf8");
      secure.on("data", (d) => {
        out += d;
      });
      secure.on("end", () => {
        tcp.destroy();
        resolve(out);
      });
    });

    expect(responseBody).toContain("200 OK");
    expect(responseBody).toContain('"/pipelined"');
  });

  it("permanently denies deployment container subnets across HTTP, CONNECT, DNS, and interactive flows while allowing non-container private IPs", async () => {
    const ip4 = (...octets: [number, number, number, number]) => octets.join(".");
    const containerSubnet = `${ip4(172, 18, 0, 0)}/16`;
    const containerDbIp = ip4(172, 18, 0, 2);
    const containerApiIp = ip4(172, 18, 0, 3);
    const siblingPrivateIp = ip4(172, 19, 0, 5);

    const httpUpstream = await startHttpUpstream();
    const httpsUpstream = await startHttpsUpstream(siblingPrivateIp);
    const proxyCa = new EgressCertificateAuthority();
    const { bridge, publishedQuestions } = createFakeBridge();

    // Even with allowPrivateNetworks=true AND explicit allow rules covering the container subnet,
    // exact container IP, method-restricted container IP, and DNS domain, container targets are denied.
    const fake = createFakeStore(
      {
        ...DEFAULT_DEPLOYMENT_EGRESS_POLICY,
        allowPrivateNetworks: true,
        rules: [
          { domain: `${ip4(172, 16, 0, 0)}/12`, action: "allow" },
          { domain: containerSubnet, action: "allow" },
          { domain: containerDbIp, action: "allow" },
          { domain: "internal-db.example.com", action: "allow" },
        ],
      },
      {
        version: 1,
        defaultAction: "ask",
        rules: [
          { domain: `${ip4(172, 16, 0, 0)}/12`, action: "allow" },
          { domain: containerApiIp, methods: ["GET"], action: "allow" },
          { domain: "internal-db.example.com", action: "allow" },
        ],
      },
    );

    const proxy = new SandboxEgressProxy(
      proxyCa,
      fake.store,
      new EgressApprovalCoordinator(fake.store, bridge, 30),
      {
        protectedSubnets: [containerSubnet, "fd00:1234::/64"],
        hostResolver: async (host) => {
          if (host === "internal-db.example.com") {
            return [{ address: containerDbIp, family: 4 }];
          }
          if (host === "mapped-db.example.com") {
            return [{ address: `::ffff:${containerDbIp}`, family: 6 }];
          }
          return [{ address: siblingPrivateIp, family: 4 }];
        },
        ipDialOverrideForTests: (ip) =>
          ip === siblingPrivateIp || ip === containerDbIp || ip === containerApiIp
            ? { address: "127.0.0.1", family: 4 }
            : null,
      },
    );

    const deniedMessages: string[] = [];
    const scope = { hostId: "workbench", domainId: "domain-1" };
    const sessionId = "00000000-0000-4000-8000-000000000901";
    const runId = "00000000-0000-4000-8000-000000000902";
    const sessionRef = { providerId: "workbench", sessionId };
    const bound = await proxy.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId,
      runId,
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: "analyst",
      language: "zh-CN",
      interactive: {
        sourceScope: scope,
        sourceSession: sessionRef,
        sourceRunId: runId,
        rootRunId: runId,
        recipient: { session: sessionRef, actor: { id: "00000000-0000-4000-8000-000000000903", domainId: "domain-1" } },
        recipientScope: scope,
        initiatorUserId: "alice",
      },
      onDenied: (msg) => deniedMessages.push(msg),
    }));
    closers.push(bound.close);

    // 1) Plain HTTP to literal container IP -> 403, audited, never reaches upstream.
    const httpContainer = await proxyHttpRequest(bound.url, "GET", `http://${containerDbIp}:${httpUpstream.port}/health`);
    expect(httpContainer.status).toBe(403);
    expect(httpContainer.body).toContain("永久禁止");

    // 2) HTTPS CONNECT (passthrough) to literal container IP -> 403, audited.
    const connectContainer = await proxyHttpsRequest(bound.url, httpsUpstream.caPem, "GET", containerDbIp, httpsUpstream.port, "/");
    expect(connectContainer.connectStatus).toBe(403);
    expect(connectContainer.body).toContain("永久禁止");

    // 3) HTTPS CONNECT (even with method-restricted allow rule) to container IP -> 403 at CONNECT before TLS MITM.
    const connectMitmContainer = await proxyHttpsRequest(bound.url, proxyCa.caCertPem, "GET", containerApiIp, httpsUpstream.port, "/internal");
    expect(connectMitmContainer.connectStatus).toBe(403);

    // 4) Plain HTTP & CONNECT to DNS hostnames resolving into container subnet (IPv4 and IPv4-mapped IPv6) -> 403.
    const dnsHttpContainer = await proxyHttpRequest(bound.url, "GET", `http://internal-db.example.com:${httpUpstream.port}/query`);
    expect(dnsHttpContainer.status).toBe(403);
    const dnsMappedConnect = await proxyHttpsRequest(bound.url, httpsUpstream.caPem, "GET", "mapped-db.example.com", httpsUpstream.port, "/");
    expect(dnsMappedConnect.connectStatus).toBe(403);

    // 5) Container IP under interactive ask-only policy (no allow rules) must still be denied immediately without prompting.
    const fakeAsk = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: true, defaultAction: "ask", rules: [] },
      { version: 1, defaultAction: "ask", rules: [] },
    );
    const proxyAsk = new SandboxEgressProxy(
      proxyCa,
      fakeAsk.store,
      new EgressApprovalCoordinator(fakeAsk.store, bridge, 30),
      { protectedSubnets: [containerSubnet] },
    );
    const boundAsk = await proxyAsk.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId,
      runId,
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: "analyst",
      language: "en",
      interactive: {
        sourceScope: scope,
        sourceSession: sessionRef,
        sourceRunId: runId,
        rootRunId: runId,
        recipient: { session: sessionRef, actor: { id: "00000000-0000-4000-8000-000000000903", domainId: "domain-1" } },
        recipientScope: scope,
        initiatorUserId: "alice",
      },
    }));
    closers.push(boundAsk.close);
    const askBlocked = await proxyHttpRequest(boundAsk.url, "GET", `http://${containerDbIp}:${httpUpstream.port}/ask`);
    expect(askBlocked.status).toBe(403);
    expect(askBlocked.body).toContain("permanently protected");
    expect(publishedQuestions).toHaveLength(0);
    expect(fakeAsk.records).toHaveLength(1);
    expect(fakeAsk.records[0]).toMatchObject({
      host: containerDbIp,
      decision: "deny",
      decisionSource: "private_network_blocked",
      errorCode: "PROTECTED_NETWORK_BLOCKED",
    });

    // None of the container-subnet requests reached either upstream server.
    expect(httpUpstream.seen).toHaveLength(0);
    expect(httpsUpstream.seen).toHaveLength(0);
    expect(deniedMessages).toHaveLength(5);
    expect(fake.records).toHaveLength(5);
    for (const record of fake.records) {
      expect(record).toMatchObject({
        decision: "deny",
        decisionSource: "private_network_blocked",
        errorCode: "PROTECTED_NETWORK_BLOCKED",
        statusCode: 403,
      });
    }

    // 6) Non-container private IP in the same 172.16.0.0/12 private block still succeeds over both HTTP and CONNECT.
    const siblingHttp = await proxyHttpRequest(bound.url, "GET", `http://${siblingPrivateIp}:${httpUpstream.port}/ok`);
    expect(siblingHttp.status).toBe(200);
    const siblingHttps = await proxyHttpsRequest(bound.url, httpsUpstream.caPem, "GET", siblingPrivateIp, httpsUpstream.port, "/ok");
    expect(siblingHttps.connectStatus).toBe(200);
    expect(siblingHttps.status).toBe(200);
    expect(fake.records).toHaveLength(7);
    expect(fake.records[5]).toMatchObject({ host: siblingPrivateIp, decision: "allow", method: "GET", statusCode: 200 });
    expect(fake.records[6]).toMatchObject({ host: siblingPrivateIp, decision: "allow", method: "CONNECT", statusCode: null });

    // 7) Cancelling a run while DNS lookup is in flight still audits permanent container-subnet denials.
    const fakeCancel = createFakeStore(
      { ...DEFAULT_DEPLOYMENT_EGRESS_POLICY, allowPrivateNetworks: true },
      DEFAULT_DOMAIN_EGRESS_POLICY,
    );
    let releaseDns: (() => void) | null = null;
    const dnsStarted = new Promise<void>((resolve) => {
      releaseDns = resolve;
    });
    let resolveDnsPromise!: (addrs: readonly { address: string; family: 4 }[]) => void;
    const proxyCancel = new SandboxEgressProxy(
      proxyCa,
      fakeCancel.store,
      new EgressApprovalCoordinator(fakeCancel.store, bridge, 30),
      {
        protectedSubnets: [containerSubnet],
        hostResolver: () => {
          releaseDns?.();
          return new Promise((resolve) => {
            resolveDnsPromise = resolve;
          });
        },
      },
    );
    const abortController = new AbortController();
    const boundCancel = await proxyCancel.bindLoopback(() => ({
      domainId: "domain-1",
      hostId: "workbench",
      sourceKind: "agent_session",
      sessionId,
      runId,
      actorUserId: "alice",
      callerKind: "agent",
      callerId: "agent-1",
      callerName: "analyst",
      language: "en",
      signal: abortController.signal,
    }));
    closers.push(boundCancel.close);

    const cancelReq = proxyHttpRequest(boundCancel.url, "GET", `http://slow-container.example.com:${httpUpstream.port}/ping`).catch(
      () => null,
    );
    await dnsStarted;
    abortController.abort();
    resolveDnsPromise([{ address: containerDbIp, family: 4 }]);
    await cancelReq;
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(fakeCancel.records).toHaveLength(1);
    expect(fakeCancel.records[0]).toMatchObject({
      host: "slow-container.example.com",
      decision: "deny",
      decisionSource: "private_network_blocked",
      errorCode: "PROTECTED_NETWORK_BLOCKED",
    });
  });
});

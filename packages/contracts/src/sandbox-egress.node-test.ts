import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_DEPLOYMENT_EGRESS_POLICY,
  classifyIpAddress,
  deploymentEgressPolicySchema,
  domainEgressPolicySchema,
  evaluateEgressPolicy,
  isIpInCidr,
  normalizeEgressDomainPattern,
  normalizeEgressHost,
  normalizeIpCidr,
  parseDeploymentEgressPolicy,
  requiresEgressHttpMethodInspection,
} from "./sandbox-egress";

test("normalizes valid domains, IPs, and CIDRs while rejecting wildcards, blocked ranges, and malformed targets", () => {
  assert.equal(normalizeEgressDomainPattern(" API.Example.COM "), "api.example.com");
  assert.equal(normalizeEgressDomainPattern("Example.org"), "example.org");
  assert.equal(normalizeEgressDomainPattern("api.0xbeef"), "api.0xbeef");
  assert.equal(normalizeEgressDomainPattern(" 10.20.30.40 "), "10.20.30.40");
  assert.equal(normalizeEgressDomainPattern("10.20.30.40/32"), "10.20.30.40");
  assert.equal(normalizeEgressDomainPattern("10.20.30.0/24"), "10.20.30.0/24");
  assert.equal(normalizeEgressDomainPattern("10.0.0.0/8"), "10.0.0.0/8");
  assert.equal(normalizeEgressDomainPattern("172.16.0.0/12"), "172.16.0.0/12");
  assert.equal(normalizeEgressDomainPattern("192.168.1.0/24"), "192.168.1.0/24");
  assert.equal(normalizeEgressDomainPattern("192.0.2.1"), "192.0.2.1");
  assert.equal(normalizeEgressDomainPattern("FD00:0001::0010"), "fd00:1::10");
  assert.equal(normalizeEgressDomainPattern("FD00:0001::0010/128"), "fd00:1::10");
  assert.equal(normalizeEgressDomainPattern("FD00:0001::/64"), "fd00:1::/64");
  assert.equal(normalizeEgressHost("[FD00:0001::0010]"), "fd00:1::10");
  assert.equal(normalizeEgressHost("10.20.30.40"), "10.20.30.40");
  assert.equal(normalizeEgressHost("[::ffff:10.20.30.40]"), null);

  for (const invalid of [
    "",
    "*",
    "*.example.com",
    "*.com",
    "localhost",
    "sub.localhost",
    "postgres",
    "data-engine",
    "127.0.0.1",
    "127.0.0.0/8",
    "169.254.169.254",
    "169.254.0.0/16",
    "100.100.100.200",
    "100.100.100.200/32",
    "0.0.0.0",
    "0.0.0.0/0",
    "0.0.0.0/8",
    "224.0.0.1",
    "224.0.0.0/4",
    "::1",
    "::1/128",
    "::/0",
    "fe80::1",
    "fe80::/10",
    "ff00::/8",
    "fd00:ec2::254",
    "fd00:ec2::254/128",
    "::ffff:10.20.30.40",
    "10.20.30.40/24",
    "10.20.30.0/0",
    "10.20.30.0/33",
    "10.20.30.0/08",
    "010.20.30.40",
    "0xC0.0x00.0x02.0x01",
    "0x7f.0.0.1",
    "10.0x01",
    "10.20.30.999",
    "10.1",
    "fd00:1::1/64",
    "fd00:1::/0",
    "fd00:1::/129",
    "https://api.example.com",
    "api.example.com:443",
    "api.example.com/repos",
    "foo.*.example.com",
    ".example.com",
    "example.com.",
  ]) {
    assert.throws(() => normalizeEgressDomainPattern(invalid), `Expected '${invalid}' to be rejected`);
  }
});

test("classifies IPv4 and IPv6 addresses consistently across public, private, and always-blocked ranges", () => {
  assert.equal(classifyIpAddress("198.51.100.34"), "public");
  assert.equal(classifyIpAddress("10.20.30.40"), "private");
  assert.equal(classifyIpAddress("172.16.5.10"), "private");
  assert.equal(classifyIpAddress("192.168.1.1"), "private");
  assert.equal(classifyIpAddress("100.64.0.1"), "private");
  assert.equal(classifyIpAddress("fd12:3456::1"), "private");
  assert.equal(classifyIpAddress("127.0.0.1"), "always_blocked");
  assert.equal(classifyIpAddress("169.254.169.254"), "always_blocked");
  assert.equal(classifyIpAddress("100.100.100.200"), "always_blocked");
  assert.equal(classifyIpAddress("fd00:ec2::254"), "always_blocked");
  assert.equal(classifyIpAddress("fd00:0ec2:0:0:0:0:0:0254"), "always_blocked");
  assert.equal(classifyIpAddress("::1"), "always_blocked");
  assert.equal(classifyIpAddress("::ffff:127.0.0.1"), "always_blocked");
  assert.equal(classifyIpAddress("fe80::1"), "always_blocked");
});

test("parseDeploymentEgressPolicy returns factory defaults when unset and fails closed on invalid input", () => {
  assert.deepEqual(parseDeploymentEgressPolicy(undefined), DEFAULT_DEPLOYMENT_EGRESS_POLICY);
  assert.deepEqual(parseDeploymentEgressPolicy("   "), DEFAULT_DEPLOYMENT_EGRESS_POLICY);
  assert.equal(DEFAULT_DEPLOYMENT_EGRESS_POLICY.enabled, true);
  assert.equal(DEFAULT_DEPLOYMENT_EGRESS_POLICY.locked, false);
  assert.equal(DEFAULT_DEPLOYMENT_EGRESS_POLICY.defaultAction, "ask");
  assert.equal(DEFAULT_DEPLOYMENT_EGRESS_POLICY.allowPrivateNetworks, false);
  assert.equal(DEFAULT_DEPLOYMENT_EGRESS_POLICY.retentionDays, 30);

  assert.throws(() => parseDeploymentEgressPolicy("{not-json"), /Invalid SANDBOX_EGRESS_POLICY JSON/);
  assert.throws(() => parseDeploymentEgressPolicy('{"enabled":"yes"}'), /Invalid SANDBOX_EGRESS_POLICY configuration/);
  assert.throws(() => parseDeploymentEgressPolicy('{"rules":[{"domain":"postgres","action":"allow"}]}'));
  assert.throws(() => parseDeploymentEgressPolicy('{"rules":[{"domain":"*.example.com","action":"allow"}]}'));
  assert.throws(() => parseDeploymentEgressPolicy('{"rules":[{"domain":"169.254.0.0/16","action":"allow"}]}'));
  assert.throws(() => parseDeploymentEgressPolicy('{"rules":[{"domain":"10.20.30.40/24","action":"allow"}]}'));
});

test("deployment master switch disabled denies everything", () => {
  const dep = deploymentEgressPolicySchema.parse({
    enabled: false,
    rules: [{ domain: "example.com", action: "allow" }],
  });
  const dom = domainEgressPolicySchema.parse({
    rules: [{ domain: "api.example.com", action: "allow" }],
  });
  assert.deepEqual(evaluateEgressPolicy(dep, dom, { host: "api.example.com", method: "GET" }), {
    action: "deny",
    source: "deployment_disabled",
    matchedRule: null,
  });
});

test("bare domain covers itself and all subdomains without matching sibling domains", () => {
  const dep = deploymentEgressPolicySchema.parse({
    rules: [{ domain: "example.com", action: "deny" }],
  });
  const dom = domainEgressPolicySchema.parse({
    rules: [{ domain: "api.example.com", action: "allow" }],
  });

  assert.equal(evaluateEgressPolicy(dep, dom, { host: "example.com", method: "GET" }).action, "deny");
  const child = evaluateEgressPolicy(dep, dom, { host: "api.example.com", method: "GET" });
  assert.equal(child.action, "deny");
  assert.equal(child.source, "deployment_rule");
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "a.b.example.com", method: "GET" }).action, "deny");

  assert.equal(evaluateEgressPolicy(dep, dom, { host: "example.org", method: "GET" }).action, "ask");
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "notexample.com", method: "GET" }).action, "ask");
});

test("IP and CIDR rules match by longest prefix within a layer and take stricter action across layers", () => {
  const dep = deploymentEgressPolicySchema.parse({
    allowPrivateNetworks: true,
    rules: [
      { domain: "10.20.0.0/16", action: "allow" },
      { domain: "10.20.30.99", action: "deny" },
    ],
  });
  const dom = domainEgressPolicySchema.parse({
    rules: [
      { domain: "10.0.0.0/8", action: "deny" },
      { domain: "10.20.30.0/24", action: "allow" },
      { domain: "10.20.30.40", methods: ["POST"], action: "ask" },
      { domain: "10.20.30.99", action: "allow" },
      { domain: "fd00:1::/64", action: "allow" },
      { domain: "fd00:1::10", action: "deny" },
    ],
  });

  // 10.20.30.41 matches dep 10.20.0.0/16 (allow) and dom 10.20.30.0/24 (allow, more specific than 10.0.0.0/8).
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "10.20.30.41", method: "GET" }).action, "allow");
  // 10.20.31.1 matches dep 10.20.0.0/16 (allow) but dom 10.0.0.0/8 (deny) -> stricter wins.
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "10.20.31.1", method: "GET" }).action, "deny");
  // 10.20.30.40 exact IP rule [POST] -> ask beats 10.20.30.0/24 -> allow.
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "10.20.30.40", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "10.20.30.40", method: "POST" }).action, "ask");
  // Deployment deny on 10.20.30.99 cannot be relaxed by domain allow.
  const depDeny = evaluateEgressPolicy(dep, dom, { host: "10.20.30.99", method: "GET" });
  assert.equal(depDeny.action, "deny");
  assert.equal(depDeny.source, "deployment_rule");
  // IPv6 CIDR vs exact IP specificity.
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "[fd00:1::20]", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "fd00:1::10", method: "GET" }).action, "deny");
  // IP rules never match domain names and domain rules never match IP literals.
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "example.com", method: "GET" }).action, "ask");
});

test("two-layer merge takes stricter of deployment conclusion and domain conclusion", () => {
  const dep = deploymentEgressPolicySchema.parse({
    enabled: true,
    locked: false,
    defaultAction: "ask",
    rules: [
      { domain: "feedback.example.com", methods: ["POST"], action: "ask" },
      { domain: "approved.example.com", action: "allow" },
    ],
  });
  const domFollow = domainEgressPolicySchema.parse({
    defaultAction: null,
    rules: [
      { domain: "api.github.com", methods: ["GET", "POST"], action: "allow" },
      { domain: "feedback.example.com", action: "allow" },
      { domain: "approved.example.com", methods: ["DELETE"], action: "deny" },
    ],
  });

  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "api.github.com", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "api.github.com", method: "DELETE" }).action, "ask");

  const feedback = evaluateEgressPolicy(dep, domFollow, { host: "feedback.example.com", method: "POST" });
  assert.equal(feedback.action, "ask");
  assert.equal(feedback.source, "deployment_rule");

  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "approved.example.com", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "sub.approved.example.com", method: "GET" }).action, "allow");
  const tightened = evaluateEgressPolicy(dep, domFollow, { host: "approved.example.com", method: "DELETE" });
  assert.equal(tightened.action, "deny");
  assert.equal(tightened.source, "domain_rule");

  const domDenyDefault = domainEgressPolicySchema.parse({
    defaultAction: "deny",
    rules: [],
  });
  const tightenedByDefault = evaluateEgressPolicy(dep, domDenyDefault, { host: "approved.example.com", method: "GET" });
  assert.equal(tightenedByDefault.action, "deny");
  assert.equal(tightenedByDefault.source, "default_policy");
});

test("unlocked deployment delegates unlisted domains to domain defaultAction; locked enforces deployment default", () => {
  const unlockedDeny = deploymentEgressPolicySchema.parse({
    enabled: true,
    locked: false,
    defaultAction: "deny",
    rules: [],
  });
  const domAsk = domainEgressPolicySchema.parse({
    defaultAction: "ask",
    rules: [],
  });
  assert.equal(evaluateEgressPolicy(unlockedDeny, domAsk, { host: "other.example.org", method: "GET" }).action, "ask");
  assert.equal(
    evaluateEgressPolicy(unlockedDeny, domainEgressPolicySchema.parse({}), { host: "other.example.org", method: "GET" }).action,
    "deny",
  );

  const lockedDeny = deploymentEgressPolicySchema.parse({
    enabled: true,
    locked: true,
    defaultAction: "deny",
    rules: [{ domain: "example.com", action: "allow" }],
  });
  const domCustom = domainEgressPolicySchema.parse({
    defaultAction: null,
    rules: [
      { domain: "other.example.org", action: "allow" },
      { domain: "api.example.com", methods: ["DELETE"], action: "deny" },
    ],
  });
  const denied = evaluateEgressPolicy(lockedDeny, domCustom, { host: "other.example.org", method: "GET" });
  assert.equal(denied.action, "deny");
  assert.equal(denied.source, "deployment_locked_default");
  assert.equal(evaluateEgressPolicy(lockedDeny, domCustom, { host: "api.example.com", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(lockedDeny, domCustom, { host: "api.example.com", method: "DELETE" }).action, "deny");
});

test("single-layer specificity: more specific domain wins, method-specific > all-methods, stricter wins ties", () => {
  const dom = domainEgressPolicySchema.parse({
    rules: [
      { domain: "example.com", action: "deny" },
      { domain: "api.example.com", action: "ask" },
      { domain: "v1.api.example.com", action: "allow" },
      { domain: "v1.api.example.com", methods: ["POST"], action: "ask" },
      { domain: "tie.example.com", action: "allow" },
      { domain: "tie.example.com", action: "deny" },
    ],
  });
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "example.com", method: "GET" }).action, "deny");
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "other.example.com", method: "GET" }).action, "deny");
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "api.example.com", method: "GET" }).action, "ask");
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "v2.api.example.com", method: "GET" }).action, "ask");
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "v1.api.example.com", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "sub.v1.api.example.com", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "v1.api.example.com", method: "POST" }).action, "ask");
  assert.equal(evaluateEgressPolicy(DEFAULT_DEPLOYMENT_EGRESS_POLICY, dom, { host: "tie.example.com", method: "GET" }).action, "deny");
});

test("requiresEgressHttpMethodInspection terminates TLS only when effective policy depends on HTTP method", () => {
  const dep = deploymentEgressPolicySchema.parse({
    allowPrivateNetworks: true,
    rules: [
      { domain: "corp.example.com", action: "allow" },
      { domain: "blocked.example.com", action: "deny" },
    ],
  });
  const dom = domainEgressPolicySchema.parse({
    rules: [
      { domain: "10.20.30.40", action: "allow" },
      { domain: "10.20.30.40", methods: ["GET"], action: "allow" },
      { domain: "10.20.30.41", methods: ["GET"], action: "allow" },
      { domain: "10.0.0.0/8", methods: ["GET"], action: "allow" },
      { domain: "api.corp.example.com", methods: ["DELETE"], action: "deny" },
      { domain: "sub.blocked.example.com", methods: ["GET"], action: "allow" },
    ],
  });

  // No method restriction on unlisted host or host-wide allow -> passthrough (no TLS MITM).
  assert.equal(requiresEgressHttpMethodInspection(dep, dom, "unlisted.example.org"), false);
  assert.equal(requiresEgressHttpMethodInspection(dep, dom, "www.corp.example.com"), false);
  // Redundant method-specific rule with identical action (10.20.30.40 allow + [GET] allow) -> passthrough!
  assert.equal(requiresEgressHttpMethodInspection(dep, dom, "10.20.30.40"), false);
  // Unconditional deployment deny shadows domain method rule -> reject at CONNECT, no TLS MITM!
  assert.equal(requiresEgressHttpMethodInspection(dep, dom, "sub.blocked.example.com"), false);
  // Method-scoped allow or deny actually changes outcome by method -> requires TLS MITM!
  assert.equal(requiresEgressHttpMethodInspection(dep, dom, "10.20.30.41"), true);
  assert.equal(requiresEgressHttpMethodInspection(dep, dom, "10.20.31.5"), true);
  assert.equal(requiresEgressHttpMethodInspection(dep, dom, "api.corp.example.com"), true);
  // Disabled deployment never terminates TLS.
  assert.equal(requiresEgressHttpMethodInspection({ ...dep, enabled: false }, dom, "api.corp.example.com"), false);
});

test("normalizeIpCidr and isIpInCidr handle IPv4, IPv6, zone suffixes, and IPv4-mapped IPv6 consistently", () => {
  assert.equal(normalizeIpCidr("198.51.100.42/24"), "198.51.100.0/24");
  assert.equal(normalizeIpCidr("203.0.113.17/25"), "203.0.113.0/25");
  assert.equal(normalizeIpCidr("192.0.2.10"), "192.0.2.10/32");
  assert.equal(normalizeIpCidr("192.0.2.10/32"), "192.0.2.10/32");
  assert.equal(normalizeIpCidr("2001:0DB8:0001::0004/64"), "2001:db8:1::/64");
  assert.equal(normalizeIpCidr("2001:db8:1::4"), "2001:db8:1::4/128");
  assert.equal(normalizeIpCidr("0.0.0.0/0"), null);
  assert.equal(normalizeIpCidr("::/0"), null);
  assert.equal(normalizeIpCidr("198.51.100.0/0"), null);
  assert.equal(normalizeIpCidr("198.51.100.0/33"), null);
  assert.equal(normalizeIpCidr("198.51.100.0/08"), null);
  assert.equal(normalizeIpCidr("::ffff:198.51.100.4/112"), null);
  assert.equal(normalizeIpCidr("not-a-cidr"), null);

  assert.equal(isIpInCidr("198.51.100.1", "198.51.100.0/24"), true);
  assert.equal(isIpInCidr("198.51.100.254", "198.51.100.42/24"), true);
  assert.equal(isIpInCidr("203.0.113.2", "198.51.100.0/24"), false);
  assert.equal(isIpInCidr("::ffff:198.51.100.2", "198.51.100.0/24"), true);
  assert.equal(isIpInCidr("::ffff:203.0.113.2", "198.51.100.0/24"), false);
  assert.equal(isIpInCidr("2001:db8:1::2", "2001:db8:1::/64"), true);
  assert.equal(isIpInCidr("2001:db8:1::2%eth0", "2001:db8:1::/64"), true);
  assert.equal(isIpInCidr("2001:db8:2::2", "2001:db8:1::/64"), false);
  assert.equal(isIpInCidr("198.51.100.2", "2001:db8:1::/64"), false);
  assert.equal(isIpInCidr("2001:db8:1::2", "198.51.100.0/24"), false);
});

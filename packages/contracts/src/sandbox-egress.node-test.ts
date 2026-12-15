import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_DEPLOYMENT_EGRESS_POLICY,
  deploymentEgressPolicySchema,
  domainEgressPolicySchema,
  evaluateEgressPolicy,
  normalizeEgressDomainPattern,
  parseDeploymentEgressPolicy,
} from "./sandbox-egress";

test("normalizes valid domains and rejects wildcards, IP literals, and unsafe targets", () => {
  assert.equal(normalizeEgressDomainPattern(" API.Example.COM "), "api.example.com");
  assert.equal(normalizeEgressDomainPattern("Example.org"), "example.org");

  for (const invalid of [
    "",
    "*",
    "*.example.com",
    "*.com",
    "localhost",
    "postgres",
    "data-engine",
    "127.0.0.1",
    "192.0.2.1",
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

  // Deployment deny on parent example.com blocks both apex and child api.example.com even if domain allows child.
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "example.com", method: "GET" }).action, "deny");
  const child = evaluateEgressPolicy(dep, dom, { host: "api.example.com", method: "GET" });
  assert.equal(child.action, "deny");
  assert.equal(child.source, "deployment_rule");
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "a.b.example.com", method: "GET" }).action, "deny");

  // Sibling TLD or suffix-colliding domain is NOT covered by example.com.
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "example.org", method: "GET" }).action, "ask");
  assert.equal(evaluateEgressPolicy(dep, dom, { host: "notexample.com", method: "GET" }).action, "ask");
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

  // Unlisted in deployment (unlocked) -> domain allow takes effect; unmatched method falls back to deployment default ask.
  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "api.github.com", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "api.github.com", method: "DELETE" }).action, "ask");

  // Explicit deployment ask cannot be relaxed to allow by domain.
  const feedback = evaluateEgressPolicy(dep, domFollow, { host: "feedback.example.com", method: "POST" });
  assert.equal(feedback.action, "ask");
  assert.equal(feedback.source, "deployment_rule");

  // Explicit deployment allow remains allowed when domain follows deployment (defaultAction: null),
  // while domain can still tighten specific methods.
  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "approved.example.com", method: "GET" }).action, "allow");
  assert.equal(evaluateEgressPolicy(dep, domFollow, { host: "sub.approved.example.com", method: "GET" }).action, "allow");
  const tightened = evaluateEgressPolicy(dep, domFollow, { host: "approved.example.com", method: "DELETE" });
  assert.equal(tightened.action, "deny");
  assert.equal(tightened.source, "domain_rule");

  // Domain explicit defaultAction="deny" tightens even deployment-allowed domains unless domain also lists them.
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
  // Unlocked unlisted domain delegates to domain conclusion (ask).
  assert.equal(evaluateEgressPolicy(unlockedDeny, domAsk, { host: "other.example.org", method: "GET" }).action, "ask");
  // When domain follows deployment (defaultAction: null), deployment default (deny) applies.
  assert.equal(
    evaluateEgressPolicy(unlockedDeny, domainEgressPolicySchema.parse({}), { host: "other.example.org", method: "GET" }).action,
    "deny",
  );

  // Locked deployment prevents domain from widening unlisted domains, while still allowing domain tightening.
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

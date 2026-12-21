import assert from "node:assert/strict";
import test from "node:test";
import { agentOpenAddress, platformEventSchema } from "./platform-identity";

test("an agent opens its own conversation on the agent platform and its application's page elsewhere", () => {
  assert.equal(
    agentOpenAddress({ id: "agent/one", applicationId: "agents" }, undefined),
    "/agents/chat?agentId=agent%2Fone",
  );

  const application = {
    id: "app-builder",
    kind: "native" as const,
    entry: { path: "/app-builder", home: "/app-builder" },
  };
  assert.equal(
    agentOpenAddress({ id: "builder-agent", applicationId: "app-builder" }, application),
    "/app-builder",
  );
});

test("member.removed requires the domain, user and membership instance", () => {
  const event = { sequence: "7", type: "member.removed", domainId: "domain-a", userId: "alice", membershipId: "M1", membershipSeq: 42,
    occurredAt: "2026-12-18T00:00:00Z" };
  assert.deepEqual(platformEventSchema.parse(event), event);
  assert.equal(platformEventSchema.safeParse({ ...event, domainId: "" }).success, false);
  assert.equal(platformEventSchema.safeParse({ ...event, userId: "" }).success, false);
  assert.equal(platformEventSchema.safeParse({ ...event, membershipSeq: 0 }).success, false);
  assert.equal(platformEventSchema.safeParse({ ...event, membershipSeq: undefined }).success, true);
  assert.equal(platformEventSchema.safeParse({ ...event, membershipId: "" }).success, false);
  assert.equal(platformEventSchema.safeParse({ ...event, membershipId: undefined }).success, false);
});

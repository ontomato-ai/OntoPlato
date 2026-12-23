import assert from "node:assert/strict";
import test from "node:test";
import { agentOpenAddress } from "./platform-identity";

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

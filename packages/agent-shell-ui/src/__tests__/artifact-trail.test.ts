import { expect, it } from "vitest";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { artifactTargetOf, openArtifactForReference } from "../artifact-trail";

const parentRunId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const childRunId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

function delegatedArtifact(): RuntimeArtifact {
  return {
    id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    sessionId: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    runId: childRunId,
    toolCallId: null,
    path: "outputs/agents/child/result.dataset.json",
    sha256: "a".repeat(64),
    size: 128,
    mediaType: "application/json",
    createdAt: "2026-12-02T00:00:00.000Z",
    seq: 0,
  };
}

it("uses the message's parent run, not the delegated artifact's source run, as the sidebar target", () => {
  const open = openArtifactForReference({
    artifact: delegatedArtifact(),
    referenceRunId: parentRunId,
    title: "Result data",
  });

  expect(artifactTargetOf(open)).toEqual({
    sessionId: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    runId: parentRunId,
    path: "outputs/agents/child/result.dataset.json",
    title: "Result data",
  });
});

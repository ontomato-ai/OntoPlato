import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeEach, expect, it, vi } from "vitest";
import { platformSkillRef, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { overrideContentPaths } from "../../../content/layout";
import { APP_BUILDER_SKILL } from "../../app-builder/definition";
const root = fs.mkdtempSync(path.join(os.tmpdir(), "authoring-"));
overrideContentPaths({ runtimeRoot: root, prompts: [], skillsRoot: root, knowledgeRoot: process.cwd(), runtimeResources: [] });
const { adoptAuthoringCallbackDefinition, adoptAuthoringDefinition, executeAuthoring } = await import("../authoring");
afterAll(() => fs.rmSync(root, { recursive: true, force: true }));

const mocks = vi.hoisted(() => ({
  ownedRun: vi.fn(),
  post: vi.fn(),
  restore: vi.fn(),
  execCreds: vi.fn(),
}));

vi.mock("../execution", () => ({ ownedRun: mocks.ownedRun, agentExecutionCredentials: mocks.execCreds }));
vi.mock("../../agent-host/caller", () => ({ restoreAgentCaller: mocks.restore }));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://ontology.test" } } }));
vi.mock("../../../config/environment", () => ({ environment: { agentRuntime: () => ({ queryServiceToken: "workbench" }) } }));
vi.mock("../../../utils/backend-client", () => ({ backendPost: mocks.post, buildBackendHeaders: () => ({}) }));

const owner = { domainId: "domain", userId: "initiator" };
const credentials = { token: "initiator-token" };
const runId = "11111111-1111-4111-8111-111111111111";
const sessionId = "22222222-2222-4222-8222-222222222222";
const input = { executionId: "33333333-3333-4333-8333-333333333333" };
const otherSkill = { namespace: { kind: "provider" as const, provider: "workbench" }, name: "assistant-report" };
const capabilitySkill = platformSkillRef("ontoplato-capability-builder");

function loaded(skill: RuntimeSkillRef = APP_BUILDER_SKILL, createdAt = new Date()) {
  mocks.ownedRun.mockResolvedValue({
    turn: { session_id: sessionId, admitted: true, settled: false, created_at: createdAt, class_names: [] },
    run: {
      sessionId,
      status: "running",
      executionUserId: null,
      channel: {
        agent: { providerId: "workbench", agentId: "agent" },
        actor: { id: runId, domainId: owner.domainId },
        authority: { executionKind: "live" },
      },
      resolvedSkills: [{ skill, digest: "a".repeat(64) }],
    },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.post.mockResolvedValue({ text: '{"result":"tested"}' });
  mocks.restore.mockResolvedValue({ owner, credentials });
  mocks.execCreds.mockResolvedValue(credentials);
});

it("keeps authoring evidence reads available to the App Builder skill", async () => {
  loaded(otherSkill);
  await expect(executeAuthoring(owner, credentials, runId, "action", "read-test", input))
    .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
  expect(mocks.post).not.toHaveBeenCalled();

  loaded();
  await expect(executeAuthoring(owner, credentials, runId, "action", "read-test", input)).resolves.toEqual({ result: "tested" });
  expect(mocks.post).toHaveBeenCalledOnce();
  expect(mocks.post.mock.calls[0][1]).toBe("http://ontology.test/ontology/ai/generation/platform/action/read-test");
  expect(mocks.post.mock.calls[0][2]).toMatchObject({
    run: expect.objectContaining({ hostId: "workbench", sessionId, runId, domainId: owner.domainId, ownerId: owner.userId }),
    input,
  });
});

it("keeps active adoption available to the App Builder skill", async () => {
  const definition = { name: "Current authored definition" };
  loaded(otherSkill);
  await expect(adoptAuthoringCallbackDefinition(owner, credentials, runId, "action", definition))
    .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
  expect(mocks.post).not.toHaveBeenCalled();

  loaded();
  const accepted = { definition, executionId: input.executionId, digest: "b".repeat(64) };
  mocks.post.mockResolvedValue({ text: JSON.stringify(accepted) });
  await expect(adoptAuthoringCallbackDefinition(owner, credentials, runId, "action", definition)).resolves.toEqual(accepted);
});

it.each(["action", "metric-view"] as const)("allows the platform Capability Builder to author and adopt a %s", async kind => {
  loaded(capabilitySkill);
  for (const operation of ["context", "test", "read-test"] as const) {
    await expect(executeAuthoring(owner, credentials, runId, kind, operation, input))
      .resolves.toEqual({ result: "tested" });
    expect(mocks.post).toHaveBeenLastCalledWith(
      "ontology-authoring", `http://ontology.test/ontology/ai/generation/platform/${kind}/${operation}`,
      expect.objectContaining({ input }), expect.any(Object),
    );
  }

  const definition = { name: "Authored definition" };
  const accepted = { definition, executionId: input.executionId, digest: "b".repeat(64) };
  mocks.post.mockResolvedValue({ text: JSON.stringify(accepted) });
  await expect(adoptAuthoringCallbackDefinition(owner, credentials, runId, kind, definition)).resolves.toEqual(accepted);
  await expect(adoptAuthoringDefinition(owner, credentials, { sessionId, runId, kind, definition })).resolves.toEqual(accepted);
  expect(mocks.post).toHaveBeenLastCalledWith(
    "ontology-authoring", `http://ontology.test/ontology/ai/generation/platform/${kind}/adopt`,
    expect.objectContaining({ input: { definition } }), expect.any(Object),
  );
});

it.each([otherSkill, {
  namespace: { kind: "domain" as const, domainId: owner.domainId },
  name: capabilitySkill.name,
}])("rejects authoring with only $namespace.kind/$name resolved", async skill => {
  loaded(skill);
  const definition = { name: "Authored definition" };
  const forbidden = { status: 403, code: "FORBIDDEN" };
  await expect(executeAuthoring(owner, credentials, runId, "metric-view", "context", {})).rejects.toMatchObject(forbidden);
  await expect(adoptAuthoringCallbackDefinition(owner, credentials, runId, "metric-view", definition)).rejects.toMatchObject(forbidden);
  await expect(adoptAuthoringDefinition(owner, credentials, { sessionId, runId, kind: "action", definition }))
    .rejects.toMatchObject(forbidden);
  expect(mocks.post).not.toHaveBeenCalled();
});

it("keeps authoring operations alive past 10 minutes while the run is still running and omits expiresAt", async () => {
  loaded(APP_BUILDER_SKILL, new Date(Date.now() - 20 * 60_000));
  mocks.post.mockResolvedValueOnce({ text: '{"ontology":{},"knowledge":{},"helpers":{"markdown":""}}' });
  await expect(executeAuthoring(owner, credentials, runId, "action", "context", {})).resolves.toEqual({
    ontology: {}, knowledge: {}, helpers: { markdown: "" },
  });
  const sentRun = mocks.post.mock.calls[0][2].run;
  expect(sentRun).not.toHaveProperty("expiresAt");
  expect(sentRun).toMatchObject({ hostId: "workbench", sessionId, runId, target: { kind: "live" } });
});

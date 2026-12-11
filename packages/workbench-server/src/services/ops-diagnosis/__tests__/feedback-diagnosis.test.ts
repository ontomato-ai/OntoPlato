import { beforeEach, expect, it, vi } from "vitest";
import { AGENT_DEFINITION, AGENT_SESSION, DIAGNOSE_FEEDBACK, FEEDBACK_RECORD } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { HttpError } from "../../../utils/errors";
import { assistantStore } from "../../assistant/store";
import { panelServerOperation, type PanelOperationHost, type PanelWriteServerOperation } from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";

const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  selectFeedbackRows: vi.fn(),
  resolveDiagnosisEvidence: vi.fn(),
  requirePanelEntry: vi.fn(),
  createPanelAgentSession: vi.fn(),
  sendSessionMessage: vi.fn(),
}));

vi.mock("../../../identity/management", () => ({ assertManagement: mocks.assertManagement }));
vi.mock("../../admin/feedback-store", async importOriginal => ({
  ...await importOriginal<typeof import("../../admin/feedback-store")>(),
  selectFeedbackRows: mocks.selectFeedbackRows,
}));
vi.mock("../evidence", async importOriginal => ({
  ...await importOriginal<typeof import("../evidence")>(),
  resolveDiagnosisEvidence: mocks.resolveDiagnosisEvidence,
}));
vi.mock("../../product-panels/application-use", async importOriginal => ({
  ...await importOriginal<typeof import("../../product-panels/application-use")>(),
  requirePanelEntry: mocks.requirePanelEntry,
}));
vi.mock("../../assistant/definition-operation-owner", async importOriginal => ({
  ...await importOriginal<typeof import("../../assistant/definition-operation-owner")>(),
  createPanelAgentSession: mocks.createPanelAgentSession,
}));
vi.mock("../../assistant/session-operation-owner", async importOriginal => ({
  ...await importOriginal<typeof import("../../assistant/session-operation-owner")>(),
  sendSessionMessage: mocks.sendSessionMessage,
}));

const feedbackId = "0b8c1d1e-58c6-4c0e-9c55-0c7f7a2b1e01";
const ratedSessionId = "6a1f0e3c-2d4b-4b8e-a1c9-5e7d9f0b2c3d";
const ratedRunId = "9e2d4c6b-8a0f-4e1d-b3c5-7f9a1b2d4e6f";
const diagnosisSessionId = "3c5e7a9b-1d2f-4a6c-8e0b-2d4f6a8c0e1a";
const intentId = "5d7f9b1c-3e5a-4c7e-9a1b-3d5f7b9c1e3a";
const doctor = { id: "doctor", domain_id: "domain-a", owner_id: null, enabled: true } as NonNullable<Awaited<ReturnType<typeof assistantStore.opsDiagnosis>>>;
const target = { kind: "object" as const, objectType: FEEDBACK_RECORD, primaryKey: feedbackId };
const diagnose = () => panelServerOperation(DIAGNOSE_FEEDBACK) as Extract<PanelWriteServerOperation, { targetType: string }>;

function makeHost(): PanelOperationHost {
  const actor = { owner: { domainId: "domain-a", userId: "reviewer" }, credentials: { token: "tok", locale: "en" } };
  return { initiator: actor, executor: actor, locale: "en", requestWorkbench: vi.fn(), request: vi.fn() };
}

beforeEach(() => {
  vi.restoreAllMocks();
  for (const mock of Object.values(mocks)) mock.mockReset();
  mocks.selectFeedbackRows.mockResolvedValue({
    rows: [{ id: feedbackId, threadId: ratedSessionId, runId: ratedRunId, turnKey: `turn.${ratedSessionId}.1` }],
  });
  mocks.createPanelAgentSession.mockResolvedValue({
    kind: "success", data: { sessionId: diagnosisSessionId },
  });
  mocks.sendSessionMessage.mockResolvedValue({ kind: "success", data: {} });
  vi.spyOn(assistantStore, "opsDiagnosis").mockResolvedValue(doctor);
});

it("diagnoses the rated run of the feedback record in a new session of the domain's diagnosis agent", async () => {
  const host = makeHost();

  const outcome = await diagnose().execute(host, target, {}, intentId);

  expect(mocks.assertManagement.mock.calls).toEqual([
    [workbenchManagement.feedbackRead, host.executor.owner, host.executor.credentials],
    [workbenchManagement.opsEvidenceRead, host.executor.owner, host.executor.credentials],
  ]);
  expect(mocks.selectFeedbackRows).toHaveBeenCalledWith({ domainId: "domain-a", feedbackId, all: true, viewer: host.executor.credentials });
  expect(mocks.resolveDiagnosisEvidence).toHaveBeenCalledWith(
    { kind: "assistant-run", sessionId: ratedSessionId, runId: ratedRunId },
    { ...host.executor.owner, ...host.executor.credentials },
  );
  expect(mocks.createPanelAgentSession).toHaveBeenCalledWith(
    host, { kind: "object", objectType: AGENT_DEFINITION, primaryKey: doctor.id }, {}, intentId, expect.any(String));
  expect(mocks.sendSessionMessage).toHaveBeenCalledWith(
    host, { kind: "object", objectType: AGENT_SESSION, primaryKey: diagnosisSessionId },
    { message: `Diagnose this Turn (sessionId: ${ratedSessionId}, runId: ${ratedRunId}).` }, intentId);
  expect(outcome).toEqual({
    kind: "success", data: { sessionId: diagnosisSessionId },
    created: { objectType: AGENT_SESSION, primaryKey: diagnosisSessionId },
  });
});

it.each([
  ["en", "Feedback record not found"],
  ["zh-CN", "未找到该反馈记录"],
])("refuses a missing feedback record in %s before starting diagnosis", async (locale, message) => {
  const host = { ...makeHost(), locale };
  mocks.selectFeedbackRows.mockResolvedValue({ rows: [] });
  await expect(diagnose().execute(host, target, {}, "intent-missing-feedback")).resolves.toEqual({
    kind: "refusal", code: "NOT_FOUND", message,
  });
  expect(mocks.resolveDiagnosisEvidence).not.toHaveBeenCalled();
  expect(mocks.createPanelAgentSession).not.toHaveBeenCalled();
});

it("creates the session and sends its first turn under separate keys that a repeated intent keeps", async () => {
  await diagnose().execute(makeHost(), target, {}, intentId);
  await diagnose().execute(makeHost(), target, {}, intentId);
  await diagnose().execute(makeHost(), target, {}, "7e9a1c3d-5f7b-4d9e-8b2c-4e6a8c0e2f4b");

  const [sessionKey, repeatedSessionKey, otherSessionKey] = mocks.createPanelAgentSession.mock.calls.map(call => call[4]);
  const [runKey, repeatedRunKey] = mocks.sendSessionMessage.mock.calls.map(call => call[3]);
  // The runtime admits sessions and runs under one key space.
  expect(sessionKey).not.toBe(runKey);
  expect([repeatedSessionKey, repeatedRunKey]).toEqual([sessionKey, runKey]);
  expect(otherSessionKey).not.toBe(sessionKey);
});

it("creates no session when the rated run cannot be resolved as the initiator", async () => {
  mocks.resolveDiagnosisEvidence.mockRejectedValue(new HttpError(404, "Turn not found", "NOT_FOUND"));

  const outcome = await diagnose().execute(makeHost(), target, {}, intentId);

  expect(outcome).toMatchObject({ kind: "refusal", code: "NOT_FOUND" });
  expect(mocks.createPanelAgentSession).not.toHaveBeenCalled();
  expect(mocks.sendSessionMessage).not.toHaveBeenCalled();
});

it.each([
  { name: "admitted", entry: true, enabled: true, use: true, evidence: true, available: true },
  { name: "diagnosis entry denied", entry: false, enabled: true, use: true, evidence: true, available: false },
  { name: "disabled doctor", entry: true, enabled: false, use: true, evidence: true, available: false },
  { name: "doctor USE denied", entry: true, enabled: true, use: false, evidence: true, available: false },
  { name: "no evidence read right", entry: true, enabled: true, use: true, evidence: false, available: false },
])("shows the entry by the reply wrench's rule plus the evidence read right: $name", async scenario => {
  const { opsDiagnosisPath } = await import("../../applications/builtins");
  const { readBuiltinApplication } = await import("../../applications/__tests__/fixtures");
  const ops = readBuiltinApplication("operations");
  vi.spyOn(assistantStore, "opsDiagnosis").mockResolvedValue({ ...doctor, enabled: scenario.enabled });
  const visibility = { AGENT: { USE: { all: false, authorId: null, fixed: false, objectIds: scenario.use ? [doctor.id] : [] } } };
  const context = { owner: { domainId: "domain-a", userId: "reviewer" }, credentials: { token: "tok", locale: "en" }, locale: "en" };

  const { refusals, reads } = await refusalsOf(diagnose(), [target], item => item.call?.name === "diagnosisAccess"
    ? ready(scenario.evidence)
    : ready([{ ...ops, ...ops.declaration, releaseId: null, entryPaths: scenario.entry ? [opsDiagnosisPath] : [] }], visibility),
  { context });

  expect(reads).toContainEqual({ call: { type: FEEDBACK_RECORD, name: "diagnosisAccess", parameters: {} } });
  expect(refusals).toEqual([scenario.available ? undefined : { reason: "Turn diagnosis is unavailable." }]);
});

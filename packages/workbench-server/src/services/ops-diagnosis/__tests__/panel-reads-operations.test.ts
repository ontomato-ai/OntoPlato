import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import AdmZip from "adm-zip";
import { v5 as uuidv5 } from "uuid";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { panelReadOperationResultSchema } from "@ontomato/contracts/panel-operations";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import type { DiagnosisEvidence } from "@ontomato/contracts/ops-diagnosis";
import {
  AGENT_DEFINITION,
  AGENT_SESSION,
  AUTOTEST_CASE_ARTIFACT,
  AUTOTEST_RUN,
  BUILD_TURN_EVIDENCE,
  DELETE_AUTOTEST_RUN,
  DELETE_TURN_EVIDENCE,
  DOWNLOAD_AUTOTEST_CASE_ARTIFACT,
  DOWNLOAD_AUTOTEST_RUN,
  DOWNLOAD_TURN_EVIDENCE,
  DSL_QUERY,
  EXECUTE_DSL_QUERY,
  KEEP_AUTOTEST_RUN,
  KEEP_TURN_EVIDENCE,
  OPS_KNOWLEDGE,
  TURN_EVIDENCE,
  UNKEEP_AUTOTEST_RUN,
  UNKEEP_TURN_EVIDENCE,
} from "@ontomato/contracts/platform-object-types";
import type { RuntimeRunMessages } from "@ontomato/contracts/agent-runtime";
import { RuntimeClient } from "../../../infrastructure/agent-runtime/client";
import { BackendResponseError, BackendUnavailableError } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import { buildTurnWorkspace } from "../../../platform/diagnosis/observe/workspaces/builder";
import { assistantStore, type TurnRow } from "../../assistant/store";
import { loadManifest, saveManifest } from "../../../platform/diagnosis/observe/workspaces/store";
import {
  describeServerOperation, panelServerOperation, type PanelOperationAvailabilityTarget, type PanelOperationHost, type PanelReadServerOperation,
  type PanelServerOperation, type PanelWriteServerOperation,
} from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";
import { unwrapReadDirective } from "../../product-panels/read-directive";
import type { RegisteredDataReadContext } from "../../product-panels/registered-data-read";
import type { JavaPanelReadResult } from "../../product-panels/java-panel-reads";
import { platformTypeEntries } from "../../product-panels/type-table";
import {
  createRegisteredAutotestCaseArtifactReadAdapter,
  createRegisteredAutotestRunReadAdapter,
  encodeAutotestCaseArtifactKey,
} from "../autotest-panel-reads";
import {
  DEFAULT_DSL_QUERY_TEXT,
  dslQueryReads,
  opsDiagnosisDataReadRegistrations,
  opsKnowledgeFileReads,
  turnEvidenceReads,
} from "../panel-reads";

const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  knowledgeDir: "",
  workspacesDir: "",
  autotestDataDir: "",
  keptArtifacts: new Set<string>(),
  verifyDomain: vi.fn(async () => {}),
  resolveEvidence: vi.fn(),
  backendPost: vi.fn(),
  activeRun: null as { runId: string } | null,
}));

const objectWrite = (ref: string) =>
  panelServerOperation(ref) as Extract<PanelWriteServerOperation, { targetType: string }>;
const globalWrite = (ref: string) =>
  panelServerOperation(ref) as Extract<PanelWriteServerOperation, { kind: "action"; targetInput?: undefined }>;
const objectRead = (ref: string) =>
  panelServerOperation(ref) as PanelReadServerOperation;

vi.mock("../../../identity/management", () => ({ assertManagement: mocks.assertManagement }));
vi.mock("../../../content/layout", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../content/layout")>();
  return {
    ...actual,
    knowledgeDir: () => mocks.knowledgeDir,
    skillsRoot: () => mocks.knowledgeDir || os.tmpdir(),
    domainSkillsRoot: () => mocks.knowledgeDir || os.tmpdir(),
    runtimeRoot: () => mocks.knowledgeDir || os.tmpdir(),
  };
});

vi.mock("../../../config/environment", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../config/environment")>();
  return {
    ...actual,
    environment: {
      ...actual.environment,
      observeWorkspaces: () => mocks.workspacesDir,
    },
  };
});

vi.mock("../../../platform/diagnosis/autotest/config", () => ({
  autotestConfig: {
    get dataDir() {
      return mocks.autotestDataDir;
    },
  },
}));

vi.mock("../../../platform/diagnosis/autotest/runner/run-controller", () => ({
  getActiveRun: () => mocks.activeRun,
  isRunActive: (runId: string) => mocks.activeRun?.runId === runId,
}));

vi.mock("../../../platform/diagnosis/observe/artifact-retention/store", () => ({
  getArtifactRetentionSnapshot: async () =>
    [...mocks.keptArtifacts].map((entry) => {
      const [artifactType, artifactId] = entry.split(":");
      return { artifactType, artifactId, kept: true, updatedAt: "2026-11-25T00:00:00.000Z" };
    }),
  setArtifactKept: async (artifactType: string, artifactId: string, kept: boolean) => {
    const key = `${artifactType}:${artifactId}`;
    if (kept) mocks.keptArtifacts.add(key);
    else mocks.keptArtifacts.delete(key);
  },
  clearArtifactRetentionBestEffort: async (artifactType: string, artifactId: string) => {
    mocks.keptArtifacts.delete(`${artifactType}:${artifactId}`);
  },
}));

vi.mock("../../../platform/diagnosis/observe/workspaces/assistant-source", () => ({
  assistantEvidenceReader: () => ({ verifyDomain: mocks.verifyDomain }),
}));

vi.mock("../../../platform/diagnosis/observe/workspaces/diagnosis-source", () => ({
  diagnosisEvidenceReader: () => ({ resolve: mocks.resolveEvidence }),
}));

vi.mock("../../../utils/backend-client", async importOriginal => ({
  ...await importOriginal<typeof import("../../../utils/backend-client")>(),
  backendPost: mocks.backendPost,
}));

vi.mock("../../../config/application", async importOriginal => {
  const { config } = await importOriginal<typeof import("../../../config/application")>();
  return { config: { ...config, dataQuery: { ...config.dataQuery, baseUrl: "http://backend" } } };
});

const jsonHeaders = new Headers({ "content-type": "application/json" });
const backendJson = (payload: unknown) => ({ headers: jsonHeaders, text: JSON.stringify(payload) });

/** An operation's refusal for one target as the reader in domain-a, its management gate read answering the operation id. */
async function refusalFor(operation: PanelServerOperation, target: PanelOperationAvailabilityTarget, management: { id: string }) {
  const context = { owner: { domainId: "domain-a", userId: "user-1" }, credentials: { token: "tok", locale: "en" }, locale: "en" };
  const { refusals: [refusal], reads } = await refusalsOf(operation, [target], () => ready(management.id), { context });
  expect(reads).toEqual([{ call: { type: target!.objectType, name: "record", parameters: {} } }]);
  return refusal;
}

/** Present one registered ops read from its Java batch item, using the same registered plan the panel batch uses. */
async function presentRegisteredOpsRead(
  typeId: string, method: string, result: JavaPanelReadResult, params: Record<string, unknown> = {},
) {
  const registration = opsDiagnosisDataReadRegistrations.find(item => item.typeId === typeId && item.method === method);
  expect(registration, `registered read ${typeId}.${method}`).toBeDefined();
  const context = {
    owner: { domainId: "domain-a", userId: "user-1" },
    credentials: { token: "tok", locale: "en" },
    selection: { kind: "platform" as const, typeId, method },
    params,
    inputs: {},
    projection: {} as RegisteredDataReadContext["projection"],
    cache: undefined as unknown as RegisteredDataReadContext["cache"],
  };
  const plan = await registration!.plan(context);
  return plan.present([result], context);
}

function makeHost(domainId = "domain-a", locale = "en"): PanelOperationHost {
  const actor = { owner: { domainId, userId: "user-1" }, credentials: { token: "tok", locale } };
  return {
    initiator: actor,
    executor: actor,
    locale,
    requestWorkbench: vi.fn(),
    request: vi.fn(),
  };
}

it("validates the registered conversation panel and its application-provided diagnosis destination", async () => {
  const root = path.resolve(__dirname, "../../../../../..");
  const { checkBuiltinPanelSource } = await import(path.resolve(root, "skills/en/ontoplato-panel-builder/scripts/panel-check.mjs"));
  await checkBuiltinPanelSource(builtinPanelDir("agents-conversation"),
    { ...panelCheck, draftReadOperationIds: [] });
  const { readBuiltinApplication } = await import("../../applications/__tests__/fixtures");
  const doctorEntry = readBuiltinApplication("operations").declaration.panelUses!
    .find(use => use.id === "ops-diagnosis")!;
  const conversation = readBuiltinApplication("agents").declaration.panelUses!.find(use => use.id === "agents");
  expect(conversation).toMatchObject({ panelId: "builtin-product-agents-conversation", inputs: { diagnosisPath: { literal: doctorEntry.path } } });
});

it("registers turn diagnosis on the source session and accepts only the run as input", () => {
  const operation = objectWrite("agentSessions.diagnoseTurn");
  const sessionId = "5164cbef-036e-4bb5-a128-d1e7b3eddf04";
  const runId = "4dc6ed8a-4fa7-4af8-bf60-fb2cf19706fa";

  expect(operation).toMatchObject({
    binding: { kind: "PlatformOperation", id: "agentSessions.diagnoseTurn" },
    kind: "action", effect: "write", batch: false, targetType: AGENT_SESSION,
  });
  expect(operation.targetSchema.parse({ kind: "object", objectType: AGENT_SESSION, primaryKey: sessionId }))
    .toMatchObject({ primaryKey: sessionId });
  expect(operation.inputSchema.parse({ runId })).toEqual({ runId });
  expect(operation.inputSchema.safeParse({ runId, sessionId }).success).toBe(false);
  expect(operation.inputSchema.safeParse({}).success).toBe(false);
});

it("refuses a run belonging to another source session before creating or sending a diagnosis", async () => {
  const { assistantStore } = await import("../../assistant/store");
  const sourceSessionId = "86ec92c9-9084-4948-9622-44ea4728a582";
  const otherSessionId = "01ceba12-57a2-4550-ad5b-e2010978ad56";
  const runId = "457bc30b-b963-46a4-963d-16dd73d8fa03";
  const turn = vi.spyOn(assistantStore, "turn").mockResolvedValue({
    session_id: otherSessionId,
  } as Awaited<ReturnType<typeof assistantStore.turn>>);
  try {
    const operation = objectWrite("agentSessions.diagnoseTurn");
    const host = makeHost();
    const target = { kind: "object" as const, objectType: AGENT_SESSION, primaryKey: sourceSessionId };
    const answer = await operation.execute(host, target, { runId }, "0e7a3897-d241-46ba-b130-cb6eddd3aa64");
    expect(answer).toMatchObject({ kind: "refusal", message: "Run not found" });
    expect(turn).toHaveBeenCalledWith(runId, host.executor.owner);
    expect(host.requestWorkbench).not.toHaveBeenCalled();
  } finally {
    turn.mockRestore();
  }
});

it.each(["success", "refusal"] as const)("projects a diagnosis with a %s first message", async result => {
  const { assistantService } = await import("../../assistant/service");
  const { assistantStore } = await import("../../assistant/store");
  const definitions = await import("../../assistant/definition-operation-owner");
  const sessions = await import("../../assistant/session-operation-owner");
  const entries = await import("../../product-panels/application-use");
  const source = "86ec92c9-9084-4948-9622-44ea4728a582";
  const runId = "457bc30b-b963-46a4-963d-16dd73d8fa03";
  const doctorId = "0e7a3897-d241-46ba-b130-cb6eddd3aa64";
  const intentId = "5164cbef-036e-4bb5-a128-d1e7b3eddf04";
  const sessionId = uuidv5("turn-diagnosis-session", intentId);
  const host = makeHost();
  const refused = { kind: "refusal" as const, code: "DOCTOR_REFUSED", message: "The doctor refused the first turn" };
  const ownRun = vi.spyOn(assistantService, "ownRun").mockResolvedValue({} as never);
  const entry = vi.spyOn(entries, "requirePanelEntry").mockResolvedValue({} as never);
  const doctor = vi.spyOn(assistantStore, "opsDiagnosis").mockResolvedValue({ id: doctorId } as never);
  const create = vi.spyOn(definitions, "createPanelAgentSession").mockResolvedValue({ kind: "success", data: { sessionId } });
  const send = vi.spyOn(sessions, "sendSessionMessage").mockResolvedValue(result === "success"
    ? { kind: "success", data: { sessionId, refreshSession: true } } : refused);
  try {
    const operation = objectWrite("agentSessions.diagnoseTurn");
    const target = { kind: "object" as const, objectType: AGENT_SESSION, primaryKey: source };
    expect(await operation.execute(host, target, { runId }, intentId)).toEqual(result === "success"
      ? { kind: "success", data: { sessionId }, created: { objectType: AGENT_SESSION, primaryKey: sessionId } } : refused);
    expect(ownRun).toHaveBeenCalledWith(source, runId, host.executor.owner);
    expect(entry).toHaveBeenCalledWith(host.executor.credentials, { applicationId: "operations", useId: "ops-diagnosis" }, host.executor.owner);
    expect(create).toHaveBeenCalledWith(host, { kind: "object", objectType: AGENT_DEFINITION, primaryKey: doctorId }, {}, intentId, sessionId);
    expect(send).toHaveBeenCalledWith(host, { kind: "object", objectType: AGENT_SESSION, primaryKey: sessionId }, {
      message: `Diagnose this Turn (sessionId: ${source}, runId: ${runId}).`,
    }, intentId);
  } finally {
    ownRun.mockRestore();
    entry.mockRestore();
    doctor.mockRestore();
    create.mockRestore();
    send.mockRestore();
  }
});

it("uses the intent for authorization and the official owners for the separate session and run keys", async () => {
  const { createPanelAgentSession } = await import("../../assistant/definition-operation-owner");
  const { sendSessionMessage } = await import("../../assistant/session-operation-owner");
  const { panelOperationStore } = await import("../../product-panels/operation-store");
  const intentId = "5164cbef-036e-4bb5-a128-d1e7b3eddf04";
  const sessionId = uuidv5("turn-diagnosis-session", intentId);
  const agentId = "0e7a3897-d241-46ba-b130-cb6eddd3aa64";
  const timestamp = "2026-12-10T00:00:00.000Z";
  const host = makeHost();
  const readIntent = vi.spyOn(panelOperationStore, "get").mockResolvedValue({
    kind: "current", intent: { source: { kind: "human" } },
  } as Awaited<ReturnType<typeof panelOperationStore.get>>);
  vi.mocked(host.requestWorkbench).mockResolvedValue(Response.json({
    replayed: false, session: {
      id: sessionId, agentId, applicationId: "operations", title: "Diagnosis",
      createdAt: timestamp, updatedAt: timestamp, latestRun: null,
    },
  }));
  try {
    expect(await createPanelAgentSession(host, { kind: "object", objectType: AGENT_DEFINITION, primaryKey: agentId }, {}, intentId, sessionId))
      .toEqual({ kind: "success", data: { sessionId } });
    expect(host.requestWorkbench).toHaveBeenCalledWith("/assistant/sessions", {
      method: "POST", headers: { "Idempotency-Key": sessionId }, body: JSON.stringify({ agentId }),
    });

    const message = "Diagnose the synthetic Turn.";
    vi.mocked(host.requestWorkbench).mockResolvedValue(Response.json({
      error: { code: "DOCTOR_REFUSED", message: "The doctor refused the first turn" },
    }, { status: 403 }));
    await expect(sendSessionMessage(host, { kind: "object", objectType: AGENT_SESSION, primaryKey: sessionId }, { message }, intentId))
      .resolves.toEqual({ kind: "refusal", code: "DOCTOR_REFUSED", message: "The doctor refused the first turn",
        error: { code: "DOCTOR_REFUSED", message: "The doctor refused the first turn" } });
    expect(host.requestWorkbench).toHaveBeenCalledWith(`/assistant/sessions/${sessionId}/runs`, {
      method: "POST", headers: { "Idempotency-Key": intentId }, body: JSON.stringify({ message }),
    });
    expect(readIntent.mock.calls).toEqual([[host.initiator.owner, intentId], [host.initiator.owner, intentId]]);
  } finally {
    readIntent.mockRestore();
  }
});

it.each([
  { name: "admitted", doctor: true, enabled: true, use: true, entry: true, readable: true, available: true },
  { name: "missing doctor", doctor: false, enabled: true, use: true, entry: true, readable: true, available: false },
  { name: "disabled doctor", doctor: true, enabled: false, use: true, entry: true, readable: true, available: false },
  { name: "doctor USE denied", doctor: true, enabled: true, use: false, entry: true, readable: true, available: false },
  { name: "diagnosis entry denied", doctor: true, enabled: true, use: true, entry: false, readable: true, available: false },
  { name: "unreadable source", doctor: true, enabled: true, use: true, entry: true, readable: false, available: false },
])("admits the registered diagnosis action for $name", async scenario => {
  const { assistantStore } = await import("../../assistant/store");
  const { opsDiagnosisPath } = await import("../../applications/builtins");
  const { readBuiltinApplication } = await import("../../applications/__tests__/fixtures");
  const ops = readBuiltinApplication("operations");
  const host = makeHost();
  const { owner, credentials } = host.executor;
  const target = { kind: "object" as const, objectType: AGENT_SESSION, primaryKey: "source" };
  const doctor = vi.spyOn(assistantStore, "opsDiagnosis").mockResolvedValue(scenario.doctor ? {
    id: "doctor", domain_id: owner.domainId, owner_id: null, enabled: scenario.enabled,
  } as NonNullable<Awaited<ReturnType<typeof assistantStore.opsDiagnosis>>> : undefined);
  const readable = vi.spyOn(assistantStore, "readableSessions").mockResolvedValue(new Set(scenario.readable ? ["source"] : []));
  try {
    const visibility = { AGENT: { USE: { all: false, authorId: null, objectIds: scenario.use ? ["doctor"] : [] } } };
    const { refusals, reads } = await refusalsOf(objectWrite("agentSessions.diagnoseTurn"), [target], () =>
      ready([{ ...ops, ...ops.declaration, releaseId: null, entryPaths: scenario.entry ? [opsDiagnosisPath] : [] }], visibility),
      { context: { owner, credentials, locale: "en" } });
    expect(reads).toEqual([{ call: { type: "platform:Application", name: "navigation", parameters: {} },
      visibleKinds: [{ kind: "AGENT", verbs: ["USE"] }] }]);
    expect(refusals).toEqual([scenario.available ? undefined : { reason: "Turn diagnosis is unavailable." }]);
    expect(readable).toHaveBeenCalledWith(owner, ["source"]);
  } finally {
    doctor.mockRestore();
    readable.mockRestore();
  }
});

function turnEvidence(turnKey: string): DiagnosisEvidence {
  return {
    target: { kind: "turn", turnKey },
    resolvedAt: "2026-11-25T01:00:00.000Z",
    runs: [],
    logQueries: [],
    gaps: [],
  };
}

function defer<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function holdTurnCollection() {
  const started = defer<void>();
  const result = defer<DiagnosisEvidence>();
  mocks.resolveEvidence.mockImplementationOnce(() => {
    started.resolve();
    return result.promise;
  });
  return { started: started.promise, ...result };
}

let tempRoot = "";
let conversationTurns: MockInstance<[string], Promise<TurnRow[]>>;

beforeEach(() => {
  // A Turn whose conversation is gone has no question; a test that reads one supplies the conversation.
  conversationTurns = vi.spyOn(assistantStore, "turns").mockResolvedValue([]);
  tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ops-panel-owner-"));
  mocks.knowledgeDir = path.join(tempRoot, "knowledge");
  mocks.workspacesDir = path.join(tempRoot, "traces");
  mocks.autotestDataDir = path.join(tempRoot, "autotest");
  mocks.keptArtifacts.clear();
  mocks.activeRun = null;
  mocks.assertManagement.mockReset().mockResolvedValue(undefined);
  mocks.verifyDomain.mockReset().mockResolvedValue(undefined);
  mocks.resolveEvidence.mockReset();
  mocks.backendPost.mockReset();

  fs.mkdirSync(path.join(mocks.knowledgeDir, "guides"), { recursive: true });
  fs.writeFileSync(path.join(mocks.knowledgeDir, "index.md"), "# Ops Guide\n\nSee [Logs](./guides/logs.md).", "utf8");
  fs.writeFileSync(path.join(mocks.knowledgeDir, "guides/logs.md"), "---\ntitle: Log Guide\n---\nCheck logs.", "utf8");
});

afterEach(() => {
  conversationTurns.mockRestore();
  fs.rmSync(tempRoot, { recursive: true, force: true });
});

describe("Observe and Autotest panel owner reads and operations", () => {
  it("lists and reads OpsKnowledge documents including directory index.md and enforces management access", async () => {
    fs.writeFileSync(path.join(mocks.knowledgeDir, "guides/index.md"), "# Guides Index\n\nOverview.", "utf8");
    const adapter = opsKnowledgeFileReads("en");
    const files = await adapter.files();
    expect(files.map((item) => item.primaryKey)).toEqual(["guides/index.md", "guides/logs.md", "index.md"]);
    expect(files[0]!.className).toBe(OPS_KNOWLEDGE);

    const guideIndex = await adapter.record("guides/index.md");
    expect(guideIndex.label).toBe("Guides Index");
    expect(guideIndex.fields.path).toBe("guides/index.md");

    const doc = await adapter.record("guides/logs.md");
    expect(doc.label).toBe("Log Guide");
    expect(doc.fields.path).toBe("guides/logs.md");
    expect(doc.fields.content).toContain("Check logs.");
    expect(mocks.assertManagement).not.toHaveBeenCalled();

    await expect(presentRegisteredOpsRead(OPS_KNOWLEDGE, "files", {
      status: "forbidden", error: "Operation forbidden",
    })).rejects.toMatchObject({ response: { status: "forbidden", reason: "Operation forbidden" } });
    await expect(presentRegisteredOpsRead(OPS_KNOWLEDGE, "files", {
      status: "error", error: "Management owner unavailable", code: "DEPENDENCY_UNAVAILABLE",
    })).rejects.toMatchObject({ response: {
      status: "error", error: { code: "DEPENDENCY_UNAVAILABLE", message: "Management owner unavailable" },
    } });
    expect(mocks.assertManagement).not.toHaveBeenCalled();
    await expect(presentRegisteredOpsRead(OPS_KNOWLEDGE, "files", {
      status: "ready", payload: "wrong-approval",
    })).rejects.toThrow(/invalid_literal/u);
  });

  it("isolates TurnEvidence by domain and supports retention, build, delete, and ZIP download", async () => {
    const turnA = "turn.threadA.1";
    const turnOther = "turn.threadB.2";
    const dirA = path.join(mocks.workspacesDir, turnA);
    const dirB = path.join(mocks.workspacesDir, turnOther);
    fs.mkdirSync(dirA, { recursive: true });
    fs.mkdirSync(dirB, { recursive: true });
    fs.writeFileSync(
      path.join(dirA, "manifest.json"),
      JSON.stringify({
        workspaceId: turnA,
        turnKey: turnA,
        domainId: "domain-a",
        status: "ready",
        createdAt: "2026-11-25T01:00:00.000Z",
        evidence: {
          version: 1,
          target: { kind: "assistant-run", sessionId: "s1", runId: "r1" },
          runs: [{ owner: "assistant", sessionId: "s1", runId: "r1", artifactIds: ["a1"] }],
          gaps: [{ source: "backend", code: "MISSING", message: "Backend log unavailable" }],
        },
      }),
      "utf8",
    );
    fs.writeFileSync(path.join(dirA, "result.csv"), "a,b\n1,2\n", "utf8");
    fs.writeFileSync(
      path.join(dirB, "manifest.json"),
      JSON.stringify({ workspaceId: turnOther, turnKey: turnOther, domainId: "domain-b", status: "ready" }),
      "utf8",
    );

    const adapter = turnEvidenceReads({ domainId: "domain-a", userId: "user-1" }, "en");
    const listed = await adapter.list();
    expect(listed.map((r) => r.primaryKey)).toEqual([turnA]);

    const record = await adapter.record(turnA);
    expect(record.outputs).toEqual({ status: "ready", kept: false, hasEvidence: true, question: "" });
    expect((await adapter.evidenceRuns(turnA)).map((r) => r.fields.runId)).toEqual(["r1"]);
    expect((await adapter.evidenceGaps(turnA)).map((r) => r.fields.code)).toEqual(["MISSING"]);
    expect((await adapter.files(turnA)).map((f) => f.primaryKey)).toContain("result.csv");
    expect((await adapter.file(turnA, "result.csv")).fields.content).toBe("a,b\n1,2\n");

    await expect(adapter.record(turnOther)).rejects.toMatchObject({ status: 404 });

    const host = makeHost("domain-a");
    const keepOp = objectWrite(KEEP_TURN_EVIDENCE);
    const unkeepOp = objectWrite(UNKEEP_TURN_EVIDENCE);
    const target = { kind: "object" as const, objectType: TURN_EVIDENCE, primaryKey: turnA };

    const turnRead = workbenchManagement.opsTurnEvidenceRead;
    expect(await refusalFor(keepOp, target, turnRead)).toBeUndefined();
    expect(await refusalFor(unkeepOp, target, turnRead)).toBeDefined();
    expect(await keepOp.execute(host, target, {}, "i1")).toMatchObject({ kind: "success" });
    expect(await refusalFor(keepOp, target, turnRead)).toBeDefined();
    expect(await refusalFor(unkeepOp, target, turnRead)).toBeUndefined();
    // A turn of another domain is not found rather than judged.
    expect(await refusalFor(keepOp, { ...target, primaryKey: turnOther }, turnRead)).toEqual({ reason: "Turn workspace not found" });

    const downloadOp = objectRead(DOWNLOAD_TURN_EVIDENCE);
    expect(await refusalFor(downloadOp, target, turnRead)).toBeUndefined();
    const downloaded = await downloadOp.execute(host, { target, input: {} });
    expect(downloaded.kind).toBe("file");
    if (downloaded.kind === "file") {
      expect(downloaded.mime).toBe("application/zip");
      const zip = new AdmZip(Buffer.from(downloaded.bytes as Uint8Array));
      expect(zip.getEntries().map((e) => e.entryName)).toContain(`${turnA}/evidence.json`);
    }

    const buildOp = globalWrite(BUILD_TURN_EVIDENCE);
    mocks.resolveEvidence.mockResolvedValueOnce(turnEvidence("turn.threadA.9"));
    const built = await buildOp.execute(host, null, { turnKey: "turn.threadA.9" }, "i2");
    expect(built).toMatchObject({
      kind: "success",
      created: { objectType: TURN_EVIDENCE, primaryKey: "turn.threadA.9" },
    });

    const deleteOp = objectWrite(DELETE_TURN_EVIDENCE);
    expect(await deleteOp.inspectImpact?.inspect(host, [{ target, input: {} }])).toMatchObject({ total: 1 });
    expect(await deleteOp.execute(host, target, {}, "i3")).toMatchObject({ kind: "success" });
    expect((await adapter.list()).map((row) => row.primaryKey)).toEqual(["turn.threadA.9"]);
  });

  it("presents missing evidence targets in the reader’s locale", async () => {
    const context = {
      owner: { domainId: "domain-a", userId: "reader" },
      credentials: { token: "fixture", locale: "zh-CN" },
      locale: "zh-CN",
    };
    const turn = { kind: "object" as const, objectType: TURN_EVIDENCE, primaryKey: "turn.syntheticThread.1" };
    const artifact = { kind: "object" as const, objectType: AUTOTEST_CASE_ARTIFACT, primaryKey: encodeAutotestCaseArtifactKey("missing-run", "case-1") };
    for (const id of [KEEP_TURN_EVIDENCE, DOWNLOAD_TURN_EVIDENCE]) {
      expect((await refusalsOf(panelServerOperation(id), [turn], () => ready(workbenchManagement.opsTurnEvidenceRead.id), { context })).refusals)
        .toEqual([{ reason: "未找到对应的 Turn 证据工作区。" }]);
    }
    expect((await refusalsOf(panelServerOperation(DOWNLOAD_AUTOTEST_CASE_ARTIFACT), [artifact], () =>
      ready(workbenchManagement.opsRunsRead.id), { context })).refusals).toEqual([{ reason: "未找到对应的测试批次。" }]);
  });

  it.each([
    { name: "records none", question: undefined },
    { name: "records another", question: "Stale manifest question" },
  ])("reads the Turn's question from its run's first user message when the workspace $name", async ({ question }) => {
    const turnKey = "turn.threadA.2";
    const runId = "6f0b2d4e-8a1c-4e3f-9b5d-7c9e1a3b5d7f";
    saveManifest(turnKey, {
      workspaceId: turnKey, turnKey, domainId: "domain-a", status: "completed", createdAt: "2026-11-25T01:00:00.000Z",
      ...(question ? { question } : {}),
    });
    conversationTurns.mockResolvedValue([
      { id: "1d3f5b7c-9e1a-4c3e-8f5b-7d9f1b3d5f7a", request_seq: 1 },
      { id: runId, request_seq: 2 },
    ] as TurnRow[]);
    const runMessages = vi.spyOn(RuntimeClient.prototype, "runMessages").mockResolvedValue([{ runId, messages: [
      { message: { role: "user", content: "Which region sold the most last quarter?" } },
      { message: { role: "user", content: "Only count closed orders." } },
      { message: { role: "assistant", content: "East." } },
    ] }] as RuntimeRunMessages);
    try {
      const record = await turnEvidenceReads({ domainId: "domain-a", userId: "user-1" }, "en").record(turnKey);

      expect(conversationTurns).toHaveBeenCalledWith("threadA");
      expect(runMessages).toHaveBeenCalledWith([runId]);
      expect(record).toMatchObject({
        label: "Which region sold the most last quarter?",
        outputs: { question: "Which region sold the most last quarter?" },
      });
    } finally {
      runMessages.mockRestore();
    }
  });

  it.each(["first build", "rebuild"])("reads a collecting Turn during a %s and then reads the persisted result", async (mode) => {
    const turnKey = "turn.threadA.3";
    const keptKey = "turn.threadA.4";
    const host = makeHost();
    const { domainId } = host.executor.owner;
    const adapter = turnEvidenceReads(host.executor.owner, host.locale);
    const other = makeHost("domain-b");
    const otherAdapter = turnEvidenceReads(other.executor.owner, other.locale);
    saveManifest(keptKey, { workspaceId: keptKey, domainId, status: "completed", createdAt: "2026-11-25T01:00:00.000Z" });
    mocks.keptArtifacts.add(`turn-workspace:${keptKey}`);
    if (mode === "rebuild") {
      saveManifest(turnKey, { workspaceId: turnKey, domainId, status: "completed", createdAt: "2026-11-25T00:00:00.000Z" });
    } else {
      await expect(adapter.record(turnKey)).rejects.toMatchObject({ status: 404 });
    }

    const collection = holdTurnCollection();
    const build = globalWrite(BUILD_TURN_EVIDENCE).execute(host, null, { turnKey }, "i1");
    await collection.started;
    const duplicate = buildTurnWorkspace({ turnKey, domainId });
    try {
      const rows = await adapter.list();
      expect(rows.map((row) => row.primaryKey)).toEqual([turnKey, keptKey]);
      expect(rows[0]).toMatchObject({
        fields: { status: "collecting", statusLabel: expect.any(String), statusTone: "info", hasEvidence: false },
        tones: { statusLabel: "info", hasEvidence: "warning" },
      });
      expect(rows[0]!.fields.statusLabel).not.toBe("collecting");
      const detail = await adapter.record(turnKey);
      expect(detail).toMatchObject({
        primaryKey: turnKey,
        fields: {
          status: "collecting",
          statusLabel: rows[0]!.fields.statusLabel,
          statusTone: "info",
          createdAt: rows[0]!.fields.createdAt,
        },
        tones: { statusLabel: "info", hasEvidence: "warning" },
        outputs: { status: "collecting", kept: false, hasEvidence: false },
      });
      expect(await adapter.evidenceRuns(turnKey)).toEqual([]);
      expect(await adapter.evidenceGaps(turnKey)).toEqual([]);
      expect(await adapter.files(turnKey)).toEqual([]);
      expect(await otherAdapter.list()).toEqual([]);
      await expect(otherAdapter.record(turnKey)).rejects.toMatchObject({ status: 404 });
      await expect(buildTurnWorkspace({ turnKey, domainId: "domain-b" })).rejects.toMatchObject({ status: 404 });
    } finally {
      collection.resolve(turnEvidence(turnKey));
      await Promise.all([build, duplicate]);
    }

    expect(mocks.resolveEvidence).toHaveBeenCalledTimes(1);
    expect(await build).toMatchObject({ kind: "success", data: { turnKey } });
    expect(loadManifest(turnKey)).toMatchObject({ status: "completed", evidence: turnEvidence(turnKey) });
    expect((await adapter.list()).map((row) => row.primaryKey)).toEqual([keptKey, turnKey]);
    expect(await adapter.record(turnKey)).toMatchObject({ outputs: { status: "completed", hasEvidence: true } });
  });

  it("propagates a failed first collection and removes the in-progress Turn", async () => {
    const turnKey = "turn.threadA.3";
    const host = makeHost();
    const adapter = turnEvidenceReads(host.executor.owner, host.locale);
    const collection = holdTurnCollection();
    const build = globalWrite(BUILD_TURN_EVIDENCE).execute(host, null, { turnKey }, "i1");
    await collection.started;
    const error = new HttpError(503, "Evidence source unavailable", "DEPENDENCY_UNAVAILABLE");
    const failed = expect(build).rejects.toBe(error);
    try {
      expect(await adapter.record(turnKey)).toMatchObject({ outputs: { status: "collecting" } });
    } finally {
      collection.reject(error);
      await failed;
    }
    expect(loadManifest(turnKey)).toBeNull();
    expect(await adapter.list()).toEqual([]);
    await expect(adapter.record(turnKey)).rejects.toMatchObject({ status: 404 });
  });

  it("surfaces a stored run-name read failure before presenting delete impact", async () => {
    const primaryKey = "run-broken-meta";
    const runDir = path.join(mocks.autotestDataDir, "runs", primaryKey);
    fs.mkdirSync(runDir, { recursive: true });
    fs.writeFileSync(path.join(runDir, "run.json"), "{", "utf8");
    const host = makeHost();
    const target = { kind: "object" as const, objectType: AUTOTEST_RUN, primaryKey };
    const operation = objectWrite(DELETE_AUTOTEST_RUN);

    await expect(operation.inspectImpact!.inspect(host, [{ target, input: {} }])).rejects.toBeInstanceOf(SyntaxError);
    await expect(operation.execute(host, target, {}, "intent-broken-meta")).rejects.toBeInstanceOf(SyntaxError);
  });

  it("reads AutotestRun results, enforces busy delete protection, and serves AutotestCaseArtifact files and ZIPs", async () => {
    const runId = "run-101";
    const runDir = path.join(mocks.autotestDataDir, "runs", runId);
    const caseDir = path.join(runDir, "c1");
    fs.mkdirSync(caseDir, { recursive: true });
    fs.writeFileSync(
      path.join(runDir, "run.json"),
      JSON.stringify({
        runId,
        domainId: "domain-a",
        caseSetId: "cs1",
        caseSetName: "Smoke suite",
        status: "completed",
        createdAt: "2026-11-25T02:00:00.000Z",
        updatedAt: "2026-11-25T02:05:00.000Z",
        completedAt: "2026-11-25T02:05:00.000Z",
        summary: { total: 2, correct: 1, wrong: 1, abnormal: 0 },
      }),
      "utf8",
    );
    fs.writeFileSync(
      path.join(runDir, "results.json"),
      JSON.stringify([
        { caseId: "c1", question: "Q1", status: "success", durationMs: 1200, answerEvaluation: { passed: true } },
        { caseId: "c2", question: "Q2", status: "success", durationMs: 800, answerEvaluation: { passed: false, analysis: "Wrong sum" } },
      ]),
      "utf8",
    );
    fs.writeFileSync(
      path.join(caseDir, "manifest.json"),
      JSON.stringify({
        workspaceId: "c1",
        status: "ready",
        question: "Q1",
        evidence: {
          version: 1,
          target: { kind: "autotest-case", runId, caseId: "c1" },
          runs: [{ owner: "autotest", sessionId: "s1", runId: "r1", artifactIds: [] }],
          gaps: [],
        },
      }),
      "utf8",
    );
    fs.writeFileSync(path.join(caseDir, "trace.json"), '{"ok":true}', "utf8");

    const runAdapter = createRegisteredAutotestRunReadAdapter({ domainId: "domain-a", userId: "user-1" }, "en", workbenchManagement.opsRunsRead.id);
    expect(await runAdapter.list()).toMatchObject([{ primaryKey: runId }]);
    const runRecord = await runAdapter.record(runId);
    expect(runRecord).toHaveProperty("fields");
    if (!("fields" in runRecord)) throw new Error("Expected a terminal run record");
    expect(runRecord.outputs).toEqual({ status: "completed", active: false, kept: false });
    expect(runRecord.fields.accuracyRate).toBe("50.0%");

    const wrongOnly = await runAdapter.results(runId, { verdict: "wrong" });
    expect(Array.isArray(wrongOnly)).toBe(true);
    if (!Array.isArray(wrongOnly)) throw new Error("Expected terminal run results");
    expect(wrongOnly.map((r) => r.fields.caseId)).toEqual(["c2"]);
    expect(wrongOnly[0]!.primaryKey).toBe(encodeAutotestCaseArtifactKey(runId, "c2"));
    expect(wrongOnly[0]!.tones).toMatchObject({ verdict: "danger", verdictLabel: "danger" });

    const correctOnly = await runAdapter.results(runId, { verdict: "correct" });
    expect(Array.isArray(correctOnly)).toBe(true);
    if (!Array.isArray(correctOnly)) throw new Error("Expected terminal run results");
    expect(correctOnly[0]!.tones?.verdict).toBeUndefined();
    expect(correctOnly[0]!.tones?.verdictLabel).toBe("success");

    const caseKey = encodeAutotestCaseArtifactKey(runId, "c1");
    const caseAdapter = createRegisteredAutotestCaseArtifactReadAdapter({ domainId: "domain-a", userId: "user-1" }, "en", workbenchManagement.opsRunsRead.id);
    const caseRecord = await caseAdapter.record(caseKey);
    expect(caseRecord.outputs).toEqual({ runId, caseId: "c1", hasEvidence: true });
    expect(caseRecord.tones).toMatchObject({ hasEvidence: "info", verdictLabel: "success" });
    expect((await caseAdapter.file(caseKey, "trace.json")).fields.content).toBe('{\n  "ok": true\n}');

    const host = makeHost("domain-a");
    const runTarget = { kind: "object" as const, objectType: AUTOTEST_RUN, primaryKey: runId };
    const caseTarget = { kind: "object" as const, objectType: AUTOTEST_CASE_ARTIFACT, primaryKey: caseKey };

    const keepRun = objectWrite(KEEP_AUTOTEST_RUN);
    const unkeepRun = objectWrite(UNKEEP_AUTOTEST_RUN);
    expect(await keepRun.execute(host, runTarget, {}, "r1")).toMatchObject({ kind: "success" });
    expect(await refusalFor(unkeepRun, runTarget, workbenchManagement.opsRunsRead)).toBeUndefined();
    expect(await refusalFor(objectRead(DOWNLOAD_AUTOTEST_CASE_ARTIFACT), caseTarget, workbenchManagement.opsRunsRead)).toBeUndefined();

    const downloadRun = objectRead(DOWNLOAD_AUTOTEST_RUN);
    expect((await downloadRun.execute(host, { target: runTarget, input: {} })).kind).toBe("file");

    const downloadCase = objectRead(DOWNLOAD_AUTOTEST_CASE_ARTIFACT);
    expect((await downloadCase.execute(host, { target: caseTarget, input: {} })).kind).toBe("file");

    mocks.activeRun = { runId };
    const metaPath = path.join(runDir, "run.json");
    const meta = JSON.parse(fs.readFileSync(metaPath, "utf8"));
    for (const activeStatus of ["running", "stopping"] as const) {
      fs.writeFileSync(metaPath, JSON.stringify({ ...meta, status: activeStatus }));
      for (const result of [
        await runAdapter.list(),
        await runAdapter.record(runId),
        await runAdapter.results(runId),
        await runAdapter.results(runId, { verdict: "abnormal" }),
      ]) {
        expect(unwrapReadDirective(result).directive).toEqual({ rereadAfterMs: 5000 });
      }
    }
    fs.writeFileSync(metaPath, JSON.stringify(meta));
    for (const settled of [await runAdapter.list(), await runAdapter.record(runId), await runAdapter.results(runId)]) {
      expect(unwrapReadDirective(settled).directive).toBeUndefined();
    }
    const deleteRunOp = objectWrite(DELETE_AUTOTEST_RUN);
    expect(await refusalFor(deleteRunOp, runTarget, workbenchManagement.opsRunsRead)).toBeDefined();
    expect(await deleteRunOp.execute(host, runTarget, {}, "r2")).toMatchObject({ kind: "refusal", code: "RUN_BUSY" });

    mocks.activeRun = null;
    expect(await refusalFor(deleteRunOp, runTarget, workbenchManagement.opsRunsRead)).toBeUndefined();
    expect(await deleteRunOp.execute(host, runTarget, {}, "r3")).toMatchObject({ kind: "success" });
    expect(await runAdapter.list()).toEqual([]);
  });

  it("reads the DSL draft form and executes dslQuery.execute with default 2 sections and provider-inserted middle sections", async () => {
    const adapter = dslQueryReads("en");
    const form = panelFormDescriptionSchema.parse(await adapter.form());
    expect(form.values).toEqual({ dsl: DEFAULT_DSL_QUERY_TEXT });
    expect(mocks.assertManagement).not.toHaveBeenCalled();
    await expect(presentRegisteredOpsRead(DSL_QUERY, "form", {
      status: "forbidden", error: "Operation forbidden",
    })).rejects.toMatchObject({ response: { status: "forbidden", reason: "Operation forbidden" } });
    await expect(presentRegisteredOpsRead(DSL_QUERY, "form", {
      status: "error", error: "Management owner unavailable", code: "DEPENDENCY_UNAVAILABLE",
    })).rejects.toMatchObject({ response: {
      status: "error", error: { code: "DEPENDENCY_UNAVAILABLE", message: "Management owner unavailable" },
    } });
    await expect(presentRegisteredOpsRead(DSL_QUERY, "form", {
      status: "ready", payload: "wrong-approval",
    })).rejects.toThrow(/invalid_literal/u);
    expect(mocks.assertManagement).not.toHaveBeenCalled();
    expect(form.fields).toHaveLength(1);
    expect(form.fields[0]).toMatchObject({
      path: "/dsl",
      control: { kind: "code", language: "json" },
      valueSchema: { type: "string" },
      defaultValue: DEFAULT_DSL_QUERY_TEXT,
    });

    const executeOp = objectRead(EXECUTE_DSL_QUERY);
    expect(executeOp.targetType).toBe(DSL_QUERY);
    expect(executeOp.target).toEqual({ source: "draft" });
    const host = makeHost("domain-a", "en");

    // Invalid JSON draft is rejected with 422.
    await expect(
      executeOp.execute(host, { target: { kind: "draft" }, input: { draft: { dsl: "{invalid" }, parameters: {} } }),
    ).rejects.toMatchObject({ status: 422, code: "INVALID_DSL_QUERY" });
    expect(mocks.assertManagement).toHaveBeenLastCalledWith(
      workbenchManagement.opsDslExecute, host.executor.owner, host.executor.credentials,
    );

    const call = { target: { kind: "draft" as const }, input: { draft: { dsl: DEFAULT_DSL_QUERY_TEXT }, parameters: {} } };
    const descriptor = await describeServerOperation(executeOp, host.locale, "executeDsl");
    expect(descriptor.resultSections?.map(({ id }) => id)).toEqual(["table", "mql", "raw"]);

    mocks.backendPost.mockRejectedValueOnce(new BackendUnavailableError("dsl/executeV1"));
    await expect(executeOp.execute(host, call)).rejects.toMatchObject({ status: 503, code: "DSL_EXECUTION_FAILED" });

    const executionError = { error: "Invalid query structure", sourceAnalysis: {} };
    for (const status of [401, 403, 422, 500]) {
      const detail = status === 422 ? { success: false, code: status, message: "Owner rejected request" }
        : status === 500 ? { status, error: "Internal Server Error" } : executionError;
      mocks.backendPost.mockRejectedValueOnce(new BackendResponseError(status, JSON.stringify(detail), jsonHeaders));
      await expect(executeOp.execute(host, call)).rejects.toMatchObject({ status });
    }

    const businessError = { error: "Invalid DSL step", dsl: { problem: "bad", answer: { steps: [] } } };
    mocks.backendPost.mockResolvedValueOnce(backendJson({ error: "Execution failed" }));
    mocks.backendPost.mockResolvedValueOnce(backendJson(businessError));
    mocks.backendPost.mockResolvedValueOnce(backendJson({ success: true, data: businessError }));
    mocks.backendPost.mockRejectedValueOnce(new BackendResponseError(400, JSON.stringify(executionError), jsonHeaders));
    for (const value of [{ error: "Execution failed" }, businessError, businessError, executionError]) {
      expect(panelReadOperationResultSchema.parse(await executeOp.execute(host, call))).toMatchObject({
        kind: "sections",
        defaultSectionId: "raw",
        sections: [
          { id: "table", columns: [], rows: [] },
          { id: "mql", kind: "code", language: "javascript", content: "" },
          { id: "raw", value },
        ],
      });
    }

    // Response returns 3 sections: records table, MQL statements, and raw JSON.
    const backendPayload = {
      success: true,
      data: {
        data: [
          {
            problem: "List servers",
            answer: [
              { id: "s1", count: 3, active: true, meta: { region: "east" } },
              { id: "s2", count: 0, active: false, meta: null },
            ],
            mqls: ["MATCH (n:Server) RETURN n"],
          },
        ],
      },
    };
    mocks.backendPost.mockResolvedValue(backendJson(backendPayload));

    const threeSections = panelReadOperationResultSchema.parse(await executeOp.execute(host, {
      target: { kind: "draft" },
      input: { draft: { dsl: '{"problem":"List servers","answer":{"steps":[]}}' }, parameters: {} },
    }));
    expect(mocks.backendPost).toHaveBeenLastCalledWith(
      "dsl/executeV1", "http://backend/dsl/executeV1",
      { problem: "List servers", answer: { steps: [] } },
      expect.objectContaining({ token: "tok" }),
    );
    expect(threeSections).toMatchObject({
      kind: "sections",
      sections: [
        {
          id: "table",
          label: "Data table",
          kind: "records",
          columns: [
            { key: "id", label: "id" },
            { key: "count", label: "count" },
            { key: "active", label: "active" },
            { key: "meta", label: "meta" },
          ],
          rows: [
            { id: "s1", count: 3, active: true, meta: '{"region":"east"}' },
            { id: "s2", count: 0, active: false, meta: null },
          ],
        },
        {
          id: "mql",
          label: "MQL Statement",
          kind: "code",
          language: "javascript",
          content: "MATCH (n:Server) RETURN n",
          emptyText: "No MQL",
        },
        {
          id: "raw",
          label: "Raw response",
          kind: "json",
          value: backendPayload.data,
        },
      ],
    });

    mocks.assertManagement.mockRejectedValueOnce(new HttpError(403, "Forbidden", "PERMISSION_DENIED"));
    await expect(executeOp.execute(host, call)).rejects.toMatchObject({ status: 403, code: "PERMISSION_DENIED" });
    mocks.assertManagement.mockRejectedValueOnce(new HttpError(502, "Unavailable", "DEPENDENCY_UNAVAILABLE"));
    await expect(executeOp.execute(host, call)).rejects.toMatchObject({ status: 503, code: "DEPENDENCY_UNAVAILABLE" });
  });

  it("validates ops-dsl-console builtin panel source with real draftReadOperationIds and 8-locale parity", async () => {
    const repoRoot = path.resolve(__dirname, "../../../../../..");
    const { checkBuiltinPanelSource } = await import(path.resolve(repoRoot, "skills/en/ontoplato-panel-builder/scripts/panel-check.mjs"));
    const typeMap = platformTypeEntries();
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations.filter((op) => op.effect === "read" && op.target.source === "draft").map((op) => op.id),
    );
    expect(draftReadOperationIds).toContain(EXECUTE_DSL_QUERY);

    const dir = builtinPanelDir("ops-dsl-console");
    await checkBuiltinPanelSource(dir, { ...panelCheck, draftReadOperationIds });

    const mod = fs.readFileSync(path.resolve(dir, "panel.mjs"), "utf8");
    const html = fs.readFileSync(path.resolve(dir, "panel.html"), "utf8");
    const desc = JSON.parse(fs.readFileSync(path.resolve(dir, "panel.json"), "utf8"));
    expect(mod).not.toContain("usePanelState");
    expect(mod).not.toContain("context.refresh(");
    expect(mod).not.toContain("localStorage");
    expect(html).not.toContain("<el-");
    expect(html).not.toContain("--el-");
    expect(html).toContain('operation-slot="executeDsl"');
    expect(desc.manifest.members.dslForm.config).toMatchObject({
      actions: "none",
      persistDraft: true,
    });

    const locales = ["en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar"];
    const messages = desc.content.messages as Record<string, Record<string, string>>;
    expect(Object.keys(messages).sort()).toEqual([...locales].sort());
    const enKeys = Object.keys(messages.en!).sort();
    for (const locale of locales) {
      expect(Object.keys(messages[locale]!).sort()).toEqual(enKeys);
    }
  });

  it("localizes TurnEvidence read errors (L6) and lists session turns for session ID lookup (L7)", async () => {
    const zhAdapter = turnEvidenceReads({ domainId: "domain-a", userId: "user-1" }, "zh-CN");
    const enAdapter = turnEvidenceReads({ domainId: "domain-a", userId: "user-1" }, "en");

    await expect(zhAdapter.record("not-a-turn-key")).rejects.toMatchObject({
      status: 400,
      message: expect.stringContaining("Turn 键无效"),
    });
    await expect(enAdapter.record("not-a-turn-key")).rejects.toMatchObject({
      status: 400,
      message: expect.stringContaining("Invalid Turn key"),
    });

    const missingKey = "turn.missing-session.1";
    await expect(zhAdapter.record(missingKey)).rejects.toMatchObject({
      status: 404,
      message: expect.stringContaining("未找到对应的 Turn 证据工作区"),
    });

    const sessionId = "11111111-1111-4111-8111-111111111111";
    const collectedKey = `turn.${sessionId}.1`;
    saveManifest(collectedKey, {
      workspaceId: collectedKey,
      turnKey: collectedKey,
      domainId: "domain-a",
      question: "Cached first question",
      status: "completed",
      createdAt: "2026-12-11T00:00:00.000Z",
    });
    await expect(zhAdapter.file(collectedKey, "missing.txt")).rejects.toMatchObject({
      status: 404,
      message: expect.stringContaining("未找到对应的证据文件"),
    });

    const domainSessionSpy = vi.spyOn(assistantStore, "domainSession").mockImplementation(async (id, domainId) => {
      if (id === sessionId && domainId === "domain-a") {
        return {
          id: sessionId,
          domain_id: "domain-a",
          owner_id: "user-1",
          agent_id: "agent-1",
          workspace_id: null,
          title: "Session",
          origin: "user",
          latest_run_id: "run-2",
          application_id: null,
          created_at: new Date("2026-12-11T00:00:00.000Z"),
          updated_at: new Date("2026-12-11T00:01:00.000Z"),
        };
      }
      throw new HttpError(404, "Conversation not found", "NOT_FOUND");
    });
    const turnsSpy = vi.spyOn(assistantStore, "turns").mockResolvedValue([
      {
        id: "run-1",
        session_id: sessionId,
        request_seq: 1,
        retrieval_scope_id: null,
        governance_record_id: null,
        input_hash: "h1",
        class_names: [],
        admitted: true,
        settled: true,
        quality_pending: false,
        created_at: new Date("2026-12-11T00:00:10.000Z"),
      } as TurnRow,
      {
        id: "run-2",
        session_id: sessionId,
        request_seq: 2,
        retrieval_scope_id: null,
        governance_record_id: null,
        input_hash: "h2",
        class_names: [],
        admitted: true,
        settled: true,
        quality_pending: false,
        created_at: new Date("2026-12-11T00:01:10.000Z"),
      } as TurnRow,
    ]);
    const runMessagesSpy = vi.spyOn(RuntimeClient.prototype, "runMessages").mockResolvedValue([
      { runId: "run-1", messages: [{ message: { role: "user", content: "First question" } }] },
      { runId: "run-2", messages: [{ message: { role: "user", content: "Second question" } }] },
    ] as unknown as RuntimeRunMessages);

    const rows = await zhAdapter.sessionTurns(sessionId);
    expect(rows.map((row) => ({
      key: row.primaryKey,
      label: row.label,
      collected: row.fields.collected,
      statusLabel: row.fields.statusLabel,
    }))).toEqual([
      { key: `turn.${sessionId}.2`, label: "Second question", collected: false, statusLabel: "未采集" },
      { key: `turn.${sessionId}.1`, label: "First question", collected: true, statusLabel: "已完成" },
    ]);

    // Missing session or invalid UUID yields localized 404.
    await expect(zhAdapter.sessionTurns("22222222-2222-4222-8222-222222222222")).rejects.toMatchObject({
      status: 404,
      message: expect.stringContaining("未找到对应的会话"),
    });

    // Runtime history failure propagates directly instead of being swallowed into cached question / turnKey.
    runMessagesSpy.mockRejectedValueOnce(new Error("runtime unavailable"));
    await expect(enAdapter.sessionTurns(sessionId)).rejects.toThrow("runtime unavailable");

    // Empty runtime messages produce an empty question rather than substituting turnKey or cached manifest text.
    runMessagesSpy.mockResolvedValueOnce([
      { runId: "run-1", messages: [] },
      { runId: "run-2", messages: [] },
    ] as unknown as RuntimeRunMessages);
    const emptyRows = await enAdapter.sessionTurns(sessionId);
    expect(emptyRows.map((row) => ({ key: row.primaryKey, label: row.label, question: row.fields.question }))).toEqual([
      { key: `turn.${sessionId}.2`, label: "", question: "" },
      { key: `turn.${sessionId}.1`, label: "", question: "" },
    ]);

    domainSessionSpy.mockRestore();
    turnsSpy.mockRestore();
    runMessagesSpy.mockRestore();
  });

  it("removes duplicated row actions from ops-turn-evidence and ops-autotest-results left lists and keeps sessionTurns wired without pickedSessionTurn state", () => {
    const turnDesc = JSON.parse(fs.readFileSync(path.resolve(builtinPanelDir("ops-turn-evidence"), "panel.json"), "utf8"));
    expect(Object.keys(turnDesc.manifest.members.turns.operations)).toEqual(["build"]);
    expect(turnDesc.manifest.members.turns.config.rowActions).toBeUndefined();
    expect(turnDesc.manifest.state).not.toHaveProperty("pickedSessionTurn");
    expect(turnDesc.manifest.members.sessionTurns).toMatchObject({
      component: "ObjectList",
      type: TURN_EVIDENCE,
      data: { rows: { read: "sessionTurns", params: { sessionId: { state: "sessionId" } } } },
    });
    expect(turnDesc.manifest.members.sessionTurns.state).toBeUndefined();

    const resultsDesc = JSON.parse(fs.readFileSync(path.resolve(builtinPanelDir("ops-autotest-results"), "panel.json"), "utf8"));
    expect(resultsDesc.manifest.members.runs.operations).toBeUndefined();
    expect(resultsDesc.manifest.members.runs.config.rowActions).toBeUndefined();
  });
});

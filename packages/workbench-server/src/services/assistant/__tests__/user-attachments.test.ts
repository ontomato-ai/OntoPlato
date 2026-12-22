import { beforeEach, expect, it, vi } from "vitest";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({
  session: vi.fn(), agent: vi.fn(), requireAgent: vi.fn(), project: vi.fn(), authorizeProject: vi.fn(),
  clients: [] as { workspaceOwnerId: string }[], request: vi.fn(), file: vi.fn(), run: vi.fn(),
}));
vi.mock("../store", () => ({ assistantStore: { session: mocks.session, agent: mocks.agent } }));
vi.mock("../authorization", () => ({ requireAgent: mocks.requireAgent }));
vi.mock("../../app-builder/project-store", async original => ({
  ...await original<typeof import("../../app-builder/project-store")>(),
  appBuilderProjectStore: { findByWorkspaceId: mocks.project },
}));
vi.mock("../../app-builder/project-service", () => ({ authorizeBuilderProject: mocks.authorizeProject, ensureMaterializedWorkspace: vi.fn() }));
vi.mock("../../agent-host/caller", () => ({ openAgentCaller: async () => ({ id: "33333333-3333-4333-8333-333333333333", domainId: "domain" }) }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class {
    constructor(_domain: string, _correlation: string | undefined, _user: string, readonly workspaceOwnerId: string) { mocks.clients.push(this); }
    request = mocks.request;
    file = mocks.file;
    run = mocks.run;
  },
}));
const { assistantService } = await import("../service");

const owner = { domainId: "domain", userId: "user" };
const stranger = { domainId: "domain", userId: "stranger" };
const credentials = { token: "user" };
const sessionId = "11111111-1111-4111-8111-111111111111", runId = "22222222-2222-4222-8222-222222222222";
const agentId = "44444444-4444-4444-8444-444444444444";
const attachment = { path: "inputs/report.xlsx", name: "report.xlsx", size: 3, mediaType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" };

beforeEach(() => {
  vi.clearAllMocks();
  mocks.clients.length = 0;
  // The store's own read rule: a conversation exists only for its owner.
  mocks.session.mockImplementation(async (id: string, caller: typeof owner) => {
    if (caller.userId !== owner.userId) throw new HttpError(404, "Conversation not found", "NOT_FOUND");
    return { id, agent_id: agentId, owner_id: owner.userId, domain_id: owner.domainId, workspace_id: null };
  });
  mocks.agent.mockResolvedValue({ id: agentId, kind: "custom", enabled: true, class_names: [] });
  mocks.requireAgent.mockResolvedValue(undefined);
});

it("uploads into the caller's own conversation only, as base64 to the runtime", async () => {
  mocks.request.mockResolvedValue(attachment);
  await expect(assistantService.upload(sessionId, "report.xlsx", Buffer.from("abc"), owner, credentials)).resolves.toEqual(attachment);
  expect(mocks.request).toHaveBeenCalledWith(`/v1/sessions/${sessionId}/inputs`, "POST", { name: "report.xlsx", bytes: "YWJj" });

  mocks.request.mockClear();
  await expect(assistantService.upload(sessionId, "report.xlsx", Buffer.from("abc"), stranger, credentials))
    .rejects.toMatchObject({ status: 404 });
  mocks.requireAgent.mockRejectedValueOnce(new HttpError(403, "No use", "FORBIDDEN"));
  await expect(assistantService.upload(sessionId, "report.xlsx", Buffer.from("abc"), owner, credentials))
    .rejects.toMatchObject({ status: 403 });
  expect(mocks.request).not.toHaveBeenCalled();
});

it("uploads an app-builder conversation's file through the application's workspace slot", async () => {
  mocks.agent.mockResolvedValue({ id: agentId, kind: "app-builder", enabled: true, class_names: [] });
  mocks.session.mockResolvedValue({ id: sessionId, agent_id: agentId, workspace_id: "workspace-1" });
  mocks.project.mockResolvedValue({ appId: "sales" });
  mocks.request.mockResolvedValue(attachment);
  await assistantService.upload(sessionId, "report.xlsx", Buffer.from("abc"), owner, credentials);
  expect(mocks.authorizeProject).toHaveBeenCalledWith(owner, credentials, "sales", { skipLiveRead: true });
  expect(mocks.clients.map(client => client.workspaceOwnerId)).toEqual(["app:sales"]);
});

it("reads an attached file under the conversation's read rule", async () => {
  mocks.file.mockResolvedValue({ bytes: Buffer.from("abc"), mediaType: "text/csv" });
  await expect(assistantService.input(sessionId, "inputs/a b.csv", owner)).resolves.toEqual({ bytes: Buffer.from("abc"), mediaType: "text/csv" });
  expect(mocks.file).toHaveBeenCalledWith(`/v1/sessions/${sessionId}/inputs/content?path=inputs%2Fa+b.csv`);
  mocks.file.mockClear();
  await expect(assistantService.input(sessionId, "inputs/a.csv", stranger)).rejects.toMatchObject({ status: 404 });
  expect(mocks.file).not.toHaveBeenCalled();
});

it("sends the message's attachments in the channel input", async () => {
  mocks.request.mockResolvedValueOnce(undefined).mockResolvedValueOnce({
    delivery: { messageId: runId, sessionRef: { providerId: "workbench", sessionId }, runId, delivery: "run", status: "starting" },
    input: { id: runId, runId, messageSeq: 1, contextSeq: null, message: { role: "user", content: "Count rows", attachments: [attachment], timestamp: 1 } },
    pendingQuestions: [], replayed: false,
  });
  await assistantService.send(sessionId, runId, { message: "Count rows", attachments: [attachment] }, owner, credentials, "human");
  const [path, , request] = mocks.request.mock.calls[1];
  expect(path).toBe(`/v1/channel/sessions/${sessionId}/runs`);
  expect(request.input).toEqual({ role: "user", content: "Count rows", attachments: [attachment], timestamp: expect.any(Number) });
});

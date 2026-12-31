import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, it, vi } from "vitest";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { ElSelect } from "element-plus";
import { TAXIS_PROJECT_AGENT_ID } from "@ontomato/contracts/product-governance";
import ProjectConversation from "../ProjectConversation.vue";
import LifecycleCard from "../LifecycleCard.vue";
import type { LifecyclePreview } from "../lifecycle";
import type { Turn } from "../conversation";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn() }));
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => "en" }));

const post = vi.mocked(apiPost);
const project = { id: "project", title: "澄明园区", rev: 7, status: "active", owner_id: "owner" };
const turn: Turn = {
  id: "50000000-0000-4000-8000-000000000001",
  position: 1,
  revision: 7,
  prompt: "这个项目取消了，你关闭吧",
  response: "请核对终止影响。",
  suggestion: { command: "TerminateProject", reason: "试点取消" },
};
function preview(value: Partial<LifecyclePreview> = {}): LifecyclePreview {
  return {
    projectId: project.id,
    projectRevision: 7,
    projectStatus: "active",
    intent: "terminate_project",
    action: "TerminateProject",
    generatedAt: "2026-12-31T05:00:00.000Z",
    state: "awaiting_confirmation",
    ready: true,
    canConfirm: true,
    reasonRequired: true,
    reason: "试点取消",
    impact: {
      totalWork: 2,
      completedWork: 1,
      openWork: 1,
      plannedWork: 0,
      revokeAssignments: 1,
      cancelWork: 1,
      deliverables: 1,
      decisions: 1,
      activeExecutions: 0,
      cancellableExecutions: 0,
      unknownExecutions: 0,
      openIssues: 0,
      openEffectReviews: 0,
      unsettledReservations: 0,
      pendingCoordination: 0,
      invalidAcceptances: 0,
    },
    blockers: [],
    afterTermination: [],
    warnings: [],
    steps: [{ key: "terminate", action: "TerminateProject", state: "ready" }],
    ...value,
  };
}

beforeEach(() => {
  post.mockReset();
});

it("renders real blockers without writing and routes the owner to the relevant project section", async () => {
  post.mockResolvedValue(
    preview({
      ready: false,
      canConfirm: false,
      state: "needs_input",
      blockers: [
        { kind: "open_issue", count: 1, next: "ResolveIssue", section: "coordination" },
        { kind: "unsettled_reservation", count: 1, next: "SettleReservation" },
      ],
      steps: [{ key: "terminate", action: "TerminateProject", state: "blocked" }],
    }),
  );
  const view = mount(LifecycleCard, {
    props: { turn, project, actions: { TerminateProject: "terminate" } },
  });
  await flushPromises();
  expect(post).toHaveBeenCalledWith(
    "/taxis/project-context",
    {
      op: "lifecycle",
      projectId: "project",
      projectRevision: 7,
      intent: "terminate_project",
      parameters: { reason: "试点取消" },
    },
    expect.objectContaining({ signal: expect.anything() }),
  );
  expect(view.text()).toContain("Some issues remain open");
  expect(view.text()).toContain("Some resource reservations remain unsettled");
  const confirm = view.findAll("button").find((button) => button.text() === "Confirm termination")!;
  expect((confirm.element as HTMLButtonElement).disabled).toBe(true);
  const resolve = view.findAll("button").find((button) => button.text() === "Go resolve")!;
  await resolve.trigger("click");
  expect(view.emitted("navigate")).toEqual([["coordination"]]);
  expect(post.mock.calls.some(([path]) => path === "/action/execute")).toBe(false);
});

it("confirms the frozen lifecycle request with the turn command id and returns the engine receipt", async () => {
  post.mockImplementation(async (path, body) => {
    if (path === "/taxis/project-context") return preview();
    if (path === "/action/execute")
      return {
        data: {
          result: JSON.stringify({
            answer: {
              commandId: body.param.command_id,
              projectId: project.id,
              revision: 8,
              status: "terminated",
              revokedAssignments: 1,
              cancelledWork: 1,
              completedWork: 1,
              cancellationRequests: 1,
              verificationIssues: 1,
            },
          }),
        },
      };
  });
  const view = mount(LifecycleCard, {
    props: { turn, project, actions: { TerminateProject: "terminate" } },
  });
  await flushPromises();
  expect(view.get("textarea").element.value).toBe("试点取消");
  const confirm = view.findAll("button").find((button) => button.text() === "Confirm termination")!;
  await confirm.trigger("click");
  await flushPromises();
  const call = post.mock.calls.find(([path]) => path === "/action/execute")!;
  expect(call[1]).toEqual({
    id: "terminate",
    param: {
      command_id: turn.id,
      project_id: project.id,
      expected_revision: "7",
      payload: JSON.stringify({ reason: "试点取消" }),
    },
  });
  expect(view.emitted("completed")?.[0]?.[0]).toMatchObject({
    status: "terminated",
    revokedAssignments: 1,
    cancelledWork: 1,
    completedWork: 1,
    cancellationRequests: 1,
    verificationIssues: 1,
  });
  view.unmount();
});

it("requires a reason on pause, omits it on resume and refuses a stale lifecycle turn", async () => {
  post.mockResolvedValue(
    preview({
      intent: "pause_project",
      action: "PauseProject",
      reasonRequired: true,
      reason: null,
      canConfirm: false,
      state: "needs_input",
      steps: [{ key: "pause", action: "PauseProject", state: "needs_input" }],
    }),
  );
  const pauseTurn: Turn = { ...turn, suggestion: { command: "PauseProject" } };
  const view = mount(LifecycleCard, {
    props: { turn: pauseTurn, project, actions: { PauseProject: "pause" } },
  });
  await flushPromises();
  const button = () => view.findAll("button").find((item) => item.text() === "Confirm pause")!;
  expect((button().element as HTMLButtonElement).disabled).toBe(true);
  await view.get("textarea").setValue("盘点资源");
  expect((button().element as HTMLButtonElement).disabled).toBe(false);
  view.unmount();

  post.mockReset();
  const stale = mount(LifecycleCard, {
    props: { turn: { ...turn, revision: 6 }, project, actions: { TerminateProject: "terminate" } },
  });
  await flushPromises();
  expect(post).not.toHaveBeenCalled();
  expect(stale.text()).toContain("The project changed. Please ask again.");
  stale.unmount();
});

it("offers explicit local controls without interpreting text when the agent is unavailable", async () => {
  post.mockImplementation(async (path, body) => {
    if (path === "/platform/agent-channel/commands") return { agents: [] };
    if (path === "/taxis/conversations" && body.op === "list") return { threads: [] };
    if (path === "/taxis/conversations" && body.op === "append") return {};
    if (path === "/ontology/query/execute-dsl") return { data: [{ answer: [] }] };
    if (path === "/taxis/project-context") return preview();
    throw Error("Unexpected request");
  });
  const view = mount(ProjectConversation, {
    props: { project, actor: "owner", owner: true, actions: { TerminateProject: "terminate" } },
  });
  await flushPromises();
  expect(view.find(".composer").exists()).toBe(false);
  await view.get(".shortcuts button").trigger("click");
  await flushPromises();
  const appended = () => post.mock.calls.filter(([path, body]) => path === "/taxis/conversations" && body.op === "append");
  expect(appended()).toHaveLength(1);
  expect(appended()[0][1].turn.suggestion).toBeUndefined();
  expect(view.findComponent(LifecycleCard).exists()).toBe(false);

  const selector = view.findAllComponents(ElSelect).find((item) => item.props("placeholder") === "Choose an action to preview")!;
  selector.vm.$emit("change", "TerminateProject");
  await flushPromises();
  expect(appended()[1][1].turn.suggestion).toEqual({ command: "TerminateProject" });
  expect(view.findComponent(LifecycleCard).exists()).toBe(true);
  expect(post.mock.calls.some(([path]) => path === "/action/execute")).toBe(false);
  await view.findAll("button").find((button) => button.text() === "Discard suggestion")!.trigger("click");
  await flushPromises();
  expect(view.findComponent(LifecycleCard).exists()).toBe(false);
  expect(post.mock.calls.filter(([path]) => path === "/platform/agent-channel/commands")).toHaveLength(1);
  view.unmount();
});

it("preserves the question and offers a manual alternative when the project agent fails", async () => {
  post.mockImplementation(async (path, body) => {
    if (path === "/taxis/conversations" && body.op === "list") return { threads: [] };
    if (path === "/platform/agent-channel/commands" && body.op === "list")
      return { agents: [{ name: "PM", ref: { providerId: "workbench", agentId: TAXIS_PROJECT_AGENT_ID } }] };
    throw Error("offline");
  });
  const view = mount(ProjectConversation, {
    props: { project, actor: "owner", owner: true, actions: { TerminateProject: "terminate" } },
  });
  await flushPromises();
  const field = view.get<HTMLTextAreaElement>(".composer textarea");
  await field.setValue("这个项目取消了，你关闭吧");
  await view.get(".composer button").trigger("click");
  await flushPromises();
  expect(field.element.value).toBe("这个项目取消了，你关闭吧");
  expect(view.text()).toContain("Retry or choose local shortcuts");
  expect(post.mock.calls.at(-1)?.[1].op).toBe("start");
  expect(view.findComponent(LifecycleCard).exists()).toBe(false);
  view.unmount();
});

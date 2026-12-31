import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiPost } from "@ontomato/platform-core/utils/api";
import TaxisPage from "../TaxisPage.vue";
import WorkWorkspace from "../WorkWorkspace.vue";
import type { WorkItem } from "../mywork";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn(), nodeApiGet: vi.fn() }));
vi.mock("@ontomato/platform-auth", () => ({
  getUserInfo: () => ({ userId: "a", domainId: "site" }),
}));
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => "en" }));
vi.mock("@ontomato/foundation-ui/graph", () => ({ GraphCanvas: { template: "<div/>" } }));

const post = vi.mocked(apiPost);
const projectId = "10000000-0000-4000-8000-000000000001";
const assignmentId = "20000000-0000-4000-8000-000000000001";
const ref = { projectId, family: "assignment" as const, subjectId: assignmentId, round: 1 };
const project = { id: projectId, title: "园区 A", rev: 7, status: "active", owner_id: "owner" };
const names = [
  { id: "a", name: "小叶", kind: "member" },
  { id: "r", name: "方悦", kind: "member" },
];

function claim(): WorkItem {
  return {
    ref,
    bucket: "pending",
    kind: "claim",
    projectRevision: 7,
    projectStatus: "active",
    projectTitle: "园区 A",
    title: "用电分析报告",
    previousActorId: null,
    nextActorId: "a",
    revisionNo: null,
    openItems: ["report"],
    dueAt: null,
    eventAt: "2026-12-31T00:00:00Z",
    availableActions: ["AcknowledgeAssignment", "StartWork"],
    detailRefs: {},
    restrictions: [],
  };
}
function deliver(): WorkItem {
  return {
    ...claim(),
    kind: "deliver",
    revisionNo: 0,
    availableActions: ["SubmitDeliverable"],
  };
}
function tracking(): WorkItem {
  return {
    ...claim(),
    bucket: "tracking",
    kind: "submitted",
    nextActorId: "r",
    revisionNo: 2,
    availableActions: [],
    detailRefs: {},
  };
}
function receipt(path: string, body: any) {
  if (path === "/action/execute")
    return {
      data: {
        result: JSON.stringify({
          answer: { projectId, commandId: body.param.command_id, revision: 8 },
        }),
      },
    };
  return {};
}

beforeEach(() => {
  post.mockReset();
  window.location.hash = "";
});

describe("Taxis workspace 4c.1", () => {
  it("opens My work by default without a project filter, then resolves only the selected item", async () => {
    post.mockImplementation(async (path, body: any) => {
      if (path === "/taxis/access")
        return {
          configured: true,
          installed: true,
          canInstall: false,
          actions: {
            AcknowledgeAssignment: "ack",
            StartWork: "start",
            SubmitDeliverable: "submit",
          },
        };
      if (path === "/taxis/my-work") {
        if (body.op === "list")
          return {
            complete: true,
            counts: { pending: 2, tracking: 0, handled: 1 },
            items: [
              claim(),
              {
                ...claim(),
                ref: { ...ref, projectId: "10000000-0000-4000-8000-000000000002", family: "review" },
                kind: "review",
                projectTitle: "园区 B",
                previousActorId: "a",
                nextActorId: "a",
                revisionNo: 1,
                availableActions: ["AcceptWork", "RequestRework"],
              },
            ],
            nextCursor: null,
          };
        if (body.op === "resolve") return claim();
      }
      if (path === "/ontology/query/execute-dsl") return { data: [{ answer: [] }] };
      if (path === "/platform/identity/principals") return { options: names };
      return {};
    });
    const page = mount(TaxisPage);
    await flushPromises();
    const listCall = post.mock.calls.find(([path]) => path === "/taxis/my-work")!;
    expect(listCall[1]).toMatchObject({ op: "list", bucket: "pending", pageSize: 30 });
    expect(listCall[1]).not.toHaveProperty("projectId");
    expect(page.text()).toContain("My work");
    expect(page.text()).toContain("用电分析报告");
    expect(page.text()).toContain("Pending");
    expect(page.text()).not.toContain("Create project");
    const button = page.findAll("button").find((item) => item.text().includes("Open work"))!;
    await button.trigger("click");
    await flushPromises();
    expect(post).toHaveBeenCalledWith(
      "/taxis/my-work",
      { op: "resolve", ref, item: "report" },
      expect.objectContaining({ signal: expect.anything() }),
    );
    expect(page.text()).toContain("Confirm start");
    expect(page.text()).toContain("Viewing does not accept the assignment");
    expect(post.mock.calls.some(([path]) => path === "/action/execute")).toBe(false);
    page.unmount();
  });

  it("requires an explicit start action, reuses the receipt contract and refreshes the workspace", async () => {
    post.mockImplementation(async (path, body: any) => {
      if (path === "/taxis/my-work" && body.op === "resolve") {
        return deliver();
      }
      if (path === "/taxis/executors")
        return { title: "用电分析报告", revision: 7, outputs: [{ item: "report" }], inputs: [] };
      if (path === "/action/execute") return receipt(path, body);
      if (path === "/ontology/query/execute-dsl") return { data: [{ answer: [] }] };
      return {};
    });
    const view = mount(WorkWorkspace, {
      props: {
        item: claim(),
        project,
        actorId: "a",
        people: new Map(names.map((member) => [member.id, member.name])),
        actions: { AcknowledgeAssignment: "ack", StartWork: "start", SubmitDeliverable: "submit" },
      },
    });
    await flushPromises();
    expect(post.mock.calls.some(([path]) => path === "/action/execute")).toBe(false);
    const start = view.findAll("button").find((item) => item.text() === "Start work")!;
    await start.trigger("click");
    await flushPromises();
    const call = post.mock.calls.find(([path]) => path === "/action/execute")!;
    expect(call[1].id).toBe("start");
    expect(call[1].param).toMatchObject({
      project_id: projectId,
      expected_revision: "7",
    });
    expect(JSON.parse(call[1].param.payload)).toEqual({ assignmentId, round: 1 });
    await vi.waitFor(() =>
      expect(post.mock.calls.filter(([path]) => path === "/taxis/my-work")).toHaveLength(1),
    );
    expect(view.text()).toContain("Work started");
    view.unmount();
  });

  it("submits the user's edited deliverable and reports the refreshed waiting state", async () => {
    post.mockImplementation(async (path, body: any) => {
      if (path === "/taxis/my-work" && body.op === "resolve") {
        return tracking();
      }
      if (path === "/taxis/executors")
        return { title: "用电分析报告", criteria: "说明缺口", revision: 7, outputs: [{ item: "report" }], inputs: [] };
      if (path === "/action/execute") return receipt(path, body);
      if (path === "/ontology/query/execute-dsl") return { data: [{ answer: [] }] };
      return {};
    });
    const view = mount(WorkWorkspace, {
      props: {
        item: deliver(),
        project,
        actorId: "a",
        people: new Map(names.map((member) => [member.id, member.name])),
        actions: { StartWork: "start", SubmitDeliverable: "submit", RequestDraft: "draft" },
        canDraft: true,
      },
    });
    await flushPromises();
    expect(view.text()).toContain("Draft with assistant");
    await view.get("textarea").setValue("分时统计已完成，用途分类待核，缺部门映射");
    const submit = view.findAll("button").find((item) => item.text().includes("Confirm and submit"))!;
    await submit.trigger("click");
    await flushPromises();
    const call = post.mock.calls.find(([path]) => path === "/action/execute")!;
    expect(call[1].id).toBe("submit");
    expect(JSON.parse(call[1].param.payload)).toEqual({
      assignmentId,
      round: 1,
      item: "report",
      content: "分时统计已完成，用途分类待核，缺部门映射",
    });
    expect(view.text()).toContain("Deliverable submitted");
    expect(view.text()).toContain("Waiting for review");
    view.unmount();
  });
});

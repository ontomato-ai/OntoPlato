import { flushPromises, mount } from "@vue/test-utils";
import { apiPost } from "@ontomato/platform-core/utils/api";
import TaxisPage from "../TaxisPage.vue";
import ExecutionAdapters from "../ExecutionAdapters.vue";
import { ElSelect } from "element-plus";
import { describe, expect, it, vi } from "vitest";
import ExecutionPicker from "../ExecutionPicker.vue";
import {
  draftOf,
  editNode,
  memberDefault,
  nodeExecution,
  validateSelections,
  type Resource,
  type Plan,
} from "../execution";
import { payloadFor } from "../projects";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn() }));
vi.mock("@ontomato/platform-auth", () => ({ getUserInfo: () => ({ userId: "a" }) }));
vi.mock("@ontomato/foundation-ui/graph", () => ({ GraphCanvas: { template: "<div/>" } }));
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => "en" }));
const agent = { adapter: "native", agentRef: "planning" };
const workflow = { adapter: "signatures", agentRef: "contract" };
const resources: Resource[] = [
  { ...agent, actor: "a", protocol: "ontoplato", label: "Planner", description: "Prepare a schedule" },
  {
    ...workflow,
    actor: "a",
    protocol: "praxis",
    label: "Approve",
    description: "Sign a contract",
    workflow: { workflowId: "sign", version: 3, decisionNode: "approve", targetClass: "order" },
  },
];
const task = { key: "A", assignee: "a", title: "Review", reviewer: "b" };

describe("Taxis execution selection", () => {
  it("opens the project and management pages with an empty resource directory", async () => {
    const post = vi.mocked(apiPost);
    post
      .mockResolvedValueOnce({ configured: true, installed: true, actions: {} })
      .mockResolvedValueOnce({ data: [{ answer: [] }] });
    const page = mount(TaxisPage);
    await flushPromises();
    expect(page.text()).toContain("No projects to display");
    page.unmount();
    post.mockResolvedValueOnce({ connections: [], projects: [], resources: [] });
    const settings = mount(ExecutionAdapters);
    await flushPromises();
    expect(settings.text()).toContain("TAXIS_EXECUTORS");
    expect(post).toHaveBeenLastCalledWith("/taxis/executors/manage", { op: "list" });
    settings.unmount();
  });

  it("offers only a member's eligible agents and keeps workflow choices on nodes", async () => {
    const view = mount(ExecutionPicker, { props: { actor: "a", resources, modelValue: agent } });
    const select = () => view.findAllComponents(ElSelect);
    expect(select()[0].props("modelValue")).toBe("ontoplato");
    expect(
      select()[0]
        .findAllComponents({ name: "ElOption" })
        .map((o) => o.props("value")),
    ).not.toContain("praxis");
    expect(select()[1].props("modelValue")).toBe(0);
    await view.setProps({ actor: "b" });
    expect(select()[1].props("modelValue")).toBeUndefined();
    expect(view.text()).toContain("No resources for this member");
    select()[0].vm.$emit("change", "manual");
    expect(view.emitted("update:modelValue")?.at(-1)).toEqual([{ mode: "manual" }]);
    await view.setProps({ node: true, actor: "a", modelValue: workflow });
    expect(select()[0].props("modelValue")).toBe("praxis");
    view.unmount();
  });

  it("represents manual work explicitly and keeps legacy bindings intact", () => {
    expect(memberDefault({ id: "x", adapter: agent.adapter, agent_ref: agent.agentRef })).toEqual(agent);
    expect(payloadFor("SetRuntimeBinding", { actor: "a", mode: "manual" })).toEqual({ actor: "a", mode: "manual" });
    expect(payloadFor("SetRuntimeBinding", { actor: "a", ...agent })).toEqual({ actor: "a", ...agent });
  });

  it("preserves unchanged work and replaces downstream consumers when routing changes", () => {
    const plan: Plan = {
      tasks: [
        task,
        { ...task, key: "B", inputs: [{ from: "A" }] },
        { ...task, key: "C", inputs: [{ from: "B" }] },
        { ...task, key: "D" },
      ],
    };
    const next = editNode(draftOf(plan, true), 0, nodeExecution(task, workflow, resources));
    expect(next.changes?.map((c) => c.action)).toEqual(["replace", "replace", "replace", "inherit"]);
    expect(plan.tasks[0]).toEqual(task);
    expect(next.tasks[0].workflow).toEqual({
      workflowId: "sign",
      version: 3,
      targetClass: "order",
      targetId: "",
      businessVersion: "",
      inputs: {},
    });
    expect(() => validateSelections(next, resources)).toThrow(/business version/);
    const target = next.tasks[0];
    target.workflow = { ...target.workflow!, targetId: "order1", businessVersion: "1" };
    validateSelections(next, resources);
    expect(() => validateSelections(next, [])).toThrow(/available resource/);
    const manual = editNode(next, 0, nodeExecution(target, { mode: "manual" }, resources));
    expect(manual.tasks[0].workflow).toBeUndefined();
    expect(manual.tasks[0].execution).toEqual({ mode: "manual" });
    const inherited = editNode(manual, 0, nodeExecution(manual.tasks[0], undefined, resources));
    expect(JSON.parse(JSON.stringify(inherited.tasks[0]))).toEqual(task);
  });
});

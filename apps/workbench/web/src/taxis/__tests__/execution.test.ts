import { flushPromises, mount } from "@vue/test-utils";
import { apiPost, nodeApiGet } from "@ontomato/platform-core/utils/api";
import AdapterForm from "../AdapterForm.vue";
import TaxisPage from "../TaxisPage.vue";
import ExecutionAdapters from "../ExecutionAdapters.vue";
import { ElSelect, ElDatePicker, ElFormItem } from "element-plus";
import { describe, expect, it, vi } from "vitest";
import ExecutionPicker from "../ExecutionPicker.vue";
import {
  discoverResources,
  approvalOptions,
  resourceTitle,
  draftOf,
  editNode,
  memberDefault,
  nodeExecution,
  validateSelections,
  type Resource,
  type Plan,
} from "../execution";
import { payloadFor } from "../projects";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn(), nodeApiGet: vi.fn() }));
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
    window.location.hash = "#/taxis?workspace=projects";
    const page = mount(TaxisPage);
    await flushPromises();
    expect(page.text()).toContain("No projects to display");
    page.unmount();
    window.location.hash = "";
    post.mockResolvedValueOnce({
      connections: [
        { adapter: "builtin:ontoplato", protocol: "ontoplato", builtin: true },
        { adapter: "builtin:praxis", protocol: "praxis", builtin: true },
      ],
      projects: [],
      resources: [],
    });
    const settings = mount(ExecutionAdapters);
    await flushPromises();
    const choices = settings.findAll("nav button");
    expect(choices[0].attributes("aria-pressed")).toBe("true");
    await choices[1].trigger("click");
    expect(choices[1].attributes("aria-pressed")).toBe("true");
    expect(post).toHaveBeenLastCalledWith("/taxis/executors/manage", { op: "list" });
    await settings.get("header .el-button--primary").trigger("click");
    const form = settings.getComponent(AdapterForm);
    expect(form.props("connection")).toBeUndefined();
    const protocols = form
      .getComponent(ElSelect)
      .findAllComponents({ name: "ElOption" })
      .map((option) => option.props("value"));
    expect(protocols).toContain("hermes");
    expect(protocols).toContain("gateway");
    expect(protocols).not.toContain("ontoplato");
    expect(protocols).not.toContain("praxis");
    settings.unmount();
  });

  it("requires an explicit goal criterion and switches deadline and period controls on the project form", async () => {
    const post = vi.mocked(apiPost);
    post.mockReset();
    post
      .mockResolvedValueOnce({ configured: true, installed: true, actions: { CreateProject: "create" } })
      .mockResolvedValueOnce({ data: [{ answer: [] }] });
    window.location.hash = "#/taxis?workspace=projects";
    const page = mount(TaxisPage);
    await flushPromises();
    await page.get("header .el-button--primary").trigger("click");
    await flushPromises();
    const select = async (label: string, value: string) => {
      const item = page.findAllComponents(ElFormItem).find((row) => row.props("label") === label)!;
      item.getComponent(ElSelect).vm.$emit("change", value);
      await flushPromises();
    };
    const labels = () => page.findAllComponents(ElFormItem).map((row) => row.props("label"));
    expect(labels()).toContain("Success criterion");
    await select("Goal type", "deadline");
    await select("Success criterion", "combined");
    expect(page.findComponent(ElDatePicker).exists()).toBe(true);
    expect(labels()).toContain("Deadline policy");
    expect(labels()).toContain("Target quantity");
    expect(labels()).toContain("Evidence");
    await select("Goal type", "continuous");
    expect(labels()).not.toContain("Deadline policy");
    expect(labels()).not.toContain("Evidence");
    expect(labels()).toContain("Target quantity");
    expect(post).toHaveBeenCalledTimes(2);
    page.unmount();
    window.location.hash = "";
  });

  it("discovers platform resources in the current domain and selects published versions", async () => {
    vi.mocked(apiPost).mockResolvedValueOnce({
      agents: [{ name: "Draft", ref: { providerId: "workbench", agentId: "agent" } }],
    });
    const native = await discoverResources({ adapter: "builtin:ontoplato", protocol: "ontoplato", builtin: true });
    expect(native?.[0].ref).toEqual({ providerId: "workbench", agentId: "agent" });
    vi.mocked(apiPost).mockResolvedValueOnce({ success: true, data: [{ id: "sign", version: 3, name: "Review" }] });
    const workflows = await discoverResources({ adapter: "builtin:praxis", protocol: "praxis", builtin: true });
    expect(apiPost).toHaveBeenLastCalledWith("/workflow/query", { status: "ACTIVE" });
    expect(workflows?.[0].ref).toEqual({ workflowId: "sign", version: 3 });
    vi.mocked(nodeApiGet).mockResolvedValueOnce({
      version: 3,
      ref: "workflow:sign",
      model: {
        nodes: [
          { id: "auto", performer: "agent" },
          { id: "approval", performer: "human" },
        ],
      },
    });
    expect(await approvalOptions({ workflowId: "sign", version: 3 })).toEqual([{ id: "approval", name: "approval" }]);
    expect(resourceTitle({ ...resources[0], adapterLabel: "West" })).not.toBe(
      resourceTitle({ ...resources[0], adapterLabel: "East" }),
    );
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

  it("selects a named instance before resolving identical external agent references", async () => {
    const east = { adapter: "external:east", agentRef: "writer" };
    const west = { adapter: "external:west", agentRef: "writer" };
    const resources: Resource[] = [
      { ...east, adapterLabel: "East", label: "Writer", description: "", protocol: "gateway" },
      { ...west, adapterLabel: "West", label: "Writer", description: "", protocol: "gateway" },
    ];
    const view = mount(ExecutionPicker, { props: { actor: "a", resources, modelValue: east } });
    const selects = () => view.findAllComponents(ElSelect);
    expect(selects()[1].props("modelValue")).toBe(east.adapter);
    selects()[1].vm.$emit("change", west.adapter);
    await view.setProps({ modelValue: { adapter: "", agentRef: "" } });
    expect(selects()[2].props("modelValue")).toBeUndefined();
    selects()[2].vm.$emit("change", 0);
    expect(view.emitted("update:modelValue")?.at(-1)).toEqual([west]);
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

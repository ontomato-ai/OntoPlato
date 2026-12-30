import { apiPost, nodeApiGet } from "@ontomato/platform-core/utils/api";
import { TAXIS_PROJECT_AGENT_ID } from "@ontomato/contracts/product-governance";
import { text } from "./text";
import type { Row } from "./projects";

export const protocols = {
  ontoplato: "OntoPlato 智能体",
  hermes: "Hermes 预设",
  gateway: "外部智能体",
  praxis: "OntoPlato 工作流",
};
export type Protocol = keyof typeof protocols;
export interface Connection {
  adapter: string;
  protocol: Protocol;
  builtin?: boolean;
  managed?: boolean;
  label?: string;
  url?: string;
  healthPath?: string;
  enabled?: boolean;
  revision?: number;
  actor?: string;
  projectIds?: string[] | null;
}
interface Target {
  adapter: string;
  agentRef: string;
}
interface Definition {
  workflowId: string;
  version: number;
  targetClass: string;
  decisionNode: string;
}
export interface Resource extends Connection, Target {
  label: string;
  description: string;
  adapterLabel?: string;
  model?: string;
  workflow?: Definition;
}
export interface ManagedResource extends Resource {
  enabled: boolean;
  revision: number;
}
export interface Inventory {
  connections: Connection[];
  projects: { id: string; title: string; key: string }[];
  resources: ManagedResource[];
}
export interface Discovery {
  name: string;
  description?: string;
  ref: { providerId: string; agentId: string } | { workflowId: string; version: number };
}
export type Execution = { mode: "manual" } | Target;
export interface WorkInput {
  from?: string;
  evidenceKey?: string;
  item?: string;
  purpose?: string;
  slot?: string;
}
export interface WorkNode {
  key: string;
  title: string;
  assignee?: string;
  reviewer: string;
  criteria?: string;
  effectKey?: string;
  purpose?: string;
  requiredSkills?: string[];
  inputs?: WorkInput[];
  outputs?: string[];
  automaticReworkLimit?: number;
  execution?: Execution;
  workflow?: Omit<Definition, "decisionNode"> & {
    targetId: string;
    businessVersion: string;
    inputs?: Record<string, unknown>;
  };
}
export interface Plan {
  tasks: WorkNode[];
  changes?: { key: string; action: "replace" | "inherit" | "withdraw"; reason: string }[];
}
export interface Catalogue {
  resources: Resource[];
  plan?: Plan;
}
export function projectResources(
  projectId: string,
  planId: string | undefined,
  signal: AbortSignal,
): Promise<Catalogue> {
  return apiPost(
    "/taxis/executors",
    { projectId, purpose: planId === undefined ? "member" : "plan", planId: planId || undefined },
    { signal },
  );
}
export function manage<T>(body: Record<string, unknown>): Promise<T> {
  return apiPost("/taxis/executors/manage", body);
}
export function adapterName(connection: Connection) {
  if (connection.builtin) return text(protocols[connection.protocol]);
  return connection.label || connection.adapter;
}
export async function discoverResources(connection: Connection): Promise<Discovery[] | null> {
  if (!connection.builtin) {
    const response = await manage<{ options: Discovery[] | null }>({ op: "inspect", adapter: connection.adapter });
    return response.options;
  }
  if (connection.protocol === "ontoplato") {
    const reply = await apiPost("/platform/agent-channel/commands", { op: "list" });
    return (reply.data ?? reply).agents.filter(
      ({ ref }: Discovery) =>
        !("agentId" in ref) || ref.providerId !== "workbench" || ref.agentId !== TAXIS_PROJECT_AGENT_ID,
    );
  }
  const response = await apiPost("/workflow/query", { status: "ACTIVE" });
  return response.data.map((w: { id: string; version: number; name: string; description?: string }) => ({
    name: w.name,
    description: w.description,
    ref: { workflowId: w.id, version: w.version },
  }));
}
export async function approvalOptions(ref: { workflowId: string; version: number }) {
  const template = await nodeApiGet("/praxis/workflows/" + encodeURIComponent(ref.workflowId) + "/template");
  if (template.version !== ref.version || template.ref !== "workflow:" + ref.workflowId)
    throw Error(text("工作流版本已变更"));
  type Node = { id: string; performer?: string; name?: string; title?: string };
  return (template.model.nodes as Node[])
    .filter((n) => n.performer === "human")
    .map((n) => ({ id: n.id, name: n.name || n.title || n.id }));
}
export function memberDefault(member?: Row): Execution {
  if (!member?.adapter || !member.agent_ref) return { mode: "manual" };
  return { adapter: String(member.adapter), agentRef: String(member.agent_ref) };
}
export function resourceFor(resources: Resource[], target?: Execution) {
  if (target && "adapter" in target)
    return resources.find((r) => r.adapter === target.adapter && r.agentRef === target.agentRef);
}
export function resourceTitle(r: Resource) {
  const source = r.adapterLabel ?? (r.adapter.startsWith("builtin:") ? text(protocols[r.protocol]) : r.adapter);
  return [r.label, r.workflow ? "v" + r.workflow.version : r.model, source].filter(Boolean).join(" · ");
}
export function executionLabel(resources: Resource[], execution?: Execution) {
  if (!execution) return text("沿用成员设置");
  if ("mode" in execution) return text("真人办理");
  const resource = resourceFor(resources, execution);
  return resource ? resourceTitle(resource) : text("已绑定");
}

export function draftOf(plan: Plan, active: boolean): Plan {
  if (!active) return plan;
  return { ...plan, changes: plan.tasks.map((t) => ({ key: t.key, action: "inherit", reason: text("沿用原约定") })) };
}

export function newTask(plan: Plan) {
  const reserved = new Set([...plan.tasks.map((t) => t.key), ...(plan.changes ?? []).map((c) => c.key)]);
  let order = plan.tasks.length + 1;
  while (reserved.has("W" + order)) order++;
  return { key: "W" + order, title: "", assignee: "", reviewer: "" };
}

// All downstream consumers must remain ineligible as prerequisites, even through multiple hops.
function downstream(tasks: WorkNode[], key: string) {
  const changed = new Set([key]);
  for (const producer of changed) {
    for (const item of tasks) if (item.inputs?.some((input) => input.from === producer)) changed.add(item.key);
  }
  return changed;
}

export function predecessors(tasks: WorkNode[], node: WorkNode) {
  const blocked = downstream(tasks, node.key);
  return tasks.filter((task) => !blocked.has(task.key) && task.title.trim());
}

export function prerequisiteInputs(tasks: WorkNode[], node: WorkNode, selected: string[]) {
  const chosen = new Set(selected);
  const inputs = (node.inputs ?? []).filter((i) => !i.from || chosen.has(i.from));
  const slots = new Set(inputs.map((i) => i.slot));
  for (const from of chosen) {
    if (inputs.some((i) => i.from === from)) continue;
    const source = tasks.find((t) => t.key === from);
    if (!source) continue;
    let slot = from;
    let suffix = 1;
    while (slots.has(slot)) slot = from.slice(0, 120) + "-" + suffix++;
    slots.add(slot);
    inputs.push({ from, slot, item: source.outputs?.[0] ?? "result", purpose: source.purpose ?? "internal" });
  }
  return inputs;
}

// Inheriting a consumer after changing its producer violates the engine's plan contract.
export function editNode(plan: Plan, index: number, patch: Partial<WorkNode>): Plan {
  const tasks = plan.tasks.slice();
  const current = tasks[index];
  tasks[index] = { ...current, ...patch };
  const changed = downstream(tasks, current.key);
  return {
    ...plan,
    tasks,
    changes: plan.changes?.map((change) =>
      changed.has(change.key) && change.action === "inherit"
        ? { ...change, action: "replace", reason: text("工作约定或上游依赖已调整") }
        : change,
    ),
  };
}

export function nodeExecution(
  task: WorkNode,
  execution: Execution | undefined,
  resources: Resource[],
): Partial<WorkNode> {
  const definition = resourceFor(resources, execution)?.workflow;
  if (!definition) return { execution, workflow: undefined };
  const { workflowId, version, targetClass } = definition;
  const existing = task.workflow;
  if (
    existing &&
    existing.workflowId === workflowId &&
    existing.version === version &&
    existing.targetClass === targetClass
  )
    return { execution, workflow: existing };
  return { execution, workflow: { workflowId, version, targetClass, targetId: "", businessVersion: "", inputs: {} } };
}

export function validateSelections(plan: Plan, resources: Resource[]) {
  if (!Array.isArray(plan?.tasks) || !plan.tasks.length) throw Error(text("请先添加工作节点"));
  for (const item of plan.tasks) {
    if (!item?.execution || "mode" in item.execution) continue;
    if (plan.changes?.some((c) => c.key === item.key && c.action === "inherit")) continue;
    const selected = resourceFor(resources, item.execution);
    if (!selected || (selected.actor && item.assignee && selected.actor !== item.assignee))
      throw Error(item.title + " · " + text("请选择可用的执行资源"));
    if (
      selected.workflow &&
      (!item.workflow?.targetId.trim() ||
        !item.workflow.businessVersion.trim() ||
        (item.outputs?.length ?? 1) !== 1 ||
        item.automaticReworkLimit)
    )
      throw Error(item.title + " · " + text("工作流需要业务对象、业务版本、单项成果和零次自动返工"));
  }
}

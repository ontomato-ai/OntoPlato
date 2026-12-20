import type { PageSkillContext } from "@ontomato/contracts/page-context";

type RequestJson = (path: string, init?: RequestInit) => Promise<unknown>;
type Input = Record<string, unknown>;

// Only expose specific methods. A panel never gets the authenticated transport.
export function gewuEntry(page: PageSkillContext, request: RequestJson) {
  if (page.applicationId !== "gewu" || page.panelId !== "builtin-product-gewu-modeling"
      || page.useId !== "gewu-modeling" || page.memberPath.length) return null;
  const { applicationId, entryKey, pageKey } = page;
  const post = (path: string, body: Input) => request(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const invoke = async (operation: string, args: Input = {}) => {
    const response = await post("/api/gewu/modeling", { ...args, operation }) as { operation: string; data: Input };
    if (response.operation !== operation || !response.data) throw Error("Invalid modeling response");
    return response.data;
  };
  let pending: Promise<Input> | undefined;
  const load = () => pending ??= invoke("modeling_context").finally(() => { pending = undefined; });
  const scoped = async (ontologyId: unknown) => {
    const scope = await load();
    if (ontologyId !== scope.ontologyId) throw Error("工作稿已变化，请刷新模型。");
    return scope;
  };
  const source = async (operation: string, ontology_id: number, datasource_id: number) => {
    const scope = await scoped(ontology_id);
    return invoke(operation, { project_id: scope.projectId, ontology_id, datasource_id });
  };
  const canvasRead = async (operation: string, ontology_id: number, params: Input = {}) => {
    const scope = await scoped(ontology_id);
    return invoke(operation, { project_id: scope.projectId, ontology_id, ...params });
  };
  const conversationAgentId = async () => {
    const agents = await request("/api/assistant/agents?" + new URLSearchParams({ applicationId, entryKey, pageKey })) as {
      defaultAgentId?: string; presetAgentIds?: Record<string, string>;
    };
    return agents.defaultAgentId && agents.defaultAgentId === agents.presetAgentIds?.["gewu-modeling"]
      ? agents.defaultAgentId : null;
  };
  return Object.freeze({
    currentPage: async () => page,
    conversationAgentId,
    async composerOptions(agentId: string) {
      if (!agentId || agentId !== await conversationAgentId()) throw Error("智能体不属于当前应用");
      const [form, catalog] = await Promise.all([
        post("/api/assistant/agent-definitions/form", { target: {
          kind: "object", objectType: "platform:AgentDefinition", primaryKey: agentId,
        }, changedField: null }) as Promise<{
          values: { modelSelection?: { modelId?: string }; skills: Input[] };
          fields: { path: string; control?: { options?: {
            disabled?: boolean; label?: string; value?: { modelId?: string; reasoningLevel?: string };
          }[] } }[];
        }>,
        request("/api/assistant/agent-skills?agentTarget=" + encodeURIComponent(agentId)) as Promise<{
          skills: { skill: Input; title: string; description: string }[];
        }>,
      ]);
      const options = form.fields.find(f => f.path === "/modelSelection")?.control?.options?.filter(o => !o.disabled) ?? [];
      const key = (item: Input) => JSON.stringify([item.namespace, item.name]);
      const allowed = new Set(form.values.skills.map(key));
      const skills = catalog.skills.filter(x => allowed.has(key(x.skill))).map(({ skill, title, description }) => ({
        type: "skill", key: "skill:" + key(skill), id: skill.name, label: title || skill.name,
        subtitle: description, metadata: { skill },
      }));
      return { skills, selection: form.values.modelSelection?.modelId ?? null,
        models: [...new Set(options.flatMap(o => o.value?.modelId ? [o.value.modelId] : []))],
        domainDefault: options.find(o => !o.value?.modelId && !o.value?.reasoningLevel)?.label,
        loaded: !!form.values.modelSelection && !!options.length };
    },
    async readDataSources() {
      const { projectId, ontologyId, sources, modelingScope, sessionDrafts } = await load();
      return { projectId, ontologyId, sources, modelingScope, sessionDrafts };
    },
    readLayout: (id: number, view_key: string) => canvasRead("read_graph_layout", id, { view_key }),
    readCompositionDrafts: (id: number) => canvasRead("read_composition_drafts", id),
    readModelingScope: async () => (await load()).modelingScope,
    async readCanvasProject() {
      const { projectId, projectName } = await load();
      return { id: projectId, name: projectName };
    },
    readPermissionSnapshot: async () => (await load()).permissions,
    readMappings: async (id: number) => canvasRead("read_field_mappings", id),
    readOntologyModel: async (id: number) => canvasRead("read_ontology_model", id),
    readWizardDraft: (id: number, datasource: number) => source("manual_modeling_draft", id, datasource),
    directMappingProposal: (args: { ontology_id: number; datasource_id: number }) =>
      source("direct_mapping_proposal", args.ontology_id, args.datasource_id),
  });
}

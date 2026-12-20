import { describe, expect, it, vi } from "vitest";
import { gewuEntry } from "../host/gewu-entry";

const page = {
  applicationId: "gewu", entryKey: "gewu-modeling", pageKey: "gewu-modeling", useId: "gewu-modeling",
  panelId: "builtin-product-gewu-modeling", memberPath: [], path: "/applications/gewu",
};

describe("registered modeling page", () => {
  it("does not provide the client to another placement or expose arbitrary HTTP", () => {
    const request = vi.fn();
    for (const key of ["applicationId", "panelId", "useId"]) {
      expect(gewuEntry({ ...page, [key]: "other" }, request)).toBeNull();
    }
    const entry = gewuEntry(page, request)!;
    expect(entry).not.toHaveProperty("request");
    expect(entry).not.toHaveProperty("applyModelingDraft");
    expect(request).not.toHaveBeenCalled();
  });

  it("uses only the authorized application default and not the first visible agent", async () => {
    const request = vi.fn().mockResolvedValueOnce({ defaultAgentId: "shared" })
      .mockResolvedValueOnce({ defaultAgentId: "mine", presetAgentIds: { "gewu-modeling": "mine" } });
    const entry = gewuEntry(page, request)!;
    expect(await entry.conversationAgentId()).toBeNull();
    expect(await entry.conversationAgentId()).toBe("mine");
    expect(request.mock.calls[0][0]).toContain("entryKey=gewu-modeling");
  });

  it("loads model choices and selected skills from the platform's built-in agent form", async () => {
    const defaultSkill = { namespace: { kind: "platform" }, name: "gewu-ontology-modeling" };
    const form = {
      values: { modelSelection: { modelId: null }, skills: [defaultSkill] },
      fields: [{ path: "/modelSelection", control: { options: [
        { label: "Follow the domain default: ontoplato-chat", value: { modelId: null }, disabled: false },
        { label: "ontoplato-chat", value: { modelId: "ontoplato-chat" }, disabled: false },
        { label: "other-chat", value: { modelId: "other-chat" }, disabled: false },
        { label: "disabled-chat", value: { modelId: "disabled-chat" }, disabled: true },
      ] } }],
    };
    const catalog = { skills: [
      { skill: defaultSkill, title: "本体建模", description: "建模能力" },
      { skill: { namespace: { kind: "platform" }, name: "unbound" }, title: "未绑定技能", description: "不可展示" },
    ] };
    const request = vi.fn(async (path, init) => {
      if (path.startsWith("/api/assistant/agents?")) return { defaultAgentId: "mine", presetAgentIds: { "gewu-modeling": "mine" } };
      if (path === "/api/assistant/agent-definitions/form") return form;
      if (path.startsWith("/api/assistant/agent-skills?")) return catalog;
      throw Error("Unexpected platform read");
    });
    const entry = gewuEntry(page, request)!;
    await expect(entry.composerOptions("mine")).resolves.toEqual({
      skills: [{ type: "skill", key: 'skill:[{"kind":"platform"},"gewu-ontology-modeling"]',
        id: "gewu-ontology-modeling", label: "本体建模", subtitle: "建模能力", metadata: { skill: defaultSkill } }],
      selection: null,
      models: ["ontoplato-chat", "other-chat"],
      domainDefault: "Follow the domain default: ontoplato-chat",
      loaded: true,
    });
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("shares concurrent reads, refuses stale models and forwards only the named inputs", async () => {
    const request = vi.fn(async (path, init) => {
      expect(path).toBe("/api/gewu/modeling");
      const { operation } = JSON.parse(init.body);
      if (operation === "modeling_context")
        return { operation, data: { projectId: 3, ontologyId: 8, sources: [], modelingScope: { loaded: true },
          permissions: { project_permissions: {} }, sessionDrafts: false } };
      return { operation, data: { operation, projectId: 3, ontologyId: 8 } };
    });
    const entry = gewuEntry(page, request)!;
    const [sources, permissions] = await Promise.all([entry.readDataSources(), entry.readPermissionSnapshot()]);
    expect(request).toHaveBeenCalledTimes(1);
    expect(sources).not.toHaveProperty("model");
    expect(sources).not.toHaveProperty("mappings");
    expect(permissions).toEqual({ project_permissions: {} });
    await entry.readOntologyModel(8);
    await entry.readMappings(8);
    await expect(entry.readWizardDraft(7, 2)).rejects.toThrow("工作稿已变化");
    await entry.directMappingProposal({ ontology_id: 8, datasource_id: 2 });
    const bodies = request.mock.calls.map(([, init]) => JSON.parse(init.body));
    expect(bodies.some(body => body.operation === "read_ontology_model" && body.project_id === 3 && body.ontology_id === 8)).toBe(true);
    expect(bodies.some(body => body.operation === "read_field_mappings" && body.project_id === 3 && body.ontology_id === 8)).toBe(true);
    expect(request).toHaveBeenCalledTimes(8);
    expect(JSON.parse(request.mock.calls[7][1].body)).toEqual({
      project_id: 3, ontology_id: 8, datasource_id: 2, operation: "direct_mapping_proposal",
    });
  });
});

import type { AnalysisAgentSkillReference } from "@ontomato/contracts/skills";
import type { AssistantAgentInput } from "@ontomato/contracts/assistant-chat";
import {
  runtimeSkillKey,
  runtimeSkillSelectionSchema,
  type RuntimeSkillRef,
} from "@ontomato/contracts/agent-runtime-skills";
import { extractAgentReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import { readStoredProductUsedBy, upsertStoredProduct } from "../../infrastructure/product-storage-client";
import { HttpError, toErrorMessage } from "../../utils/errors";
import { assistantStore, storedAgentDefinitionFromRow } from "./store";

export interface AgentSkillReferenceSummary {
  id: string;
  name: string;
}

export class AgentSkillReferenceCleanupError extends Error {
  constructor(
    readonly skillId: string,
    readonly cleanedAgents: readonly AgentSkillReferenceSummary[],
    readonly failedAgent: AgentSkillReferenceSummary,
    readonly reason: string,
  ) {
    super(`Failed to remove skill '${skillId}' from agent '${failedAgent.name}': ${reason}`);
    this.name = "AgentSkillReferenceCleanupError";
  }
}

export function resolveAssistantSkillReferences(
  skills: AssistantAgentInput["skills"],
  domainId: string,
) {
  return skills.map((skill) => {
    if (
      skill.namespace.kind === "domain" &&
      skill.namespace.domainId !== undefined &&
      skill.namespace.domainId !== domainId
    )
      throw new HttpError(400, "Skill is not in this domain's catalogue", "SKILL_NOT_FOUND");
    return runtimeSkillSelectionSchema.parse({
      ...skill,
      namespace:
        skill.namespace.kind === "domain"
          ? { kind: "domain", domainId }
          : skill.namespace,
    });
  });
}

export async function listAnalysisAgentSkillReferences(
  domainId: string,
  skill: RuntimeSkillRef,
): Promise<AnalysisAgentSkillReference[]> {
  if (skill.namespace.kind === "domain") {
    const usedBy = await readStoredProductUsedBy({
      domainId,
      targetKind: "SKILL",
      targetId: skill.name,
      allDomains: false,
    });
    return usedBy.agents.map(({ id, name }) => ({
      id,
      name,
      usesAnalysis: true,
      usesVisualization: false,
    }));
  }
  const targetKey = runtimeSkillKey(skill);
  const agents = await assistantStore.channelAgents(domainId);
  return agents
    .filter(agent => agent.skills.some(ref => runtimeSkillKey(ref) === targetKey))
    .map(({ id, name }) => ({ id, name, usesAnalysis: true, usesVisualization: false }));
}

export async function removeAnalysisAgentSkillReferences(
  domainId: string,
  skillId: string,
): Promise<number> {
  const usedBy = await readStoredProductUsedBy({
    domainId,
    targetKind: "SKILL",
    targetId: skillId,
    allDomains: false,
  });
  const cleanedAgents: AgentSkillReferenceSummary[] = [];
  for (const ref of usedBy.agents) {
    const agent = await assistantStore.findAgent(ref.id, domainId);
    if (!agent) continue;
    const nextSkills = agent.skills.filter(
      skill => !(skill.namespace.kind === "domain" && skill.name === skillId),
    );
    if (nextSkills.length === agent.skills.length) continue;
    const nextDef = {
      ...storedAgentDefinitionFromRow(agent),
      skills: nextSkills,
    };
    const agentLabel = agent.name || ref.name || agent.id;
    try {
      await upsertStoredProduct({
        domainId,
        kind: "AGENT",
        id: agent.id,
        ownerId: agent.owner_id,
        name: nextDef.name,
        status: nextDef.enabled ? "ACTIVE" : "DISABLED",
        expectedRevision: agent.revision ?? null,
        definition: nextDef as unknown as Record<string, unknown>,
        references: extractAgentReferenceEdges(nextDef),
      });
      cleanedAgents.push({ id: agent.id, name: agentLabel });
    } catch (error) {
      throw new AgentSkillReferenceCleanupError(
        skillId,
        cleanedAgents,
        { id: agent.id, name: agentLabel },
        toErrorMessage(error),
      );
    }
  }
  return cleanedAgents.length;
}

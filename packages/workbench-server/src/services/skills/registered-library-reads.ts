import { panelReadParameterSchemas } from "@ontomato/contracts/panel-projection";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { skillEditorAccessDecisionSchema, skillEditorAccessRequestSchema } from "@ontomato/contracts/skill-editor-access";
import { SKILL } from "@ontomato/contracts/platform-object-types";
import { z } from "zod";
import { HttpError } from "../../utils/errors";
import { agentObject } from "../assistant/authorization";
import { readSkillTargetAgent } from "../assistant/definitions";
import { ownerReadRegistration, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { createSkillReadAdapter, type SkillResolveRequest } from "./panel-reads";
import { readSkillView } from "./view";

const skillLibraryAccessCall = { type: SKILL, name: "count", parameters: {} };

export const skillDataReadRegistrations: RegisteredDataReadRegistration[] = [
  ...(["count", "query", "record", "files", "file"] as const).map(method =>
    ownerReadRegistration(SKILL, method, ({ owner, credentials, selection: { primaryKey }, params }) => ({
      call: skillLibraryAccessCall,
      async present(payload: unknown) {
        z.literal(true).parse(payload);
        const reads = createSkillReadAdapter(owner, credentials, undefined, await readSkillView(owner.domainId, credentials));
        if (method === "count") return reads.count();
        if (method === "query") return reads.query(params);
        return reads[method](primaryKey!, params);
      },
    }))),
  ...(["options", "resolve"] as const).map(method =>
    ownerReadRegistration(SKILL, method, async ({ owner, credentials, params }) => {
      const agentTarget = panelReadParameterSchemas.agentSkillTarget.parse(params.agentTarget);
      // The retriever is defined by the ontology service, not stored here; its policy facts are its fixed ones.
      const retriever = agentTarget === RETRIEVAL_AGENT_ID;
      const stored = agentTarget === "draft" || retriever ? undefined : await readSkillTargetAgent(agentTarget, owner);
      const target = retriever ? agentObject({ id: agentTarget, domain_id: owner.domainId, owner_id: null })
        : stored && agentObject(stored.agent);
      const parameters = skillEditorAccessRequestSchema.parse({ agentTarget, ...target });
      // A system agent holds skills reserved for system agents; they are its own, not unavailable to it.
      const systemAgent = retriever || (stored?.systemAgent ?? false);
      return {
        call: { type: SKILL, name: "editorAccess", parameters },
        present(payload: unknown) {
          const decision = skillEditorAccessDecisionSchema.parse(payload);
          if (!decision.allowed) throw new HttpError(403, decision.reason ?? "", decision.code ?? undefined);
          const reads = createSkillReadAdapter(owner, credentials);
          return method === "options" ? reads.options()
            : reads.resolve({ values: params.values as SkillResolveRequest["values"], systemAgent });
        },
      };
    })),
];

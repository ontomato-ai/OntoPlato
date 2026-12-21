import { panelReadParameterSchemas } from "@ontomato/contracts/panel-projection";
import { skillEditorAccessDecisionSchema, skillEditorAccessRequestSchema } from "@ontomato/contracts/skill-editor-access";
import { SKILL } from "@ontomato/contracts/platform-object-types";
import { z } from "zod";
import { HttpError } from "../../utils/errors";
import { agentObject } from "../assistant/authorization";
import { readSkillTargetAgent } from "../assistant/definitions";
import {
  isSystemAgentKind,
  systemAgentBuiltInSkills,
  systemAgentLockedSkillKeys,
} from "../assistant/system-agent-policy";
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
      const stored = agentTarget === "draft" ? undefined : await readSkillTargetAgent(agentTarget, owner);
      const target = stored && agentObject(stored.agent);
      const parameters = skillEditorAccessRequestSchema.parse({ agentTarget, ...target });
      const systemAgent = stored?.systemAgent ?? false;
      const lockedSkillKeys = stored && isSystemAgentKind(stored.agent.kind)
        ? systemAgentLockedSkillKeys(await systemAgentBuiltInSkills(stored.agent.kind, credentials.locale))
        : undefined;
      return {
        call: { type: SKILL, name: "editorAccess", parameters },
        present(payload: unknown) {
          const decision = skillEditorAccessDecisionSchema.parse(payload);
          if (!decision.allowed) throw new HttpError(403, decision.reason ?? "", decision.code ?? undefined, undefined, {
            source: "java", params: decision.params,
          });
          const reads = createSkillReadAdapter(owner, credentials);
          const agentKind = stored?.agent.kind;
          return method === "options"
            ? reads.options({ agentKind, lockedSkillKeys })
            : reads.resolve({ values: params.values as SkillResolveRequest["values"], agentKind, systemAgent, lockedSkillKeys });
        },
      };
    })),
];

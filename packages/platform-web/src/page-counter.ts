import { onScopeDispose, provide, ref, watch } from "vue";
import type { Router } from "vue-router";
import type { AgentHostAgent } from "@ontomato/contracts/agent-host";
import { pageCounterKey, type PageCounter } from "@ontomato/agent-shell-ui";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import { createAssistantClient, createPreviewAssistantClient } from "@ontomato/platform-core/assistant-host";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import { readRememberedAgent, readRememberedSession } from "./features/workbench/remembered-agent";
import { encodeHandoffSkills } from "./features/workbench/handoff-skills";

/*
 * The one counter a page at its own address sends to (DESIGN.md "Applications and shells"): its agents, the agent this
 * tab last used, and the address that opens the conversation with the page beside it. The pages themselves only show
 * the platform's composer and hand over the message. The platform's layout provides it to the pages under it.
 */
export function providePlatformPageCounter(router: Router) {
  /** Read when a page shows its composer, once per page load: the platform's own pages do not read agents at startup. */
  let counterAgents: Promise<readonly AgentHostAgent[]> | null = null;
  let handoffEpoch = 0;
  let stopPendingNavigation: (() => void) | null = null;
  onScopeDispose(() => {
    stopPendingNavigation?.();
    stopPendingNavigation = null;
  });

  /**
   * Pushes the chat route only while `epoch` remains the latest handoff, including right before commit
   * (after async route admission guards pass) via `router.beforeResolve`.
   */
  async function pushIfCurrent(
    epoch: number,
    query: Record<string, string>,
    matches: (to: { path: string; query: Record<string, unknown> }) => boolean,
  ): Promise<{ aborted: boolean; failure: unknown }> {
    if (epoch !== handoffEpoch) return { aborted: true, failure: undefined };
    stopPendingNavigation?.();
    let aborted = false;
    const stop = typeof router.beforeResolve === "function"
      ? router.beforeResolve((to) => {
        if (epoch !== handoffEpoch && matches(to)) {
          aborted = true;
          return false;
        }
      })
      : null;
    stopPendingNavigation = stop;
    try {
      const failure = await router.push({ path: platformRoutes.chat.path, query });
      return { aborted: aborted || epoch !== handoffEpoch, failure };
    } finally {
      stop?.();
      if (stopPendingNavigation === stop) stopPendingNavigation = null;
    }
  }

  const availableSkillsClient = createAssistantClient();
  const availableSkillsRevision = ref(0);
  watch(workbenchI18n().global.locale, () => {
    availableSkillsRevision.value++;
  });

  provide(pageCounterKey, {
    agents: () =>
      (counterAgents ??= createAssistantClient()
        .listAgents()
        .then((list) => list.filter((agent) => agent.enabled))),
    availableSkills: (agentId) => availableSkillsClient.listAvailableSkills(agentId),
    availableSkillsRevision,
    // The page's own skill, read from the same directory the conversation's composer reads beside it: a page's refusal
    // (no mapping for this reader, or a registered default that is gone) goes back to the page as what it is.
    pageAgents: (page) => createAssistantClient().listPageAgents(page),
    preferredAgentId: ref(readRememberedAgent()),
    supersede() {
      handoffEpoch++;
    },
    async ask(agentId, text, page, requested, attachments, referencedSkills) {
      const epoch = ++handoffEpoch;
      // Files cannot travel in the address: a message carrying them is sent from here, in a new conversation.
      const submittedIds = attachments?.items.length ? new Set(attachments.items.map((item) => item.id)) : null;
      const skillRefs = referencedSkills?.length ? [...referencedSkills] : undefined;
      const entry = requested ?? (submittedIds ? { submit: true as const, newSession: true } : undefined);
      if (entry?.submit) {
        // A preview's entry opens a conversation of its own, as the preview's, so every run in it runs as the preview.
        const client = entry.preview ? createPreviewAssistantClient() : createAssistantClient();
        const held = entry.newSession || entry.preview ? null : readRememberedSession(agentId);
        let sessionId: string | null = null;
        if (held) {
          const exists = await client.listSessions(agentId, null).then(result => result.sessions.some(session => session.id === held));
          if (epoch !== handoffEpoch) return false;
          if (exists) sessionId = held;
        }
        if (!sessionId) {
          sessionId = (await client.createSession(agentId)).id;
          if (epoch !== handoffEpoch) return false;
        }
        const files = submittedIds
          ? await attachments!.upload((file, name) => client.uploadInput(sessionId, file, name), sessionId, submittedIds)
          : undefined;
        if (epoch !== handoffEpoch) return false;
        await client.send(sessionId, {
          message: text, ...(files && { attachments: files }), ...(skillRefs ? { referencedSkills: skillRefs } : {}),
          ...(entry.pageSkill ? { pageSkillContext: entry.pageSkill } : {}),
        });
        if (submittedIds) attachments!.clear(submittedIds);
        // Once the conversation accepted the message, navigation failure no longer decides whether the input may clear,
        // unless a newer entry superseded this handoff before navigation committed.
        const { aborted } = await pushIfCurrent(
          epoch,
          { agentId, sessionId, ...(page ? { page } : {}) },
          (to) => to.path === platformRoutes.chat.path && to.query.sessionId === sessionId,
        ).catch(() => ({ aborted: epoch !== handoffEpoch }));
        return !aborted;
      }
      // Skill references go with the text through the workbench's own handoff, which continues the agent's conversation
      // with this page beside it and sends them with the page's context: they never force a conversation of their own.
      const skills = skillRefs ? encodeHandoffSkills(skillRefs) : undefined;
      const { aborted, failure } = await pushIfCurrent(
        epoch,
        { agentId, prompt: text, ...(page ? { page } : {}), ...(skills ? { skills } : {}) },
        (to) => to.path === platformRoutes.chat.path && to.query.prompt === text,
      );
      if (aborted || failure) return false;
      const current = router.currentRoute.value;
      const single = (value: unknown) => Array.isArray(value) ? value[0] : value;
      return current.path === platformRoutes.chat.path
        && single(current.query.agentId) === agentId
        && single(current.query.prompt) === text
        && (page ? single(current.query.page) === page : current.query.page === undefined)
        && single(current.query.skills) === skills;
    },
  } satisfies PageCounter);
}

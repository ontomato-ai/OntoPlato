import { inject, type InjectionKey, type Ref } from "vue";
import type { AgentHostAgent } from "@ontomato/contracts/agent-host";
import type { PageSkillContext } from "@ontomato/contracts/page-context";
import type { PageAgents } from "./host";
import type { AttachmentTray } from "./composer-attachments";
import type { AgentAvailableSkill, RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";

/**
 * The page's way back to the one counter (DESIGN.md "Applications and shells"): a page at its own address puts the same
 * composer at its foot as the conversation does, and a message written there goes to the agent platform with the page it
 * was written on. The platform's assembly provides this; a page only asks for it, so no page owns a second input box or
 * imports the counter's own code.
 */
export interface PageCounter {
  /** The agents the account may talk to in the counter; read when a page shows its composer. */
  agents(): Promise<readonly AgentHostAgent[]>;
  /**
   * The page's own candidates: with the page's skill declaration, the agents that carry it and the page's registered
   * default, read from the same directory the conversation's composer reads beside the page. A page without a
   * declaration has no candidates of its own and offers `agents()`.
   *
   * A refusal (the reader holds no mapping for the page, or the page's registered default is gone) is the page's
   * configuration error and is not replaced by another agent.
   */
  pageAgents(page: PageSkillContext): Promise<Omit<PageAgents, "agents"> & { agents: readonly AgentHostAgent[] }>;
  /** The skills one agent currently offers the reader, localized by the host. */
  availableSkills?(agentId: string): Promise<AgentAvailableSkill[]>;
  /** Increases when the skills' localized text may have changed even though their agent did not. */
  availableSkillsRevision?: Readonly<Ref<number>>;
  /** The agent the counter last used, when the reader may still use it. */
  preferredAgentId: Readonly<Ref<string | null>>;
  /**
   * Sends the page's message to the counter, optionally carrying the page's address so the same page opens beside the
   * conversation. Omitting `page` opens the conversation directly without docking a side page. `entry.preview` sends it
   * in a new conversation opened as the preview's. A message carrying `attachments` is sent from here, in a new
   * conversation unless `entry` says otherwise, since files cannot travel in the address; the tray is cleared once it went.
   * Skill references (runtime identities only) go with the text: through the counter's own handoff, which continues the
   * agent's conversation with the page beside it, or with a direct send when `entry` or files ask for one. They never
   * force a conversation of their own.
   * Resolving `false` means the counter did not take the text because its navigation was cancelled; rejection means the
   * send or handoff failed. Any other completion means the counter accepted the text.
   */
  ask(
    agentId: string, text: string, page?: string,
    entry?: { submit: true; newSession?: boolean; pageSkill?: PageSkillContext; preview?: true },
    attachments?: AttachmentTray,
    referencedSkills?: RuntimeSkillRef[],
  ): void | boolean | Promise<void | boolean>;
  /** Invalidates any in-flight `ask` handoff so its late completion does not navigate away from a newer entry. */
  supersede?(): void;
}

export const pageCounterKey: InjectionKey<PageCounter> = Symbol("page-counter");

/** The counter a page at its own address sends to, or null where the assembly provides none. */
export function usePageCounter(): PageCounter | null {
  return inject(pageCounterKey, null);
}

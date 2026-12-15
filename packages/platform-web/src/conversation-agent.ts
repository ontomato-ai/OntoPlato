import { ref, type InjectionKey, type Ref } from "vue";

/** The agent a conversation is talking to, and the application the conversation belongs to. */
export interface ConversationAgent {
  applicationId: string;
  agentId: string;
}

/** A conversation's hold on what it reports: it updates its agent while shown and lets go when it leaves. */
export interface ConversationAgentReport {
  update(agentId: string | null): void;
  release(): void;
}

/**
 * How a conversation on the page tells the shell which agent it is talking to, so the rail can mark that agent. Only
 * the conversation that holds the report can change or clear it; a conversation that already left cannot clear what a
 * newer one reported.
 */
export interface ConversationAgentChannel {
  claim(applicationId: string): ConversationAgentReport;
}

export const conversationAgentKey: InjectionKey<ConversationAgentChannel> = Symbol("conversation-agent");

export function createConversationAgentChannel(): { channel: ConversationAgentChannel; current: Readonly<Ref<ConversationAgent | null>> } {
  const current = ref<ConversationAgent | null>(null);
  let holder: symbol | null = null;
  return {
    current,
    channel: {
      claim(applicationId) {
        const self = Symbol(applicationId);
        holder = self;
        current.value = null;
        return {
          update(agentId) {
            if (holder !== self) return;
            current.value = agentId ? { applicationId, agentId } : null;
          },
          release() {
            if (holder !== self) return;
            holder = null;
            current.value = null;
          },
        };
      },
    },
  };
}

import { onScopeDispose, ref, shallowRef, watch, type Ref } from "vue";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { PageSkillContext } from "@ontomato/contracts/page-context";
import type { AttachmentTray } from "./composer-attachments";
import type { PageComposerRequest } from "./page-composer-entry";
import type { PageCounter } from "./page-counter";
import type { AgentReferencedSkills, RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { displayRuntimeSkillRefs } from "./referenced-skills";

/**
 * Parameters captured from a panel's conversation entry. They belong strictly to that entry's text and
 * resolved target agent: replacing the text or selecting another agent drops them back to a plain send.
 */
export interface BoundEntryParams {
  readonly text: string | null;
  readonly draftText?: string;
  readonly agentId: string;
  readonly newSession: boolean;
  readonly preview: boolean;
  readonly submit: boolean;
}

export type PageCounterEntryOptions = NonNullable<Parameters<PageCounter["ask"]>[3]>;

/**
 * Merges unsent programmatic text into the current draft without replacing or duplicating what the reader
 * already wrote.
 */
export function mergeUnsentDraft(current: string, text: string): string {
  if (!current) return text;
  if (current === text || current.endsWith(`\n\n${text}`)) return current;
  return `${current}\n\n${text}`;
}

/** Builds a bound entry record from an admitted `PageComposerRequest` and its resolved target agent. */
export function bindEntryParams(request: PageComposerRequest, agentId: string): BoundEntryParams {
  return {
    text: request.prefill?.trim() || null,
    agentId,
    newSession: request.newSession === true,
    preview: request.preview === true,
    submit: request.submit === true,
  };
}

/**
 * Resolves the `PageCounter.ask` entry options for one submission based on the submitted text and target agent.
 * Matching uses the submitted text directly so draft clearing can never drop entry parameters on retry.
 */
export function resolveEntryAskOptions(
  bound: BoundEntryParams | null,
  params: {
    agentId: string;
    submittedText: string;
    entryAutoSubmit: boolean;
    pageSkill?: PageSkillContext;
  },
): PageCounterEntryOptions | undefined {
  const submitted = params.submittedText.trim();
  const matched = bound
    && bound.agentId === params.agentId
    && (
      params.entryAutoSubmit
      || bound.text === null
      || submitted === bound.text
      || (bound.draftText !== undefined && submitted === bound.draftText)
    )
    ? bound
    : null;
  if (!params.entryAutoSubmit && !matched?.submit && !matched?.newSession && !matched?.preview) {
    return undefined;
  }
  return {
    submit: true as const,
    newSession: matched?.newSession === true || matched?.preview === true,
    pageSkill: params.pageSkill,
    ...(matched?.preview ? { preview: true as const } : {}),
  };
}

export interface UsePageEntrySenderOptions {
  counter: () => PageCounter | null;
  agentId: Readonly<Ref<string | null>>;
  page: () => string | undefined;
  pageSkill: () => PageSkillContext | undefined;
  disabled?: () => boolean;
}

/**
 * Single owner of draft preservation, entry parameter binding, target-agent settlement guards, and structured
 * send failure state shared by `PageComposer` and inline `ConversationEntry`.
 */
export function usePageEntrySender(options: UsePageEntrySenderOptions) {
  const draft = ref("");
  const referencedSkills = ref<AgentReferencedSkills>([]);
  const asking = ref(false);
  const sendError = shallowRef<PlatformErrorBody | null>(null);
  let entryParams: BoundEntryParams | null = null;
  let sendSeq = 0;

  // Switching to another agent invalidates any in-flight send for the previous agent so a late failure
  // or navigation can never write an error, merge unsent text, or navigate away from the newly selected agent.
  watch(options.agentId, (next, previous) => {
    if (next === previous) return;
    if (asking.value) options.counter()?.supersede?.();
    sendSeq++;
    asking.value = false;
    sendError.value = null;
    if (entryParams && entryParams.agentId !== next) {
      entryParams = null;
    }
  }, { flush: "sync" });

  onScopeDispose(() => {
    if (asking.value) options.counter()?.supersede?.();
  });

  function reset() {
    if (asking.value) options.counter()?.supersede?.();
    sendSeq++;
    asking.value = false;
    sendError.value = null;
    entryParams = null;
    referencedSkills.value = [];
  }

  /**
   * Gives a failed submission back to the box only while the reader has not begun another one: the box still shows the
   * submitted text (or nothing) and holds no chips. Text typed or chips picked while the message was on its way stay.
   */
  function restoreSubmission(text: string, draftBeforeSend: string, skills: AgentReferencedSkills | undefined) {
    if ((draft.value && draft.value !== text) || referencedSkills.value.length) return;
    draft.value = draftBeforeSend || text;
    if (skills?.length) referencedSkills.value = [...skills];
  }

  function bindEntry(request: PageComposerRequest, agentId: string) {
    // Opening a new entry supersedes any in-flight send and drops any previous entry's hidden flags
    // (such as preview) without touching text already in the composer.
    if (asking.value) options.counter()?.supersede?.();
    sendSeq++;
    asking.value = false;
    sendError.value = null;
    entryParams = bindEntryParams(request, agentId);
  }

  async function submit(
    text: string,
    submitOptions: { entryAutoSubmit?: boolean; tray?: AttachmentTray; referencedSkills?: RuntimeSkillRef[] } = {},
  ): Promise<boolean> {
    const counter = options.counter();
    const targetAgent = options.agentId.value;
    if (options.disabled?.() || !counter || !targetAgent || asking.value) return false;
    const entryAutoSubmit = submitOptions.entryAutoSubmit === true;
    const attachments = submitOptions.tray?.items.length ? submitOptions.tray : undefined;
    const wireSkills = submitOptions.referencedSkills?.length ? [...submitOptions.referencedSkills] : undefined;
    const sentSkills = wireSkills ? displayRuntimeSkillRefs(wireSkills, undefined, referencedSkills.value) : undefined;
    const seq = ++sendSeq;
    const stillCurrent = () => seq === sendSeq && options.agentId.value === targetAgent;
    const draftBeforeSend = draft.value;

    if (!entryAutoSubmit && !draft.value) draft.value = text;
    sendError.value = null;
    asking.value = true;
    try {
      const entryOptions = resolveEntryAskOptions(entryParams, {
        agentId: targetAgent,
        submittedText: text,
        entryAutoSubmit,
        pageSkill: options.pageSkill(),
      });
      // Any submission that no longer matches the bound entry consumes and clears it so a failed
      // replacement send can never later resurrect the discarded entry parameters.
      if (!entryOptions && entryParams) {
        entryParams = null;
      }
      const page = options.page();
      // Keep the host callback's long-standing argument shape unchanged unless the new reference list is present.
      const accepted = await (wireSkills
        ? counter.ask(targetAgent, text, page, entryOptions, attachments, wireSkills)
        : attachments
          ? counter.ask(targetAgent, text, page, entryOptions, attachments)
          : entryOptions
            ? counter.ask(targetAgent, text, page, entryOptions)
            : counter.ask(targetAgent, text, page));
      if (!stillCurrent()) return false;
      if (accepted === false) {
        if (entryAutoSubmit) {
          // Programmatic text joins the draft as it stands now, never the one from before the send.
          const merged = mergeUnsentDraft(draft.value, text);
          draft.value = merged;
          if (entryParams) entryParams = { ...entryParams, draftText: merged.trim() };
        } else {
          restoreSubmission(text, draftBeforeSend, sentSkills);
        }
        return false;
      }
      if (!entryAutoSubmit && draft.value === text) draft.value = "";
      entryParams = null;
      return true;
    } catch (reason) {
      if (stillCurrent()) {
        sendError.value = platformErrorBodyFromCaught(reason, "SEND_FAILED");
        if (entryAutoSubmit) {
          // Programmatic text joins the draft as it stands now, never the one from before the send.
          const merged = mergeUnsentDraft(draft.value, text);
          draft.value = merged;
          if (entryParams) entryParams = { ...entryParams, draftText: merged.trim() };
        } else {
          restoreSubmission(text, draftBeforeSend, sentSkills);
        }
      }
      return false;
    } finally {
      if (stillCurrent()) asking.value = false;
    }
  }

  return {
    draft,
    referencedSkills,
    asking,
    sendError,
    reset,
    bindEntry,
    submit,
  };
}

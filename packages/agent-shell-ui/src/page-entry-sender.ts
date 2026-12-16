import { onScopeDispose, ref, shallowRef, watch, type Ref } from "vue";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { PageSkillContext } from "@ontomato/contracts/page-context";
import type { AttachmentTray } from "./composer-attachments";
import type { PageComposerRequest } from "./page-composer-entry";
import type { PageCounter } from "./page-counter";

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

/** Removes previously merged unsent text when the draft has not been edited since that failure. */
export function stripUnsentDraft(current: string, text: string | null, draftText?: string): string {
  if (!text || !draftText || current.trim() !== draftText) return current;
  if (current.trim() === text) return "";
  const trimmedEnd = current.trimEnd();
  const suffix = `\n\n${text}`;
  return trimmedEnd.endsWith(suffix) ? trimmedEnd.slice(0, -suffix.length) : current;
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
  }

  function bindEntry(request: PageComposerRequest, agentId: string) {
    // Opening a new entry supersedes any in-flight send so its late failure or navigation cannot clobber
    // the new entry's draft, and strips an unedited failed preview draft when switching to a live entry.
    const previous = entryParams;
    if (asking.value) options.counter()?.supersede?.();
    sendSeq++;
    asking.value = false;
    sendError.value = null;
    if (previous?.preview && !request.preview) {
      draft.value = stripUnsentDraft(draft.value, previous.text, previous.draftText);
    }
    entryParams = bindEntryParams(request, agentId);
  }

  async function submit(
    text: string,
    submitOptions: { entryAutoSubmit?: boolean; tray?: AttachmentTray } = {},
  ): Promise<boolean> {
    const counter = options.counter();
    const targetAgent = options.agentId.value;
    if (options.disabled?.() || !counter || !targetAgent || asking.value) return false;
    const entryAutoSubmit = submitOptions.entryAutoSubmit === true;
    const attachments = submitOptions.tray?.items.length ? submitOptions.tray : undefined;
    const seq = ++sendSeq;
    const stillCurrent = () => seq === sendSeq && options.agentId.value === targetAgent;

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
      const accepted = attachments
        ? await counter.ask(targetAgent, text, page, entryOptions, attachments)
        : entryOptions
          ? await counter.ask(targetAgent, text, page, entryOptions)
          : await counter.ask(targetAgent, text, page);
      if (!stillCurrent()) return false;
      if (accepted === false) {
        if (entryAutoSubmit) {
          const merged = mergeUnsentDraft(draft.value, text);
          draft.value = merged;
          if (entryParams) entryParams = { ...entryParams, draftText: merged.trim() };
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
          const merged = mergeUnsentDraft(draft.value, text);
          draft.value = merged;
          if (entryParams) entryParams = { ...entryParams, draftText: merged.trim() };
        }
      }
      return false;
    } finally {
      if (stillCurrent()) asking.value = false;
    }
  }

  return {
    draft,
    asking,
    sendError,
    reset,
    bindEntry,
    submit,
  };
}

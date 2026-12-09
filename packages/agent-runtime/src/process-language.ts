/** Hosts resolve the edition's UI locale before admission; user text never selects process language. */
export function processLanguageInstruction(language: string): string {
  const names: Record<string, string> = {
    en: "English", "zh-CN": "Simplified Chinese", zh: "Simplified Chinese",
    "zh-TW": "Traditional Chinese", ja: "Japanese", ar: "Arabic", fr: "French",
    de: "German", it: "Italian",
  };
  const name = names[language] ?? "English";
  return `Process display language: ${name}. Write all user-visible progress notes, planning explanations and reasoning/thinking text in ${name}, including delegated work. Follow this process language even when the question, skill instructions or tool output use another language. Preserve object names, quoted source values, code and identifiers as written. This rule concerns process text; retain the agent's answer-language instructions for the final answer.`;
}

const notViewingSessionMessages: Record<string, string> = {
  en: "Please return to the page and try again.",
  "zh-CN": "请回到页面再试",
  zh: "请回到页面再试",
  "zh-TW": "請回到頁面再試",
  ja: "ページに戻ってからもう一度お試しください。",
  ar: "يرجى العودة إلى الصفحة والمحاولة مرة أخرى.",
  fr: "Veuillez revenir sur la page et réessayer.",
  de: "Bitte kehren Sie zur Seite zurück und versuchen Sie es erneut.",
  it: "Torna alla pagina e riprova.",
};

/** Localized run error shown when a live page tool reports `not_viewing_session` or `view_unavailable`. */
export function notViewingSessionMessage(language: string): string {
  return notViewingSessionMessages[language]
    ?? (language.toLowerCase().startsWith("zh") ? notViewingSessionMessages["zh-CN"]! : notViewingSessionMessages.en!);
}

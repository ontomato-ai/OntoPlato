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

type LocalizedText = Readonly<Record<"en" | "zh-CN" | "zh-TW" | "ja" | "ar" | "fr" | "de" | "it", string>>;

/** Picks the admitted UI language; other Chinese tags read Simplified Chinese, anything else English. */
function localized(texts: LocalizedText, language: string): string {
  return texts[language as keyof LocalizedText]
    ?? (language.toLowerCase().startsWith("zh") ? texts["zh-CN"] : texts.en);
}

const notViewingSession: LocalizedText = {
  en: "Please return to the page and try again.",
  "zh-CN": "请回到页面再试",
  "zh-TW": "請回到頁面再試",
  ja: "ページに戻ってからもう一度お試しください。",
  ar: "يرجى العودة إلى الصفحة والمحاولة مرة أخرى.",
  fr: "Veuillez revenir sur la page et réessayer.",
  de: "Bitte kehren Sie zur Seite zurück und versuchen Sie es erneut.",
  it: "Torna alla pagina e riprova.",
};

/** Localized run error shown when a live page tool reports `not_viewing_session` or `view_unavailable`. */
export function notViewingSessionMessage(language: string): string {
  return localized(notViewingSession, language);
}

/** Reader text per error code a failed run can carry; the code comes from the model gateway's error body. */
const runFailures: Readonly<Record<string, LocalizedText>> = {
  MODEL_PROVIDER_AUTH_REJECTED: {
    en: "The model provider rejected authentication. Check the API key, API base URL and model access in model settings.",
    "zh-CN": "模型服务商拒绝了认证，请到模型设置检查密钥、基础地址和模型权限",
    "zh-TW": "模型服務商拒絕了認證，請到模型設定檢查金鑰、基礎網址和模型權限",
    ja: "モデルプロバイダーが認証を拒否しました。モデル設定で API キー、API ベース URL、モデルの権限を確認してください。",
    ar: "رفض مزوّد النموذج المصادقة. تحقق من مفتاح API وعنوان URL الأساسي لواجهة API وصلاحيات النموذج في إعدادات النموذج.",
    fr: "Le fournisseur du modèle a refusé l'authentification. Vérifiez la clé API, l'URL de base de l'API et les droits d'accès au modèle dans les paramètres du modèle.",
    de: "Der Modellanbieter hat die Authentifizierung abgelehnt. Prüfen Sie in den Modelleinstellungen den API-Schlüssel, die API-Basis-URL und die Modellberechtigungen.",
    it: "Il fornitore del modello ha rifiutato l'autenticazione. Controlla la chiave API, l'URL base API e i permessi del modello nelle impostazioni del modello.",
  },
};

const runFailed: LocalizedText = {
  en: "The run failed. Please try again later; if it keeps failing, ask an administrator to check the runtime logs.",
  "zh-CN": "运行出错，请稍后重试；如果一直出错，请联系管理员查看运行日志",
  "zh-TW": "執行出錯，請稍後重試；如果一直出錯，請聯絡管理員查看執行日誌",
  ja: "実行に失敗しました。しばらくしてからもう一度お試しください。失敗が続く場合は、管理者に実行ログの確認を依頼してください。",
  ar: "فشل التشغيل. يرجى المحاولة مرة أخرى لاحقًا؛ وإذا استمر الفشل، فاطلب من المسؤول مراجعة سجلات التشغيل.",
  fr: "L'exécution a échoué. Réessayez plus tard ; si l'échec persiste, demandez à un administrateur de consulter les journaux d'exécution.",
  de: "Die Ausführung ist fehlgeschlagen. Versuchen Sie es später erneut; wenn der Fehler bestehen bleibt, bitten Sie einen Administrator, die Laufzeitprotokolle zu prüfen.",
  it: "L'esecuzione non è riuscita. Riprova più tardi; se continua a non riuscire, chiedi a un amministratore di controllare i log di esecuzione.",
};

/** Appended to the generic text so an administrator can find the failure in the model gateway's log. */
const errorCodeNote: LocalizedText = {
  en: " (error code: {code})",
  "zh-CN": "（错误码：{code}）",
  "zh-TW": "（錯誤碼：{code}）",
  ja: "（エラーコード：{code}）",
  ar: " (رمز الخطأ: {code})",
  fr: " (code d'erreur : {code})",
  de: " (Fehlercode: {code})",
  it: " (codice errore: {code})",
};

/**
 * Engines quote the gateway's error body, e.g. PI's `502: {...,"code":"MODEL_PROVIDER_AUTH_REJECTED"}`. Besides its own
 * codes the gateway passes the upstream provider's code through as written, e.g. `invalid_request_error` or a number.
 */
const gatewayErrorCode = /"code"\s*:\s*(?:"([^"\\]+)"|(\d+))/u;
/** An HTTP status or a JSON body in the failure text; neither is shown to the reader. */
const protocolDetail = /^\s*\d{3}\b|\b(?:HTTP|status(?: code)?) \d{3}\b|[{[]\s*"/iu;

/**
 * The reader's text for a failed run. A failure carrying an error code reads as that code's text, or as the generic
 * run failure followed by the code when the code has no text of its own; a status or JSON body without a code reads
 * as the generic run failure. Plain stop explanations pass through unchanged.
 */
export function runFailureMessage(failure: string, language: string): string {
  const match = gatewayErrorCode.exec(failure);
  const code = match?.[1] ?? match?.[2];
  if (code === undefined) return protocolDetail.test(failure) ? localized(runFailed, language) : failure;
  const known = runFailures[code];
  return known
    ? localized(known, language)
    : localized(runFailed, language) + localized(errorCodeNote, language).replace("{code}", code);
}

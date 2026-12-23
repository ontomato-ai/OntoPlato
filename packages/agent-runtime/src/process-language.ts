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

const presentationWaiting: LocalizedText = {
  en: "Waiting for you to return to this conversation to continue the page operation. Completed work is preserved.",
  "zh-CN": "等待返回此会话后继续页面操作，已完成的工作会保留。",
  "zh-TW": "等待返回此對話後繼續頁面操作，已完成的工作會保留。",
  ja: "この会話に戻るとページ操作を続行します。完了した作業は保持されます。",
  ar: "بانتظار عودتك إلى هذه المحادثة لمتابعة عملية الصفحة. يتم الاحتفاظ بالعمل المكتمل.",
  fr: "Revenez à cette conversation pour poursuivre l’opération sur la page. Le travail terminé est conservé.",
  de: "Kehren Sie zu dieser Unterhaltung zurück, um den Seitenvorgang fortzusetzen. Erledigte Arbeit bleibt erhalten.",
  it: "Torna a questa conversazione per continuare l’operazione sulla pagina. Il lavoro completato viene conservato.",
};
const presentationWaitEnded: LocalizedText = {
  en: "The wait for the page has ended.",
  "zh-CN": "页面等待已结束。",
  "zh-TW": "頁面等待已結束。",
  ja: "ページの待機が終了しました。",
  ar: "انتهى انتظار الصفحة.",
  fr: "L’attente de la page est terminée.",
  de: "Das Warten auf die Seite ist beendet.",
  it: "L’attesa della pagina è terminata.",
};

/** Localized progress while a live page tool waits for the user to reopen its conversation. */
export function presentationWaitingMessage(language: string, waiting: boolean): string {
  return localized(waiting ? presentationWaiting : presentationWaitEnded, language);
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

const startupQueued: LocalizedText = {
  en: "Waiting for runtime startup capacity.",
  "zh-CN": "正在排队，等待运行时启动资源。",
  "zh-TW": "正在排隊，等待執行階段啟動資源。",
  ja: "実行環境の起動リソースを待機しています。",
  ar: "بانتظار موارد بدء التشغيل.",
  fr: "En attente de ressources de démarrage.",
  de: "Warten auf Startkapazität der Laufzeit.",
  it: "In attesa delle risorse di avvio.",
};
const startupPreparing: LocalizedText = {
  en: "Preparing the execution environment.",
  "zh-CN": "正在准备执行环境。",
  "zh-TW": "正在準備執行環境。",
  ja: "実行環境を準備しています。",
  ar: "جارٍ تجهيز بيئة التنفيذ.",
  fr: "Préparation de l’environnement d’exécution.",
  de: "Die Ausführungsumgebung wird vorbereitet.",
  it: "Preparazione dell’ambiente di esecuzione.",
};

export function startupQueueMessage(language: string, waiting: boolean): string {
  return localized(waiting ? startupQueued : startupPreparing, language);
}

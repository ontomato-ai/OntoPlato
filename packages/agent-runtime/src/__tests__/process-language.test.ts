import { expect, it } from "vitest";
import { notViewingSessionMessage, processLanguageInstruction, runFailureMessage } from "../process-language";

it.each([
  ["en", "English"], ["zh-CN", "Simplified Chinese"], ["zh-TW", "Traditional Chinese"],
  ["ja", "Japanese"], ["ar", "Arabic"], ["fr", "French"], ["de", "German"], ["it", "Italian"],
])("uses the admitted UI language %s for process text", (locale, name) => {
  const instruction = processLanguageInstruction(locale);
  expect(instruction).toContain(`Process display language: ${name}.`);
  expect(instruction).toContain("reasoning/thinking text");
  expect(instruction).toContain("retain the agent's answer-language instructions");
});

it("localizes the not_viewing_session stop message for Chinese and English locales", () => {
  expect(notViewingSessionMessage("zh-CN")).toBe("请回到页面再试");
  expect(notViewingSessionMessage("zh")).toBe("请回到页面再试");
  expect(notViewingSessionMessage("en")).toBe("Please return to the page and try again.");
  expect(notViewingSessionMessage("unknown")).toBe("Please return to the page and try again.");
});

const authRejected = '502: {"message":"Model provider rejected authentication. Check the API key, API base URL, and model access in model settings.","type":"AuthenticationError","code":"MODEL_PROVIDER_AUTH_REJECTED"}';

it.each([
  ["en", "The model provider rejected authentication. Check the API key, API base URL and model access in model settings."],
  ["zh-CN", "模型服务商拒绝了认证，请到模型设置检查密钥、基础地址和模型权限"],
  ["zh-TW", "模型服務商拒絕了認證，請到模型設定檢查金鑰、基礎網址和模型權限"],
  ["ja", "モデルプロバイダーが認証を拒否しました。モデル設定で API キー、API ベース URL、モデルの権限を確認してください。"],
  ["ar", "رفض مزوّد النموذج المصادقة. تحقق من مفتاح API وعنوان URL الأساسي لواجهة API وصلاحيات النموذج في إعدادات النموذج."],
  ["fr", "Le fournisseur du modèle a refusé l'authentification. Vérifiez la clé API, l'URL de base de l'API et les droits d'accès au modèle dans les paramètres du modèle."],
  ["de", "Der Modellanbieter hat die Authentifizierung abgelehnt. Prüfen Sie in den Modelleinstellungen den API-Schlüssel, die API-Basis-URL und die Modellberechtigungen."],
  ["it", "Il fornitore del modello ha rifiutato l'autenticazione. Controlla la chiave API, l'URL base API e i permessi del modello nelle impostazioni del modello."],
])("shows MODEL_PROVIDER_AUTH_REJECTED in %s", (locale, text) => {
  expect(runFailureMessage(authRejected, locale)).toBe(text);
});

it("reads the gateway code whichever engine quoted the body", () => {
  const codex = `unexpected status 502 Bad Gateway: {"error":{"message":"rejected","type":"AuthenticationError","code":"MODEL_PROVIDER_AUTH_REJECTED"}}, url: http://gateway/v1/responses`;
  expect(runFailureMessage(codex, "zh-CN")).toBe("模型服务商拒绝了认证，请到模型设置检查密钥、基础地址和模型权限");
});

it.each([
  ["en", "The run failed. Please try again later; if it keeps failing, ask an administrator to check the runtime logs. (error code: HTTP_429)"],
  ["zh-CN", "运行出错，请稍后重试；如果一直出错，请联系管理员查看运行日志（错误码：HTTP_429）"],
  ["zh-TW", "執行出錯，請稍後重試；如果一直出錯，請聯絡管理員查看執行日誌（錯誤碼：HTTP_429）"],
  ["ja", "実行に失敗しました。しばらくしてからもう一度お試しください。失敗が続く場合は、管理者に実行ログの確認を依頼してください。（エラーコード：HTTP_429）"],
  ["ar", "فشل التشغيل. يرجى المحاولة مرة أخرى لاحقًا؛ وإذا استمر الفشل، فاطلب من المسؤول مراجعة سجلات التشغيل. (رمز الخطأ: HTTP_429)"],
  ["fr", "L'exécution a échoué. Réessayez plus tard ; si l'échec persiste, demandez à un administrateur de consulter les journaux d'exécution. (code d'erreur : HTTP_429)"],
  ["de", "Die Ausführung ist fehlgeschlagen. Versuchen Sie es später erneut; wenn der Fehler bestehen bleibt, bitten Sie einen Administrator, die Laufzeitprotokolle zu prüfen. (Fehlercode: HTTP_429)"],
  ["it", "L'esecuzione non è riuscita. Riprova più tardi; se continua a non riuscire, chiedi a un amministratore di controllare i log di esecuzione. (codice errore: HTTP_429)"],
])("shows a gateway code without its own text as the generic failure plus the code in %s", (locale, text) => {
  expect(runFailureMessage('429: {"message":"Rate limit reached","type":"RateLimitError","code":"HTTP_429"}', locale)).toBe(text);
});

it.each([
  ['400: {"message":"litellm.BadRequestError: Custom_openaiException - The supported API model names are deepseek-flash, but you passed e2e-model. (request_id: 1)","type":"BadRequestError","code":"invalid_request_error"}', "invalid_request_error"],
  ['400: {"message":"Insufficient balance","type":"BadRequestError","code":1008}', "1008"],
])("shows an upstream code passed through by the gateway as the generic failure plus that code: %s", (failure, code) => {
  expect(runFailureMessage(failure, "zh-CN")).toBe(`运行出错，请稍后重试；如果一直出错，请联系管理员查看运行日志（错误码：${code}）`);
});

it.each([
  ['500: {"message":"boom","type":"InternalServerError"}'],
  ["502 status code (no body)"],
  ["Model gateway returned HTTP 503"],
])("never shows a status or JSON body: %s", (failure) => {
  expect(runFailureMessage(failure, "zh-CN")).toBe("运行出错，请稍后重试；如果一直出错，请联系管理员查看运行日志");
  expect(runFailureMessage(failure, "en")).toBe("The run failed. Please try again later; if it keeps failing, ask an administrator to check the runtime logs.");
});

it("keeps plain stop explanations as written", () => {
  expect(runFailureMessage("Stopped after more than 50 tool calls", "zh-CN")).toBe("Stopped after more than 50 tool calls");
  expect(runFailureMessage("请回到页面再试", "zh-CN")).toBe("请回到页面再试");
});

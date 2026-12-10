import { getLocale, resolveLocale, type TranslationMessages } from "../../i18n";

const en: TranslationMessages = {
  "panels.appBuilder.createDraft": "New application",
  "panels.appBuilder.deleteDraft": "Delete draft application",
  "panels.appBuilder.deleteDraftImpact": ({ name, count } = {}) =>
    `Deleting draft “${name}” stops business tests and removes ${count} conversations with its source.`,
  "panels.appBuilder.rollbackRelease": "Roll back release",
  "panels.appBuilder.rollbackImpact": ({ name, commit } = {}) =>
    `Switch the published application “${name}” to the release of ${commit}.`,
  "panels.appBuilder.busyDeleteDraft": "A conversation is currently modifying this application. Wait for it to finish before deleting the draft.",
  "panels.appBuilder.currentRelease": "This release is already live.",
  "panels.appBuilder.releaseMissing": "Release not found for this application.",
  "panels.appBuilder.draftOnly": "Published applications are deleted via the application owner action.",
};

const zhCN: TranslationMessages = {
  "panels.appBuilder.createDraft": "新建应用",
  "panels.appBuilder.deleteDraft": "删除未发布应用",
  "panels.appBuilder.deleteDraftImpact": ({ name, count } = {}) =>
    `删除未发布应用「${name}」会停止业务测试，并删除其源码和 ${count} 个对话。`,
  "panels.appBuilder.rollbackRelease": "回滚发布版本",
  "panels.appBuilder.rollbackImpact": ({ name, commit } = {}) =>
    `将已发布应用「${name}」切换到提交 ${commit} 对应的发布版本。`,
  "panels.appBuilder.busyDeleteDraft": "有对话正在修改这个应用，等它结束后再删除草稿。",
  "panels.appBuilder.currentRelease": "该发布版本当前已在线上运行。",
  "panels.appBuilder.releaseMissing": "找不到该应用的指定发布版本。",
  "panels.appBuilder.draftOnly": "已发布应用请走应用删除操作。",
};

export function builderOperationText(locale: string | undefined, key: string, params?: Record<string, unknown>) {
  const messages = (locale ? resolveLocale(locale) : getLocale()) === "zh-CN" ? zhCN : en;
  const message = messages[key];
  return typeof message === "function" ? message(params) : message;
}

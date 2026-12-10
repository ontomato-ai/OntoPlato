import { scheduledTaskPanelMessages, scheduledTaskPanelText } from "@ontomato/contracts/platform-schedule-text";

/** This owner's own messages for one locale, flattened and interpolated as the Node locale pack serves them. */
export function ownerTranslate(locale: keyof typeof scheduledTaskPanelText) {
  const messages = scheduledTaskPanelMessages(scheduledTaskPanelText[locale]);
  return (key: string, params: Record<string, string | number> = {}) =>
    Object.entries(params).reduce((text, [name, value]) => text.replaceAll(`{${name}}`, String(value)), messages[key]!);
}

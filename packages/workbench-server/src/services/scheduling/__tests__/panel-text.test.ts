import { expect, it } from "vitest";
import { platformSchedulePauseReasonSchema, platformTaskRunStatusSchema } from "@ontomato/contracts/platform-schedules";
import {
  scheduledTaskFrequencyText,
  scheduledTaskPanelMessages,
  scheduledTaskPanelText,
  scheduledTaskPanelTextEn,
} from "@ontomato/contracts/platform-schedule-text";

it("renders single and plural interval labels for the task list", () => {
  const messages = scheduledTaskPanelMessages(scheduledTaskPanelTextEn);
  const translate = (key: string, values?: Record<string, string | number>) =>
    messages[key]!.replace("{n}", String(values?.n));
  expect(scheduledTaskFrequencyText({ kind: "interval", every: 1, unit: "hour" }, "en", translate)).toBe("Every hour");
  expect(scheduledTaskFrequencyText({ kind: "interval", every: 2, unit: "hour" }, "en", translate)).toBe("Every 2 hours");
});

it("provides non-empty pause guidance and runError copy for every pause reason in all locales", () => {
  const packs = { en: scheduledTaskPanelTextEn, ...scheduledTaskPanelText };
  for (const [locale, pack] of Object.entries(packs)) {
    const messages = scheduledTaskPanelMessages(pack);
    for (const code of platformSchedulePauseReasonSchema.options) {
      expect(messages[`platformSchedules.runError.${code}`]?.trim(), `${locale} runError.${code}`).toBeTruthy();
      expect(messages[`platformSchedules.pauseGuidance.${code}`]?.trim(), `${locale} pauseGuidance.${code}`).toBeTruthy();
    }
  }
});

it("publishes a translated label for every run status in each supported locale", () => {
  const packs = { en: scheduledTaskPanelTextEn, ...scheduledTaskPanelText };
  for (const locale of ["en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar"] as const) {
    const messages = scheduledTaskPanelMessages(packs[locale]);
    for (const status of platformTaskRunStatusSchema.options) {
      const key = `platformSchedules.runStatus.${status}`;
      expect(messages[key]?.trim(), `${locale} ${key}`).toBeTruthy();
      expect(messages[key], `${locale} ${key}`).not.toBe(key);
    }
  }
});

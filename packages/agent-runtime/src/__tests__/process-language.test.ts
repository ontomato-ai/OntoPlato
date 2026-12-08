import { expect, it } from "vitest";
import { notViewingSessionMessage, processLanguageInstruction } from "../process-language";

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

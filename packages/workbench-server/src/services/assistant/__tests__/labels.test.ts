import { expect, it, vi } from "vitest";
import { en } from "../../../i18n/locales/en";
import { assistantDescription, assistantName } from "../labels";

vi.mock("../../../i18n", () => ({ tForLocale: (locale: string, key: string) => `${locale}:${key}` }));

it("localizes shipped preset and system agent names with the requested locale", () => {
  expect(assistantName({ kind: "regular", name: "Assistant" }, "zh-CN"))
    .toBe("zh-CN:assistant.default.regular.name");
  expect(assistantName({ kind: "analysis", name: "Analyst" }, "zh-CN"))
    .toBe("zh-CN:assistant.default.analysis.name");
  expect(assistantName({ kind: "knowledge-governance", name: "Knowledge governance" }, "zh-CN"))
    .toBe("zh-CN:assistant.default.knowledge-governance.name");
  expect(assistantName({ kind: "app-builder", name: "App builder" }, "zh-CN"))
    .toBe("zh-CN:panels.simplePages.defaultBuilderAgentName");
  expect(assistantName({ kind: "ops-diagnosis", name: "Operations diagnosis" }, "zh-CN"))
    .toBe("zh-CN:panels.simplePages.diagnosisAgent");
});

it("preserves renamed preset and user-created agent names", () => {
  expect(assistantName({ kind: "regular", name: "My Assistant" }, "zh-CN")).toBe("My Assistant");
  expect(assistantName({ kind: "app-builder", name: "builder name" }, "zh-CN")).toBe("builder name");
  expect(assistantName({ kind: "custom", name: "Assistant" }, "zh-CN")).toBe("Assistant");
});

it("localizes existing shipped descriptions with the requested locale", () => {
  expect(assistantDescription({ kind: "analysis", description: en["assistant.default.analysis.description"] }, "zh-CN"))
    .toBe("zh-CN:assistant.default.analysis.description");
  expect(assistantDescription({ kind: "regular", description: en["assistant.default.regular.description"] }, "ja"))
    .toBe("ja:assistant.default.regular.description");
  expect(assistantDescription({ kind: "app-builder", description: "Build and publish hosted applications" }, "zh-CN"))
    .toBe("zh-CN:panels.simplePages.builderDescription");
  expect(assistantDescription({ kind: "ops-diagnosis", description: "Read evidence and diagnose faults" }, "zh-CN"))
    .toBe("zh-CN:panels.simplePages.diagnosisDescription");
});

it("preserves customized and user-created agent descriptions", () => {
  expect(assistantDescription({ kind: "analysis", description: "Custom analyst" }, "zh-CN")).toBe("Custom analyst");
  expect(assistantDescription({ kind: "custom", description: "Investigate questions and produce reports" }, "zh-CN"))
    .toBe("Investigate questions and produce reports");
});

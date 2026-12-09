import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const LOCALES = ["en", "zh-CN", "zh-TW", "ar", "de", "fr", "it", "ja"];

// Builtin panels still missing translations. Each panel leaves this list in the PR that completes it.
const PENDING = new Set([
  "ontology-manager/action-detail",
  "ontology-manager/actions",
  "ontology-manager/application-detail",
  "ontology-manager/applications",
  "ontology-manager/business-knowledge",
  "ontology-manager/capability-map",
  "ontology-manager/functions",
  "ontology-manager/metric-views",
  "ontology-manager/ontology-attributes",
  "ontology-manager/ontology-graph",
  "ontology-manager/ontology-objects",
  "ontology-manager/ontology-relation-detail",
  "ontology-manager/ontology-relations",
  "ontology-manager/ontology-visual-modeling",
  "ontology-manager/panel-detail",
  "ontology-manager/projection-detail",
  "ontology-manager/projections",
  "ontology-manager/sdk-components",
  "ontology-manager/workflows",
  "platform-admin/feedback",
  "platform-admin/model-connections",
  "platform-admin/model-usage",
  "platform-schedules/schedules",
]);

const packagesRoot = path.resolve(__dirname, "../../../../..");
const panels = ["ontology-manager", "platform-admin", "platform-schedules", "platform-shell", "workbench-ui"].flatMap((pkg) => {
  const root = path.join(packagesRoot, pkg, "resources/builtin-panels");
  return readdirSync(root, { withFileTypes: true })
    .filter((dirent) => dirent.isDirectory())
    .map((dirent) => {
      const panel = JSON.parse(readFileSync(path.join(root, dirent.name, "panel.json"), "utf8")) as {
        content?: { messages: Record<string, Record<string, string>> };
      };
      return { id: `${pkg}/${dirent.name}`, messages: panel.content?.messages };
    });
});

const placeholders = (message: string) => (message.match(/\{\w+\}/g) ?? []).sort();

describe("builtin panel locales", () => {
  it.each(panels.filter((panel) => panel.messages && !PENDING.has(panel.id)))(
    "$id has every locale with the English keys and placeholders",
    ({ messages }) => {
      expect(Object.keys(messages!).sort()).toEqual([...LOCALES].sort());
      const english = messages!.en;
      for (const locale of LOCALES) {
        const translated = messages![locale];
        expect(Object.keys(translated).sort(), locale).toEqual(Object.keys(english).sort());
        for (const [key, value] of Object.entries(english)) {
          expect(translated[key].trim(), `${locale}.${key}`).not.toBe("");
          expect(placeholders(translated[key]), `${locale}.${key}`).toEqual(placeholders(value));
        }
      }
    },
  );

  it.each([...PENDING])("%s is still incomplete", (id) => {
    const { messages } = panels.find((panel) => panel.id === id)!;
    const englishKeys = Object.keys(messages!.en);
    expect(LOCALES.some((locale) => englishKeys.some((key) => !messages![locale]?.[key]?.trim()))).toBe(true);
  });
});

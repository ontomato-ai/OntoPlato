import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const LOCALES = ["en", "zh-CN", "zh-TW", "ar", "de", "fr", "it", "ja"];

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
  it.each(panels.filter((panel) => panel.messages))(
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
});

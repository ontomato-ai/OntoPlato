import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const LOCALES = ["en", "zh-CN", "zh-TW", "ar", "de", "fr", "it", "ja"] as const;
const RESOURCES_DIR = path.resolve(__dirname, "../../../../../data-engine-core/src/main/resources");
const APPLICATIONS_DIR = path.join(RESOURCES_DIR, "applications");
const EXTENSIONS_DIR = path.join(RESOURCES_DIR, "application-permissions");

type LocalizedMap = Record<string, string>;

type BuiltinApplicationJson = {
  id: string;
  declaration: {
    names: LocalizedMap;
    descriptions: LocalizedMap;
    groups?: Array<{ key: string; names: LocalizedMap }>;
    panelUses?: Array<{ id: string; names: LocalizedMap; descriptions?: LocalizedMap }>;
  };
};

type BuiltinExtensionJson = {
  names?: LocalizedMap;
  descriptions?: LocalizedMap;
  panelUses?: Array<{ id: string; names: LocalizedMap; descriptions?: LocalizedMap }>;
};

function expectAllLocales(map: LocalizedMap | undefined, label: string) {
  expect(map, `${label} is missing`).toBeDefined();
  expect(Object.keys(map!).sort(), `${label} locales`).toEqual([...LOCALES].sort());
  for (const locale of LOCALES) {
    const value = map![locale];
    expect(typeof value, `${label}.${locale} must be a string`).toBe("string");
    expect(value.trim(), `${label}.${locale}`).not.toBe("");
  }
}

const applicationFiles = readdirSync(APPLICATIONS_DIR)
  .filter((file) => file.endsWith(".json"))
  .sort()
  .map((file) => ({
    file,
    data: JSON.parse(readFileSync(path.join(APPLICATIONS_DIR, file), "utf8")) as BuiltinApplicationJson,
  }));

const extensionFiles = readdirSync(EXTENSIONS_DIR)
  .filter((file) => file.endsWith(".json"))
  .sort()
  .map((file) => ({
    file,
    data: JSON.parse(readFileSync(path.join(EXTENSIONS_DIR, file), "utf8")) as BuiltinExtensionJson,
  }));

describe("builtin application declaration locales", () => {
  it.each(applicationFiles)("$file declares all 8 locales for names, descriptions, groups, and entries", ({ file, data }) => {
    const { declaration } = data;
    expectAllLocales(declaration.names, `${file}:declaration.names`);
    expectAllLocales(declaration.descriptions, `${file}:declaration.descriptions`);
    for (const group of declaration.groups ?? []) {
      expectAllLocales(group.names, `${file}:group(${group.key}).names`);
    }
    for (const use of declaration.panelUses ?? []) {
      expectAllLocales(use.names, `${file}:panelUse(${use.id}).names`);
      if (use.descriptions !== undefined) {
        expectAllLocales(use.descriptions, `${file}:panelUse(${use.id}).descriptions`);
      }
    }
  });

  it.each(extensionFiles)("$file contributes entry extensions without duplicating application names and declares all 8 locales", ({ file, data }) => {
    expect(data.names, `${file} must not override application names`).toBeUndefined();
    expect(data.descriptions, `${file} must not override application descriptions`).toBeUndefined();
    for (const use of data.panelUses ?? []) {
      expectAllLocales(use.names, `${file}:panelUse(${use.id}).names`);
      if (use.descriptions !== undefined) {
        expectAllLocales(use.descriptions, `${file}:panelUse(${use.id}).descriptions`);
      }
    }
  });
});

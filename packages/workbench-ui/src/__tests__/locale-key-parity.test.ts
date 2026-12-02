// @vitest-environment node

import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { workbenchMessages } from "../messages";

type Messages = { [key: string]: string | Messages };
type MissingKeyBaseline = Record<string, Record<string, { owner: string; keys: string[] }>>;

const baselinePath = "packages/workbench-ui/src/locales/missing-key-baseline.json";
const previousBaselinePath = "packages/workbench-ui-enterprise/src/locales/missing-key-baseline.json";
const repoRoot = fileURLToPath(new URL("../../../../", import.meta.url));
const baseline = JSON.parse(readFileSync(new URL("../locales/missing-key-baseline.json", import.meta.url), "utf8")) as MissingKeyBaseline;

function flattenKeys(messages: Messages, prefix = ""): string[] {
  return Object.entries(messages).flatMap(([key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === "string") {
      expect(value.trim(), path).not.toBe("");
      return [path];
    }
    return flattenKeys(value, path);
  });
}

describe("工作台有效词包缺键棘轮", () => {
  const { en, ...translations } = workbenchMessages;

  it("英文新键必须同批补七语，补齐的旧键必须移出基线", () => {
    expect(Object.keys(baseline).sort()).toEqual(Object.keys(translations).sort());
    const englishKeys = flattenKeys(en);
    const englishKeySet = new Set(englishKeys);
    for (const [locale, messages] of Object.entries(translations)) {
      const translated = new Set(flattenKeys(messages as Messages));
      const debt = Object.entries(baseline[locale]).flatMap(([group, { owner, keys }]) => {
        expect(owner.trim(), `${locale}/${group} 缺少负责线`).not.toBe("");
        expect(keys.every(key => key.startsWith(`${group}.`)), `${locale}/${group} 有键放错组`).toBe(true);
        return keys;
      });
      const debtKeys = new Set(debt);
      const missing = new Set(englishKeys.filter(key => !translated.has(key)));

      expect(debtKeys.size, `${locale} 基线有重复键`).toBe(debt.length);
      expect({
        untranslated: [...missing].filter(key => !debtKeys.has(key)).sort(),
        removeFromBaseline: debt.filter(key => englishKeySet.has(key) && translated.has(key)).sort(),
      }, locale).toEqual({ untranslated: [], removeFromBaseline: [] });
    }
  });

  it("基线沿提交历史只能缩小", () => {
    const git = (...args: string[]) => execFileSync("git", args, { cwd: repoRoot, encoding: "utf8" });
    expect(git("rev-parse", "--is-shallow-repository").trim(), "缺键棘轮需要完整提交历史").toBe("false");

    const revisions = git("log", "--follow", "--first-parent", "--format=%H", "--reverse", "--", baselinePath).trim().split(/\s+/).filter(Boolean);
    const history = revisions.map(revision => {
      const path = git("ls-tree", revision, "--", baselinePath).trim()
        ? baselinePath
        : git("ls-tree", revision, "--", previousBaselinePath).trim()
          ? previousBaselinePath
          : null;
      const snapshot: MissingKeyBaseline = path ? JSON.parse(git("show", `${revision}:./${path}`)) as MissingKeyBaseline : {};
      return { revision, snapshot };
    });
    history.push({ revision: "当前工作树", snapshot: baseline });

    for (let index = 1; index < history.length; index++) {
      const { revision, snapshot } = history[index];
      const previous = history[index - 1].snapshot;
      for (const [locale, groups] of Object.entries(snapshot)) {
        const previousKeys = new Set(Object.values(previous[locale] ?? {}).flatMap(({ keys }) => keys));
        const added = Object.values(groups).flatMap(({ keys }) => keys.filter(key => !previousKeys.has(key)));
        expect(added, `${locale} 基线在 ${revision} 新增缺键`).toEqual([]);
      }
    }
  });
});

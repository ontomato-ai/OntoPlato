import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resolveDefaultSkillsRoot, resolveSkillsRootForLocale } from "../../../content/layout";
import { workbenchServerResourceRoot } from "../../../content/resources";
import {
  extractSkillHeading,
  InvalidSkillPackageError,
  parseOntoplatoConfig,
  readOntoplatoConfig,
} from "../manifest";

const tempDirs: string[] = [];

function makeTempDir(prefix: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  vi.unstubAllEnvs();
  for (const dir of tempDirs.splice(0)) {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

describe("extractSkillHeading", () => {
  it("returns the first top-level H1 heading outside fenced code blocks", () => {
    const body = [
      "```bash",
      "# Not a heading",
      "```",
      "## Secondary heading",
      "# Ontology Query #",
      "# Another heading",
    ].join("\n");
    expect(extractSkillHeading(body)).toBe("Ontology Query");
  });

  it("returns undefined when no H1 heading is present", () => {
    expect(extractSkillHeading("## Only H2\n\nPlain text")).toBeUndefined();
  });
});

describe("ontoplato.json parsing", () => {
  it("returns default config when ontoplato.json is absent", () => {
    const dir = makeTempDir("ontoplato-cfg-default-");
    expect(readOntoplatoConfig(dir)).toEqual({ callbacks: [], selectionScope: "all", shortcuts: [] });
  });

  it("parses valid callbacks, selectionScope, and shortcuts", () => {
    expect(parseOntoplatoConfig(JSON.stringify({
      callbacks: ["retrieval", "knowledge-submit", "governance", "page-control", "diagnosis-evidence"],
      selectionScope: "system-only",
      shortcuts: [
        {
          id: "create-ppt",
          label: { en: "Create PPT", "zh-CN": "制作 PPT" },
          prompt: { en: "Generate a PPT.", "zh-CN": "制作 PPT。" },
          promptWithLatestReport: {
            en: "Generate a PPT for {{latestReportPath}}.",
            "zh-CN": "将 {{latestReportPath}} 制作成 PPT。",
          },
        },
      ],
    }))).toEqual({
      callbacks: ["retrieval", "knowledge-submit", "governance", "page-control", "diagnosis-evidence"],
      selectionScope: "system-only",
      shortcuts: [
        {
          id: "create-ppt",
          label: { en: "Create PPT", "zh-CN": "制作 PPT" },
          prompt: { en: "Generate a PPT.", "zh-CN": "制作 PPT。" },
          promptWithLatestReport: {
            en: "Generate a PPT for {{latestReportPath}}.",
            "zh-CN": "将 {{latestReportPath}} 制作成 PPT。",
          },
        },
      ],
    });
  });

  it("throws InvalidSkillPackageError on malformed JSON, unknown callback, invalid shortcuts, or extra fields", () => {
    expect(() => parseOntoplatoConfig("{not-json")).toThrow(InvalidSkillPackageError);
    expect(() => parseOntoplatoConfig(JSON.stringify({ callbacks: ["invalid"] }))).toThrow(InvalidSkillPackageError);
    expect(() => parseOntoplatoConfig(JSON.stringify({ selectionScope: "custom" }))).toThrow(InvalidSkillPackageError);
    expect(() => parseOntoplatoConfig(JSON.stringify({ extra: true }))).toThrow(InvalidSkillPackageError);
    expect(() => parseOntoplatoConfig(JSON.stringify({
      shortcuts: [
        { id: "dup", label: { en: "A" }, prompt: { en: "A" } },
        { id: "dup", label: { en: "B" }, prompt: { en: "B" } },
      ],
    }))).toThrow(InvalidSkillPackageError);
    expect(() => parseOntoplatoConfig(JSON.stringify({
      shortcuts: [{ id: "empty", label: {}, prompt: { en: "A" } }],
    }))).toThrow(InvalidSkillPackageError);
  });
});

describe("skillsRoot resolution", () => {
  it("resolves ONTOMATO_SKILLS_DIR, then <runtimeRoot>/skills, then package monorepo fallback", () => {
    const parent = makeTempDir("skills-root-resolve-");
    const runtimeRoot = path.join(parent, "app");
    fs.mkdirSync(runtimeRoot, { recursive: true });

    vi.stubEnv("ONTOMATO_SKILLS_DIR", "");
    expect(resolveDefaultSkillsRoot(runtimeRoot)).toBe(path.resolve(workbenchServerResourceRoot, "../../skills"));

    const bundledSkills = path.join(runtimeRoot, "skills");
    fs.mkdirSync(bundledSkills, { recursive: true });
    expect(resolveDefaultSkillsRoot(runtimeRoot)).toBe(bundledSkills);

    const envSkills = path.join(parent, "custom-skills");
    vi.stubEnv("ONTOMATO_SKILLS_DIR", envSkills);
    expect(resolveDefaultSkillsRoot(runtimeRoot)).toBe(path.resolve(envSkills));
  });

  it("picks zh/ or en/ when present and falls back to flat directories for isolated tests", () => {
    const flat = makeTempDir("skills-flat-");
    expect(resolveSkillsRootForLocale(flat, "zh-CN")).toBe(flat);

    const bilingual = makeTempDir("skills-bilingual-");
    fs.mkdirSync(path.join(bilingual, "en"), { recursive: true });
    fs.mkdirSync(path.join(bilingual, "zh"), { recursive: true });
    expect(resolveSkillsRootForLocale(bilingual, "zh-CN")).toBe(path.join(bilingual, "zh"));
    expect(resolveSkillsRootForLocale(bilingual, "en")).toBe(path.join(bilingual, "en"));

    const enOnly = makeTempDir("skills-en-only-");
    fs.mkdirSync(path.join(enOnly, "en"), { recursive: true });
    expect(resolveSkillsRootForLocale(enOnly, "zh-CN")).toBe(path.join(enOnly, "en"));
  });
});

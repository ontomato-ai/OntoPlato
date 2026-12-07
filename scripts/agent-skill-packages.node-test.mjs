import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const monorepoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const importPattern = /(?:import|export)\s(?:[^'";]*?\sfrom\s)?["'](\.[^"']+)["']|import\(\s*["'](\.[^"']+)["']\s*\)/gu;

async function scriptFiles(root) {
  const entries = await readdir(root, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const full = path.join(root, entry.name);
    if (entry.isDirectory()) files.push(...await scriptFiles(full));
    else if (entry.name.endsWith(".mjs")) files.push(full);
  }
  return files;
}

test("built skill script outputs never import outside their own skill directory", async () => {
  for (const lang of ["zh", "en"]) {
    const langRoot = path.join(monorepoRoot, "skills", lang);
    const skillDirs = (await readdir(langRoot, { withFileTypes: true }))
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
      .sort();
    assert.ok(skillDirs.length > 0, `${lang}: expected built platform skills to inspect`);
    for (const skill of skillDirs) {
      const root = path.join(langRoot, skill);
      for (const file of await scriptFiles(root)) {
        const source = await readFile(file, "utf8");
        for (const match of source.matchAll(importPattern)) {
          const specifier = match[1] ?? match[2];
          const target = path.resolve(path.dirname(file), specifier);
          assert.ok(target.startsWith(root + path.sep), `${lang}/${skill}: ${path.relative(monorepoRoot, file)} imports outside the skill: ${specifier}`);
          assert.ok(existsSync(target) || existsSync(target + ".mjs"), `${lang}/${skill}: missing local import ${specifier}`);
        }
      }
    }
  }
});

#!/usr/bin/env node
// Parity and translation drift gate for root skills/{zh,en}/.
// Usage:
//   node packages/skill-scripts/check-parity.mjs                  # validate parity and manifest
//   node packages/skill-scripts/check-parity.mjs --update-manifest # refresh skills/en/.translation-manifest.json
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parse as parseYaml } from "yaml";

const PKG_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(PKG_DIR, "../..");
const SKILLS_ROOT = path.join(REPO_ROOT, "skills");
const ZH_ROOT = path.join(SKILLS_ROOT, "zh");
const EN_ROOT = path.join(SKILLS_ROOT, "en");
const MANIFEST_PATH = path.join(EN_ROOT, ".translation-manifest.json");

const UPDATE_MANIFEST = process.argv.includes("--update-manifest");

export const EXPECTED_SKILLS = [
  "ontoplato-adapter-builder",
  "ontoplato-agent-builder",
  "ontoplato-analyst",
  "ontoplato-app-builder",
  "ontoplato-book-modeling",
  "ontoplato-capability-builder",
  "ontoplato-chart",
  "ontoplato-dashboard",
  "ontoplato-demo",
  "ontoplato-data-retrieval",
  "ontoplato-domain-config",
  "ontoplato-knowledge-governance",
  "ontoplato-knowledge-submit",
  "ontoplato-model-builder",
  "ontoplato-ops-diagnosis",
  "ontoplato-page-operator",
  "ontoplato-permission",
  "ontoplato-query",
  "ontoplato-report",
  "ontoplato-workflow-admin",
  "ontoplato-workflow-operator",
];

export const EXPECTED_MANIFEST_SKILLS = new Set([
  "ontoplato-app-builder",
  "ontoplato-capability-builder",
  "ontoplato-data-retrieval",
  "ontoplato-knowledge-governance",
  "ontoplato-knowledge-submit",
  "ontoplato-ops-diagnosis",
  "ontoplato-page-operator",
  "ontoplato-query",
  "ontoplato-report",
]);

export const VALID_CALLBACKS = new Set([
  "retrieval",
  "retrieval-session",
  "knowledge-submit",
  "governance",
  "page-control",
  "diagnosis-evidence",
]);

export const VALID_SELECTION_SCOPES = new Set(["all", "system-only"]);
export const REQUIRED_SHORTCUT_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar"];

export const RUNTIME_ONLY_ARTIFACTS = new Set([
  "ontoplato-report/scripts/render.cjs",
  "ontoplato-report/vendor/echarts.cjs",
  "ontoplato-report/vendor/resvg.wasm.b64",
]);

function isRuntimeOnlyArtifact(relPath) {
  if (RUNTIME_ONLY_ARTIFACTS.has(relPath)) return true;
  if (relPath.startsWith("ontoplato-report/licenses/")) return true;
  return false;
}

function sha256File(filePath) {
  return crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
}

function walkTree(dir, baseDir, errors, files = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    const rel = path.relative(baseDir, full).split(path.sep).join("/");
    const stat = fs.lstatSync(full);
    if (stat.isSymbolicLink()) {
      errors.push(`Symlink is forbidden inside skills/: ${path.relative(REPO_ROOT, full)}`);
      continue;
    }
    if (stat.isDirectory()) {
      walkTree(full, baseDir, errors, files);
    } else if (stat.isFile()) {
      files.push(rel);
    }
  }
  return files.sort();
}

// Parse standard SKILL.md YAML frontmatter using the same strict YAML parser as workbench-server.
function parseFrontmatter(content) {
  const normalized = content.replace(/\r\n/g, "\n");
  if (!normalized.startsWith("---\n")) {
    return { error: "Missing opening YAML frontmatter delimiter '---'" };
  }
  const endIdx = normalized.indexOf("\n---\n", 4);
  const altEndIdx = normalized.endsWith("\n---") ? normalized.length - 4 : -1;
  const closeIdx = endIdx !== -1 ? endIdx : altEndIdx;
  if (closeIdx === -1) {
    return { error: "Missing closing YAML frontmatter delimiter '---'" };
  }

  const rawYaml = normalized.slice(4, closeIdx);
  const body = normalized.slice(closeIdx + (endIdx !== -1 ? 5 : 4));
  let parsed;
  try {
    parsed = parseYaml(rawYaml);
  } catch (error) {
    return { error: `Invalid YAML frontmatter: ${error.message}` };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { error: "YAML frontmatter must be a mapping object" };
  }

  const hasMetadataTitle = Boolean(
    parsed.metadata &&
      typeof parsed.metadata === "object" &&
      !Array.isArray(parsed.metadata) &&
      Object.hasOwn(parsed.metadata, "title"),
  );
  const fields = {
    name: typeof parsed.name === "string" ? parsed.name.trim() : "",
    description: typeof parsed.description === "string" ? parsed.description.trim() : "",
  };
  return { fields, body, hasMetadataTitle };
}

function firstH1Title(markdownBody) {
  let inFence = false;
  for (const rawLine of markdownBody.split(/\r?\n/)) {
    const trimmed = rawLine.trim();
    if (/^(```|~~~)/.test(trimmed)) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const match = /^#\s+(.+?)\s*$/.exec(trimmed);
    if (match) return match[1].trim();
  }
  return "";
}

function validateOntoplatoJson(filePath, skillId, errors) {
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch (error) {
    errors.push(`${path.relative(REPO_ROOT, filePath)}: invalid JSON (${error.message})`);
    return;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    errors.push(`${path.relative(REPO_ROOT, filePath)}: must be a JSON object`);
    return;
  }
  for (const key of Object.keys(parsed)) {
    if (key !== "callbacks" && key !== "selectionScope" && key !== "shortcuts") {
      errors.push(`${path.relative(REPO_ROOT, filePath)}: unknown key "${key}"`);
    }
  }
  if (parsed.callbacks !== undefined) {
    if (!Array.isArray(parsed.callbacks)) {
      errors.push(`${path.relative(REPO_ROOT, filePath)}: callbacks must be an array`);
    } else {
      const seen = new Set();
      for (const cb of parsed.callbacks) {
        if (typeof cb !== "string" || !VALID_CALLBACKS.has(cb)) {
          errors.push(`${path.relative(REPO_ROOT, filePath)}: invalid callback "${cb}"`);
        } else if (seen.has(cb)) {
          errors.push(`${path.relative(REPO_ROOT, filePath)}: duplicate callback "${cb}"`);
        }
        seen.add(cb);
      }
    }
  }
  if (parsed.selectionScope !== undefined) {
    if (typeof parsed.selectionScope !== "string" || !VALID_SELECTION_SCOPES.has(parsed.selectionScope)) {
      errors.push(
        `${path.relative(REPO_ROOT, filePath)}: invalid selectionScope "${parsed.selectionScope}"`,
      );
    }
  }
  if (parsed.shortcuts !== undefined) {
    if (!Array.isArray(parsed.shortcuts)) {
      errors.push(`${path.relative(REPO_ROOT, filePath)}: shortcuts must be an array`);
    } else {
      const seenIds = new Set();
      for (const shortcut of parsed.shortcuts) {
        if (!shortcut || typeof shortcut !== "object" || Array.isArray(shortcut)) {
          errors.push(`${path.relative(REPO_ROOT, filePath)}: each shortcut must be a JSON object`);
          continue;
        }
        for (const key of Object.keys(shortcut)) {
          if (key !== "id" && key !== "label" && key !== "prompt" && key !== "promptWithLatestReport") {
            errors.push(`${path.relative(REPO_ROOT, filePath)}: unknown shortcut key "${key}"`);
          }
        }
        if (typeof shortcut.id !== "string" || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(shortcut.id)) {
          errors.push(`${path.relative(REPO_ROOT, filePath)}: invalid shortcut id "${shortcut.id}"`);
        } else if (seenIds.has(shortcut.id)) {
          errors.push(`${path.relative(REPO_ROOT, filePath)}: duplicate shortcut id "${shortcut.id}"`);
        } else {
          seenIds.add(shortcut.id);
        }
        for (const field of ["label", "prompt", "promptWithLatestReport"]) {
          const map = shortcut[field];
          if (field === "promptWithLatestReport" && map === undefined) continue;
          if (!map || typeof map !== "object" || Array.isArray(map)) {
            errors.push(`${path.relative(REPO_ROOT, filePath)}: shortcut "${shortcut.id}" ${field} must be a locale object`);
            continue;
          }
          for (const locale of Object.keys(map)) {
            if (!REQUIRED_SHORTCUT_LOCALES.includes(locale)) {
              errors.push(`${path.relative(REPO_ROOT, filePath)}: shortcut "${shortcut.id}" ${field} has unsupported locale "${locale}"`);
            }
          }
          for (const locale of REQUIRED_SHORTCUT_LOCALES) {
            const value = map[locale];
            if (typeof value !== "string" || !value.trim()) {
              errors.push(`${path.relative(REPO_ROOT, filePath)}: shortcut "${shortcut.id}" ${field} missing locale "${locale}"`);
            } else if (field === "promptWithLatestReport" && !value.includes("{{latestReportPath}}")) {
              errors.push(`${path.relative(REPO_ROOT, filePath)}: shortcut "${shortcut.id}" promptWithLatestReport["${locale}"] must include "{{latestReportPath}}"`);
            }
          }
        }
      }
    }
  }
  if (!EXPECTED_MANIFEST_SKILLS.has(skillId)) {
    errors.push(`${path.relative(REPO_ROOT, filePath)}: ontoplato.json is not allowed for ${skillId}`);
  }
}

function collectMarkdownHashes(zhFiles) {
  const entries = {};
  for (const rel of zhFiles) {
    if (!rel.toLowerCase().endsWith(".md")) continue;
    entries[rel] = sha256File(path.join(ZH_ROOT, rel));
  }
  return entries;
}

function main() {
  const errors = [];

  for (const [label, root] of [
    ["skills/zh", ZH_ROOT],
    ["skills/en", EN_ROOT],
  ]) {
    if (!fs.existsSync(root) || !fs.statSync(root).isDirectory()) {
      errors.push(`Missing directory: ${label}`);
    }
  }
  if (errors.length > 0) {
    console.error(errors.join("\n"));
    process.exitCode = 1;
    return;
  }

  // 1. Validate top-level skill directories in skills/zh and skills/en.
  for (const [lang, root] of [
    ["zh", ZH_ROOT],
    ["en", EN_ROOT],
  ]) {
    const dirEntries = fs.readdirSync(root, { withFileTypes: true });
    const skillDirs = [];
    for (const entry of dirEntries) {
      const full = path.join(root, entry.name);
      if (fs.lstatSync(full).isSymbolicLink()) {
        errors.push(`Symlink is forbidden: ${path.relative(REPO_ROOT, full)}`);
        continue;
      }
      if (lang === "en" && entry.isFile() && entry.name === ".translation-manifest.json") {
        continue;
      }
      if (!entry.isDirectory()) {
        errors.push(`Unexpected file in skills/${lang}/: ${entry.name}`);
        continue;
      }
      skillDirs.push(entry.name);
    }
    skillDirs.sort();
    const expected = [...EXPECTED_SKILLS].sort();
    for (const name of expected) {
      if (!skillDirs.includes(name)) errors.push(`Missing skill directory: skills/${lang}/${name}`);
    }
    for (const name of skillDirs) {
      if (!expected.includes(name)) errors.push(`Unexpected skill directory: skills/${lang}/${name}`);
    }
  }

  // 2. Walk all files under skills/zh and skills/en (checking symlinks and nested SKILL.md).
  const zhAllFiles = walkTree(ZH_ROOT, ZH_ROOT, errors);
  const enAllFiles = walkTree(EN_ROOT, EN_ROOT, errors).filter(
    (rel) => rel !== ".translation-manifest.json",
  );

  for (const [lang, files] of [
    ["zh", zhAllFiles],
    ["en", enAllFiles],
  ]) {
    for (const rel of files) {
      if (path.basename(rel) === "SKILL.md" && rel.split("/").length !== 2) {
        errors.push(`Nested SKILL.md is forbidden: skills/${lang}/${rel}`);
      }
    }
  }

  // 3. Validate SKILL.md frontmatter + H1 and ontoplato.json rules for every expected skill.
  for (const skill of EXPECTED_SKILLS) {
    for (const [lang, root] of [
      ["zh", ZH_ROOT],
      ["en", EN_ROOT],
    ]) {
      const skillMdPath = path.join(root, skill, "SKILL.md");
      if (!fs.existsSync(skillMdPath)) {
        errors.push(`Missing SKILL.md: skills/${lang}/${skill}/SKILL.md`);
      } else {
        const content = fs.readFileSync(skillMdPath, "utf8");
        const parsed = parseFrontmatter(content);
        if (parsed.error) {
          errors.push(`skills/${lang}/${skill}/SKILL.md: ${parsed.error}`);
        } else {
          if (parsed.fields.name !== skill) {
            errors.push(
              `skills/${lang}/${skill}/SKILL.md: frontmatter name "${parsed.fields.name ?? ""}" must equal "${skill}"`,
            );
          }
          if (!parsed.fields.description || !parsed.fields.description.trim()) {
            errors.push(`skills/${lang}/${skill}/SKILL.md: frontmatter description must be non-empty`);
          }
          if (parsed.hasMetadataTitle || parsed.fields.metadata !== undefined) {
            errors.push(
              `skills/${lang}/${skill}/SKILL.md: non-standard metadata frontmatter (such as metadata.ontomato.title) is forbidden`,
            );
          }
          if (!firstH1Title(parsed.body)) {
            errors.push(`skills/${lang}/${skill}/SKILL.md: body must have a non-empty '# <Title>' H1 heading`);
          }
        }
      }

      const manifestPath = path.join(root, skill, "ontoplato.json");
      if (EXPECTED_MANIFEST_SKILLS.has(skill)) {
        if (!fs.existsSync(manifestPath)) {
          errors.push(`Missing required ontoplato.json: skills/${lang}/${skill}/ontoplato.json`);
        } else {
          validateOntoplatoJson(manifestPath, skill, errors);
        }
      } else if (fs.existsSync(manifestPath)) {
        errors.push(`Unexpected ontoplato.json: skills/${lang}/${skill}/ontoplato.json`);
      }
    }
  }

  // 4. Compare relative file sets and non-.md byte parity between zh and en (excluding runtime-only artifacts).
  const zhTracked = zhAllFiles.filter((rel) => !isRuntimeOnlyArtifact(rel));
  const enTracked = enAllFiles.filter((rel) => !isRuntimeOnlyArtifact(rel));
  const zhSet = new Set(zhTracked);
  const enSet = new Set(enTracked);

  for (const rel of zhTracked) {
    if (!enSet.has(rel)) {
      errors.push(`Missing English counterpart for skills/zh/${rel}`);
    }
  }
  for (const rel of enTracked) {
    if (!zhSet.has(rel)) {
      errors.push(`Extra file in skills/en/ without zh counterpart: skills/en/${rel}`);
    }
  }
  for (const rel of zhTracked) {
    if (!enSet.has(rel)) continue;
    if (rel.toLowerCase().endsWith(".md")) {
      const enText = fs.readFileSync(path.join(EN_ROOT, rel), "utf8").trim();
      if (!enText) errors.push(`Empty English markdown file: skills/en/${rel}`);
      continue;
    }
    const zhHash = sha256File(path.join(ZH_ROOT, rel));
    const enHash = sha256File(path.join(EN_ROOT, rel));
    if (zhHash !== enHash) {
      errors.push(`Byte mismatch between skills/zh/${rel} and skills/en/${rel}`);
    }
  }

  // 5. Translation manifest (.translation-manifest.json).
  const liveHashes = collectMarkdownHashes(zhTracked);
  if (UPDATE_MANIFEST) {
    const sorted = Object.fromEntries(
      Object.keys(liveHashes)
        .sort()
        .map((key) => [key, liveHashes[key]]),
    );
    fs.writeFileSync(MANIFEST_PATH, `${JSON.stringify(sorted, null, 2)}\n`, "utf8");
    console.log(
      `Updated ${path.relative(REPO_ROOT, MANIFEST_PATH)} (${Object.keys(sorted).length} markdown files).`,
    );
    if (errors.length > 0) {
      console.error("Parity errors remain:\n" + errors.map((e) => `  - ${e}`).join("\n"));
      process.exitCode = 1;
    }
    return;
  }

  if (!fs.existsSync(MANIFEST_PATH)) {
    errors.push(
      `Missing ${path.relative(REPO_ROOT, MANIFEST_PATH)}; run check-parity.mjs --update-manifest`,
    );
  } else {
    let manifest;
    try {
      manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, "utf8"));
    } catch (error) {
      errors.push(`Invalid JSON in ${path.relative(REPO_ROOT, MANIFEST_PATH)}: ${error.message}`);
    }
    if (manifest && typeof manifest === "object" && !Array.isArray(manifest)) {
      for (const [rel, hash] of Object.entries(liveHashes)) {
        if (!(rel in manifest)) {
          errors.push(`Missing entry in .translation-manifest.json: ${rel}`);
        } else if (manifest[rel] !== hash) {
          errors.push(
            `Translation drift detected for ${rel}: zh SHA-256 changed (update skills/en/${rel} and run --update-manifest)`,
          );
        }
      }
      for (const rel of Object.keys(manifest)) {
        if (!(rel in liveHashes)) {
          errors.push(`Stale entry in .translation-manifest.json: ${rel}`);
        }
      }
    } else if (manifest !== undefined) {
      errors.push(`${path.relative(REPO_ROOT, MANIFEST_PATH)} must be a JSON object`);
    }
  }

  if (errors.length > 0) {
    console.error(`Skill parity check failed (${errors.length} issue(s)):\n` + errors.map((e) => `  - ${e}`).join("\n"));
    process.exitCode = 1;
    return;
  }

  console.log(
    `Skill parity check passed: ${EXPECTED_SKILLS.length} skills, ${Object.keys(liveHashes).length} markdown pairs verified.`,
  );
}

main();

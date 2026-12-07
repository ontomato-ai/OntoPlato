#!/usr/bin/env node

import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const CATEGORY_ORDER = ["breaking", "feat", "fix", "docs", "other"];

const LABELS = {
  en: {
    draftNotice:
      "> Draft generated from git commits between `{from}` and `{to}`. Rewrite commit lines into reader-facing prose and verify the Upgrade and Incompatible Changes section before publishing.",
    sections: {
      breaking: "Upgrade and Incompatible Changes",
      feat: "Features",
      fix: "Fixes",
      docs: "Documentation",
      other: "Other Changes",
    },
    noneBreaking: "None.",
  },
  zh: {
    draftNotice:
      "> 本草稿由 `{from}` 至 `{to}` 之间的提交说明生成。发布前请改写为面向读者的说明，并逐项核实「升级与不兼容改动」一节。",
    sections: {
      breaking: "升级与不兼容改动",
      feat: "新增功能",
      fix: "问题修复",
      docs: "文档更新",
      other: "其他改动",
    },
    noneBreaking: "无。",
  },
};

const CONVENTIONAL_RE = /^([a-z][a-z0-9-]*)(?:\(([^)]+)\))?(!)?:\s*(.+)$/i;
const BREAKING_FOOTER_RE = /^BREAKING[- ]CHANGE:\s*(.+)$/im;

export function parseArgs(argv) {
  const options = {
    from: "",
    to: "",
    version: "",
    lang: "en",
    repo: process.cwd(),
    output: "",
    help: false,
  };
  const positional = [];

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "-h" || arg === "--help") {
      options.help = true;
      continue;
    }
    const takeValue = (flag) => {
      const value = argv[i + 1];
      if (value === undefined || value.startsWith("-")) {
        throw new Error(`Missing value for ${flag}`);
      }
      i += 1;
      return value;
    };
    if (arg === "--from") {
      options.from = takeValue(arg);
    } else if (arg === "--to") {
      options.to = takeValue(arg);
    } else if (arg === "--version") {
      options.version = takeValue(arg);
    } else if (arg === "--lang") {
      options.lang = takeValue(arg);
    } else if (arg === "--repo") {
      options.repo = resolve(takeValue(arg));
    } else if (arg === "--output" || arg === "-o") {
      options.output = takeValue(arg);
    } else if (arg.startsWith("-")) {
      throw new Error(`Unknown option: ${arg}`);
    } else {
      positional.push(arg);
    }
  }

  if (!options.from && positional.length > 0) {
    options.from = positional.shift();
  }
  if (!options.to && positional.length > 0) {
    options.to = positional.shift();
  }
  if (positional.length > 0) {
    throw new Error(`Unexpected positional arguments: ${positional.join(" ")}`);
  }

  if (!options.help) {
    if (!options.from || !options.to) {
      throw new Error("Both --from and --to git refs (or two positional refs) are required.");
    }
    if (options.lang !== "en" && options.lang !== "zh") {
      throw new Error(`Unsupported --lang value "${options.lang}". Use "en" or "zh".`);
    }
    if (!options.version) {
      options.version = options.to.replace(/^v(?=\d)/, "");
    }
  }

  return options;
}

export function usage() {
  return [
    "Generate a release-notes Markdown draft from git commits between two tags or refs.",
    "",
    "Usage:",
    "  node scripts/generate-release-notes.mjs --from <ref> --to <ref> [options]",
    "  node scripts/generate-release-notes.mjs <from-ref> <to-ref> [options]",
    "",
    "Options:",
    "  --from <ref>       Starting git tag or ref (exclusive)",
    "  --to <ref>         Ending git tag or ref (inclusive)",
    "  --version <ver>    Heading version (default: --to without leading 'v')",
    "  --lang <en|zh>     Draft language (default: en)",
    "  --repo <dir>       Git repository path (default: current working directory)",
    "  -o, --output <file> Write draft to a file instead of stdout",
    "  -h, --help         Show this help message",
  ].join("\n");
}

export function parseCommitRecord(hash, subject, body = "") {
  const trimmedSubject = subject.trim();
  const shortHash = hash.trim().slice(0, 8);
  const match = CONVENTIONAL_RE.exec(trimmedSubject);
  const footerMatch = BREAKING_FOOTER_RE.exec(body);

  let type = "other";
  let scope = "";
  let description = trimmedSubject;
  let breaking = Boolean(footerMatch);

  if (match) {
    type = match[1].toLowerCase();
    scope = match[2] ? match[2].trim() : "";
    if (match[3] === "!") {
      breaking = true;
    }
    description = match[4].trim();
  }

  const breakingNote = footerMatch ? footerMatch[1].trim() : "";

  return {
    hash: hash.trim(),
    shortHash,
    subject: trimmedSubject,
    type,
    scope,
    description,
    breaking,
    breakingNote,
  };
}

export function readCommitsBetween(repoDir, fromRef, toRef) {
  let raw;
  try {
    raw = execFileSync(
      "git",
      ["log", "--no-merges", "--format=%H%x1f%s%x1f%b%x1e", `${fromRef}..${toRef}`],
      {
        cwd: repoDir,
        encoding: "utf8",
        stdio: ["ignore", "pipe", "pipe"],
      }
    );
  } catch (error) {
    const stderr = error?.stderr ? String(error.stderr).trim() : String(error);
    throw new Error(`Failed to read git log for ${fromRef}..${toRef}: ${stderr}`, {
      cause: error,
    });
  }

  return raw
    .split("\x1e")
    .map((entry) => entry.trim())
    .filter(Boolean)
    .map((entry) => {
      const [hash = "", subject = "", body = ""] = entry.split("\x1f");
      return parseCommitRecord(hash, subject, body);
    });
}

function formatCommitBullet(commit) {
  const scopePrefix = commit.scope ? `**${commit.scope}**: ` : "";
  const detail = commit.breaking && commit.breakingNote ? ` — ${commit.breakingNote}` : "";
  return `- ${scopePrefix}${commit.description}${detail} (\`${commit.shortHash}\`)`;
}

export function renderReleaseNotesDraft({ from, to, version, lang = "en", commits }) {
  const copy = LABELS[lang];
  if (!copy) {
    throw new Error(`Unsupported language: ${lang}`);
  }

  const groups = {
    breaking: [],
    feat: [],
    fix: [],
    docs: [],
    other: [],
  };

  for (const commit of commits) {
    if (commit.breaking) {
      groups.breaking.push(commit);
    }
    if (commit.type === "feat") {
      groups.feat.push(commit);
    } else if (commit.type === "fix") {
      groups.fix.push(commit);
    } else if (commit.type === "docs") {
      groups.docs.push(commit);
    } else {
      groups.other.push(commit);
    }
  }

  const lines = [
    `## ${version}`,
    "",
    copy.draftNotice.replace("{from}", from).replace("{to}", to),
    "",
  ];

  for (const key of CATEGORY_ORDER) {
    const items = groups[key];
    if (key !== "breaking" && items.length === 0) {
      continue;
    }

    lines.push(`### ${copy.sections[key]}`);
    lines.push("");

    if (items.length === 0) {
      lines.push(copy.noneBreaking);
    } else {
      for (const commit of items) {
        lines.push(formatCommitBullet(commit));
      }
    }
    lines.push("");
  }

  return `${lines.join("\n").trimEnd()}\n`;
}

export function main(argv = process.argv.slice(2)) {
  const options = parseArgs(argv);
  if (options.help) {
    process.stdout.write(`${usage()}\n`);
    return;
  }

  const commits = readCommitsBetween(options.repo, options.from, options.to);
  const markdown = renderReleaseNotesDraft({
    from: options.from,
    to: options.to,
    version: options.version,
    lang: options.lang,
    commits,
  });

  if (options.output) {
    const outPath = resolve(options.output);
    mkdirSync(dirname(outPath), { recursive: true });
    writeFileSync(outPath, markdown, "utf8");
  } else {
    process.stdout.write(markdown);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    main();
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exit(1);
  }
}

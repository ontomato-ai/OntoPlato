import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { parseCommitRecord, renderReleaseNotesDraft } from "./generate-release-notes.mjs";

const SCRIPT = resolve(dirname(fileURLToPath(import.meta.url)), "generate-release-notes.mjs");

function git(cwd, args) {
  return execFileSync("git", args, {
    cwd,
    encoding: "utf8",
    env: {
      ...process.env,
      GIT_AUTHOR_NAME: "Test Author",
      GIT_AUTHOR_EMAIL: "test@example.com",
      GIT_COMMITTER_NAME: "Test Author",
      GIT_COMMITTER_EMAIL: "test@example.com",
    },
  });
}

function withTempRepo(fn) {
  const dir = mkdtempSync(join(tmpdir(), "release-notes-test-"));
  try {
    git(dir, ["init", "-q", "-b", "main"]);
    writeFileSync(join(dir, "README.md"), "initial\n", "utf8");
    git(dir, ["add", "README.md"]);
    git(dir, ["commit", "-q", "-m", "chore: initial commit"]);
    git(dir, ["tag", "v5.0.0"]);
    fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("parseCommitRecord classifies conventional types, scopes, and breaking markers", () => {
  const breakingBang = parseCommitRecord(
    "abcdef123456",
    "feat(deploy)!: rename default database name (#42)"
  );
  assert.equal(breakingBang.type, "feat");
  assert.equal(breakingBang.scope, "deploy");
  assert.equal(breakingBang.breaking, true);
  assert.equal(breakingBang.description, "rename default database name (#42)");
  assert.equal(breakingBang.shortHash, "abcdef12");

  const breakingFooter = parseCommitRecord(
    "1234567890ab",
    "refactor: remove legacy observe endpoints",
    "Details here.\n\nBREAKING CHANGE: /api/observe/agent/* now returns 404."
  );
  assert.equal(breakingFooter.type, "refactor");
  assert.equal(breakingFooter.breaking, true);
  assert.equal(breakingFooter.breakingNote, "/api/observe/agent/* now returns 404.");

  const plain = parseCommitRecord("999999999999", "Update changelog manually");
  assert.equal(plain.type, "other");
  assert.equal(plain.breaking, false);
});

test("renderReleaseNotesDraft always includes Upgrade and Incompatible Changes when none exist", () => {
  const commits = [parseCommitRecord("11111111aaaa", "fix(auth): keep plugin failure reason")];
  const en = renderReleaseNotesDraft({
    from: "v5.0.0",
    to: "v5.0.1",
    version: "5.0.1",
    lang: "en",
    commits,
  });
  assert.match(en, /^## 5\.0\.1/m);
  assert.match(en, /### Upgrade and Incompatible Changes\n\nNone\./);
  assert.match(en, /### Fixes\n\n- \*\*auth\*\*: keep plugin failure reason \(`11111111`\)/);
  assert.doesNotMatch(en, /### Features/);

  const zh = renderReleaseNotesDraft({
    from: "v5.0.0",
    to: "v5.0.1",
    version: "5.0.1",
    lang: "zh",
    commits,
  });
  assert.match(zh, /### 升级与不兼容改动\n\n无。/);
  assert.match(zh, /### 问题修复/);
});

test("CLI reads commits between two tags, skips merge commits, and writes output file", () => {
  withTempRepo((dir) => {
    writeFileSync(join(dir, "a.txt"), "feature\n", "utf8");
    git(dir, ["add", "a.txt"]);
    git(dir, ["commit", "-q", "-m", "feat(query): support metric presets"]);

    git(dir, ["checkout", "-q", "-b", "topic"]);
    writeFileSync(join(dir, "b.txt"), "fix\n", "utf8");
    git(dir, ["add", "b.txt"]);
    git(dir, [
      "commit",
      "-q",
      "-m",
      "fix(praxis)!: require caller credentials",
      "-m",
      "BREAKING CHANGE: Remove shared service password.",
    ]);
    git(dir, ["checkout", "-q", "main"]);
    git(dir, ["merge", "-q", "--no-ff", "topic", "-m", "merge: topic into main"]);
    git(dir, ["tag", "v5.0.1"]);

    const outFile = join(dir, "out", "draft.md");
    const result = spawnSync(
      process.execPath,
      [SCRIPT, "--repo", dir, "--from", "v5.0.0", "--to", "v5.0.1", "--output", outFile],
      { encoding: "utf8" }
    );
    assert.equal(result.status, 0, result.stderr);

    const content = readFileSync(outFile, "utf8");
    assert.match(content, /^## 5\.0\.1/m);
    assert.match(content, /### Upgrade and Incompatible Changes/);
    assert.match(content, /Remove shared service password\./);
    assert.match(content, /support metric presets/);
    assert.doesNotMatch(content, /initial commit/);
    assert.doesNotMatch(content, /merge: topic into main/);
  });
});

test("CLI exits non-zero when refs are missing or invalid", () => {
  withTempRepo((dir) => {
    const missingArgs = spawnSync(process.execPath, [SCRIPT], { encoding: "utf8" });
    assert.notEqual(missingArgs.status, 0);

    const badRef = spawnSync(
      process.execPath,
      [SCRIPT, "--repo", dir, "--from", "v5.0.0", "--to", "v9.9.9"],
      { encoding: "utf8" }
    );
    assert.notEqual(badRef.status, 0);
  });
});

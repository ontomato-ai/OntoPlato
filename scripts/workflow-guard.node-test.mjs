// This repository is public: its workflows must not name internal hosts or internal
// credentials, and a self-hosted runner must never pick up a pull request (anyone can
// open one and run code on it).
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const github = join(root, ".github");

function files(directory) {
  return readdirSync(directory).flatMap((name) => {
    const path = join(directory, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

const INTERNAL = [
  /\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b/,
  /\b192\.168\.\d{1,3}\.\d{1,3}\b/,
  /uino\.(com|cn)/i,
  /\bHARBOR_[A-Z_]+/,
  /\bGITLAB_[A-Z_]+/,
  /\bNAS_[A-Z_]+/,
];

test("workflow files name no internal hosts or credentials", () => {
  for (const file of files(github)) {
    const text = readFileSync(file, "utf8");
    for (const pattern of INTERNAL) {
      assert.doesNotMatch(text, pattern, `${relative(root, file)} matches ${pattern}`);
    }
  }
});

test("no workflow triggered by pull requests uses a self-hosted runner", () => {
  for (const file of files(join(github, "workflows"))) {
    const text = readFileSync(file, "utf8");
    if (/^\s*pull_request(_target)?\s*:/m.test(text) || /\bpull_request(_target)?\b/.test(text.split(/^jobs:/m)[0])) {
      assert.doesNotMatch(text, /self-hosted/, `${relative(root, file)} runs pull requests on a self-hosted runner`);
    }
  }
});

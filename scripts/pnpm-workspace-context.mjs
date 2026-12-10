// Single-repository pnpm workspace build context shared by Node image builders.
// Host-side metadata context collector: copies only package and workspace/lock
// metadata from the repository Git root into a new exclusive destination. It
// does not resolve workspace members, parse workspace YAML, run pnpm, or write
// runtime compatibility metadata. copyWorkspace then adds the selected owners'
// Git-visible sources next to the captured metadata.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  realpathSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { dirname, isAbsolute, join, relative } from "node:path";
import { canonical, output } from "./build-support.mjs";

const ROOT_METADATA = ["package.json", "pnpm-workspace.yaml", "pnpm-lock.yaml"];
const INSTALL_FIELDS = [
  "name", "version", "private", "packageManager", "engines", "os", "cpu", "libc",
  "dependencies", "devDependencies", "optionalDependencies", "peerDependencies",
  "dependenciesMeta", "peerDependenciesMeta", "bundledDependencies", "bundleDependencies",
  "bin", "directories", "pnpm", "resolutions", "license", "licenses",
];
const INSTALL_HOOKS = [
  "pnpm:devPreinstall", "preinstall", "install", "postinstall", "preprepare", "prepare", "postprepare",
];
// Build and dependency directories, matching the repository's .gitignore.
const FORBIDDEN = new Set(["node_modules", ".git", ".build", "dist", "target", "coverage"]);

function git(root, args) {
  return execFileSync("git", ["-C", root, ...args], {
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
}

function isCandidate(path) {
  if (path.split("/").slice(0, -1).some((part) => FORBIDDEN.has(part))) return false;
  return ROOT_METADATA.includes(path) || path.endsWith("/package.json");
}

// Read through the real path so a metadata symlink cannot leave the source root.
function readInside(root, path) {
  const real = realpathSync(join(root, path));
  const outside = relative(root, real);
  if (outside.startsWith("..") || isAbsolute(outside))
    throw new Error(`metadata path escapes its source root: ${path}`);
  return readFileSync(real);
}

function sha256(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

function sourceMetadata(root) {
  const listed = git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]);
  const contents = new Map();
  const candidates = listed
    .split("\0")
    .filter(isCandidate)
    .sort()
    .map((path) => {
      const bytes = readInside(root, path);
      contents.set(path, bytes);
      return { path, sha256: sha256(bytes) };
    });
  return {
    facts: {
      head: git(root, ["rev-parse", "HEAD"]).trim(),
      worktreeDirty: git(root, ["status", "--porcelain", "-z", "--", "."]).length > 0,
      candidates,
    },
    contents,
  };
}

function resolveSourceRoot(root) {
  const real = realpathSync(root);
  const top = realpathSync(git(real, ["rev-parse", "--show-toplevel"]).trim());
  const rel = relative(top, real);
  if (rel.startsWith("..") || isAbsolute(rel))
    throw new Error(`source root must be inside a Git work tree: ${root}`);
  return real;
}

function assertRootMetadata(candidates) {
  const paths = new Set(candidates.map((candidate) => candidate.path));
  for (const path of ROOT_METADATA)
    if (!paths.has(path)) throw new Error(`workspace is missing root metadata ${path}`);
}

function prepareDestination(destination) {
  if (existsSync(destination)) {
    if (!statSync(destination).isDirectory())
      throw new Error(`destination is not a directory: ${destination}`);
    if (readdirSync(destination).length > 0)
      throw new Error(`destination must be empty: ${destination}`);
  } else {
    mkdirSync(destination, { recursive: true });
  }
}

export function collectMetadataContext({ root, appImporter, destination }) {
  if (typeof root !== "string" || root === "")
    throw new Error("root must be a repository path");
  if (typeof appImporter !== "string" || appImporter === "")
    throw new Error("appImporter must be a workspace-relative path");
  if (typeof destination !== "string" || destination === "")
    throw new Error("destination must be a path");
  const resolvedRoot = resolveSourceRoot(root);
  prepareDestination(destination);

  const collected = sourceMetadata(resolvedRoot);
  assertRootMetadata(collected.facts.candidates);

  const manifest = collected.contents.get(`${appImporter}/package.json`);
  if (manifest === undefined)
    throw new Error(`workspace has no ${appImporter}/package.json`);
  const application = JSON.parse(manifest).name;
  if (typeof application !== "string" || application === "")
    throw new Error(`${appImporter}/package.json has no package name`);

  for (const [path, bytes] of collected.contents) {
    const target = join(destination, "sources", path);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, bytes);
  }

  const after = sourceMetadata(resolvedRoot).facts;
  if (canonical(after) !== canonical(collected.facts))
    throw new Error("workspace changed while collecting metadata");

  // Image labels own source identity. Dependency inputs contain only metadata
  // so a source-only commit can reuse the same installation layer.
  const record = {
    appImporter,
    application,
    candidates: collected.facts.candidates,
  };
  writeFileSync(join(destination, "inputs.json"), `${JSON.stringify(record, null, 2)}\n`);
  return record;
}

// Build inputs only, at any depth: never the store, history, outputs, tests
// or secrets. Mirrors the forbidden set plus the test/env exclusions the
// app stage allows.
const WORKSPACE_EXCLUDE = new Set([
  "node_modules",
  ".git",
  ".build",
  "dist",
  "target",
  "coverage",
  "__tests__",
]);
// Only Git-visible files enter the workspace copy: git tracked plus new
// unignored files, further limited to the build's actual inputs (root
// metadata, apps and packages). Ignored build outputs, local configs and
// out-of-source docs never enter the context; resource markdown under the
// package resource dirs is kept. No second packlist: git is the authority.
const WORKSPACE_ROOT_FILES = new Set(["package.json", "pnpm-workspace.yaml", "pnpm-lock.yaml"]);
const RESOURCE_DIRS = new Set(["prompts", "skills", "data", "resources", "chart-maps", "builtin-panels"]);
const TEST_FILE = /(\.(node-)?test\.[^/]+|\.spec\.[^/]+|^test_[^/]+\.py)$/;

function workspaceAllowed(path) {
  const parts = path.split("/");
  if (parts.length === 1) return WORKSPACE_ROOT_FILES.has(path);
  if (parts[0] !== "apps" && parts[0] !== "packages") return false;
  if (parts.some((part) => WORKSPACE_EXCLUDE.has(part))) return false;
  const base = parts.at(-1);
  if (base === ".env" || base === ".npmrc" || base.startsWith(".env.")) return false;
  if (TEST_FILE.test(base)) return false;
  return !(base.endsWith(".md") && !parts.some((part) => RESOURCE_DIRS.has(part)));
}

// Scoped builders pass the transitive owner list; the workbench passes none
// and keeps every JS owner of the record. Every named owner must exist in the
// captured record so a wrong name fails instead of shipping missing sources.
function selectOwners(owned, owners) {
  if (owners === undefined) return owned;
  for (const dir of owners)
    if (!owned.has(dir)) throw new Error(`workspace has no package ${dir}`);
  return new Set(owners);
}

export function copyWorkspace(root, context, record, owners) {
  // All metadata comes from the collector's captured bytes, never a second
  // live read: a manifest or lock edited after collection must not silently
  // change this build's inputs.
  const captured = new Set(record.candidates.map((candidate) => candidate.path));
  for (const rel of captured) {
    if (!workspaceAllowed(rel)) continue;
    const from = join(context, "sources", rel);
    if (!existsSync(from)) throw new Error(`collector metadata is missing: ${rel}`);
    const dest = join(context, "workspace", rel);
    mkdirSync(dirname(dest), { recursive: true });
    cpSync(from, dest);
  }
  // Scope follows the record: only directories that own a non-root
  // package.json manifest in the captured listing. A Java tree (pom without
  // package.json) never appears there, so it never enters.
  const owned = new Set();
  for (const candidate of record.candidates) {
    if (WORKSPACE_ROOT_FILES.has(candidate.path)) continue;
    if (!candidate.path.endsWith("/package.json")) continue;
    owned.add(candidate.path.slice(0, -"/package.json".length));
  }
  const selected = selectOwners(owned, owners);
  // Cached Git entries still include unstaged deletions, which are no longer build inputs.
  const deleted = new Set(git(root, ["ls-files", "--deleted", "-z"]).split("\0"));
  const files = output("git", [
    "-C",
    root,
    "ls-files",
    "--cached",
    "--others",
    "--exclude-standard",
    "-z",
  ])
    .split("\0")
    .filter((path) => path !== "" && !deleted.has(path));
  for (const rel of files) {
    if (!workspaceAllowed(rel)) continue;
    // Metadata already came from the captured bytes above; a live second
    // read here would silently overwrite it.
    if (captured.has(rel)) continue;
    if (![...selected].some((dir) => rel.startsWith(`${dir}/`)))
      continue;
    const dest = join(context, "workspace", rel);
    mkdirSync(dirname(dest), { recursive: true });
    cpSync(join(root, rel), dest);
  }
}

const WORKSPACE_DEP_FIELDS = ["dependencies", "optionalDependencies", "peerDependencies"];

// Derive the minimal workspace owners from captured workspace:* dependencies,
// starting at record.appImporter, so unrelated workspace edits never invalidate this image.
export function workspaceOwners(context, record) {
  const byName = new Map();
  const byDir = new Map();
  for (const candidate of record.candidates) {
    if (WORKSPACE_ROOT_FILES.has(candidate.path) || !candidate.path.endsWith("/package.json")) continue;
    const dir = candidate.path.slice(0, -"/package.json".length);
    const manifest = JSON.parse(readFileSync(join(context, "sources", candidate.path), "utf8"));
    const deps = [];
    for (const field of WORKSPACE_DEP_FIELDS) {
      for (const [name, spec] of Object.entries(manifest[field] ?? {})) {
        if (typeof spec === "string" && spec.startsWith("workspace:")) deps.push(name);
      }
    }
    const node = { dir, name: manifest.name, deps };
    byDir.set(dir, node);
    if (typeof manifest.name === "string" && manifest.name !== "") byName.set(manifest.name, node);
  }
  const entry = byDir.get(record.appImporter);
  if (!entry) throw new Error(`workspace has no package ${record.appImporter}`);
  const selected = new Set();
  const queue = [entry];
  const visited = new Set([entry.dir]);
  while (queue.length > 0) {
    const current = queue.shift();
    selected.add(current.dir);
    for (const depName of current.deps) {
      const next = byName.get(depName);
      if (!next || visited.has(next.dir)) continue;
      visited.add(next.dir);
      queue.push(next);
    }
  }
  return [...selected].sort();
}

export function copyWorkspaceWithInstallMetadata(root, context, record, owners) {
  // The build uses the full captured manifests. Only the earlier install layer gets projections.
  copyWorkspace(root, context, record, owners);
  const candidates = record.candidates.map((candidate) => {
    const { path } = candidate;
    if (path !== "package.json" && !path.endsWith("/package.json")) return candidate;
    const file = join(context, "sources", path);
    const manifest = JSON.parse(readFileSync(file, "utf8"));
    // Hooks can read the manifest or invoke another script from it.
    if (INSTALL_HOOKS.some((hook) => Object.hasOwn(manifest.scripts ?? {}, hook))) return candidate;
    const install = Object.fromEntries(INSTALL_FIELDS
      .filter((field) => Object.hasOwn(manifest, field))
      .map((field) => [field, manifest[field]]));
    const bytes = `${JSON.stringify(install, null, 2)}\n`;
    writeFileSync(file, bytes);
    return { path, sha256: sha256(bytes) };
  });
  writeFileSync(join(context, "inputs.json"), `${JSON.stringify({ ...record, candidates }, null, 2)}\n`);
}

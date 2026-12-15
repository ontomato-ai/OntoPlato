import { afterEach, expect, it } from "vitest";
import { appendFile, mkdtemp, mkdir, writeFile, readFile, rm, symlink } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { WorkspaceGit } from "../workspace-git";
import { removeWorkerFiles } from "../worker";
import { WORKSPACE_FILE_BYTES } from "@ontomato/contracts/workspaces";
let root: string;
afterEach(async () => { if (root) await rm(root, { recursive: true, force: true }); });
async function repository() {
  root = await mkdtemp(path.join(os.tmpdir(), "ontomato-workspace-"));
  const git = new WorkspaceGit(path.join(root, "source"));
  await git.initialize();
  return git;
}
it("exports a selected commit independently of the draft and restores without rewriting history", async () => {
  const git = await repository();
  const initial = await git.head();
  await git.replace([{ path: "index.html", content: "first", encoding: "utf8" }, { path: "image.bin", content: "AAEC/w==", encoding: "base64" }]);
  const first = await git.commit("First turn");
  expect(await git.commit("Unchanged turn")).toBe(first);
  await git.replace([{ path: "index.html", content: "second", encoding: "utf8" }]);
  const second = await git.commit("Second turn");
  await writeFile(path.join(git.tree, "index.html"), "uncommitted");
  const exported = await git.export(first);
  expect(Buffer.from(exported.files.find(f => f.path === "index.html")!.content, "base64").toString()).toBe("first");
  expect(exported.files.find(f => f.path === "image.bin")!.content).toBe("AAEC/w==");
  expect(await git.diff(first, second)).toContain("+second");
  expect(await git.sourceDiff("working")).toMatchObject({
    patch: expect.stringContaining("+uncommitted"), from: second, to: "working", commit: null, materialized: true,
  });
  const latest = await git.sourceDiff("latest");
  expect(latest).toMatchObject({
    patch: expect.stringContaining("+second"), from: first, to: second, commit: { id: second, parentIds: [first] },
  });
  expect(await git.sourceDiff(first)).toMatchObject({ from: initial, to: first, commit: { id: first, parentIds: [initial] } });
  expect(await git.sourceDiff(initial)).toMatchObject({ patch: "", from: null, to: initial, commit: { parentIds: [] } });
  await git.replace(exported.files);
  const restored = await git.commit(`Restore ${first}`);
  expect(restored).not.toBe(first);
  expect((await git.history(0, 10)).map(c => c.id)).toEqual([restored, second, first, initial]);
  expect((await git.content("index.html")).toString()).toBe("first");
});

it("lists only source paths that the workspace content endpoint accepts", async () => {
  const git = await repository();
  await mkdir(path.join(git.tree, ".git"));
  await writeFile(path.join(git.tree, ".git", "HEAD"), "ref: refs/heads/main");
  await writeFile(path.join(git.tree, "index.html"), "source");

  expect(await git.files()).toEqual([{ path: "index.html", size: 6 }]);
});

it("counts files outside the list's path contract toward the commit size limit", async () => {
  const git = await repository();
  await writeFile(path.join(git.tree, "oversized\\source"), Buffer.alloc(WORKSPACE_FILE_BYTES + 1));

  expect(await git.files()).toEqual([]);
  await expect(git.commit("Oversized change")).rejects.toMatchObject({
    status: 413,
    code: "SOURCE_TOO_LARGE",
  });
});

it("reports that missing objects, non-commits, and unrelated commits are outside the workspace history", async () => {
  const git = await repository();
  const head = await git.head();
  const tree = (await git.git("rev-parse", "HEAD^{tree}")).toString().trim();
  const source = path.join(git.tree, "index.html");
  await writeFile(source, "source");
  const blob = (await git.git("hash-object", "-w", source)).toString().trim();
  const unrelated = (await git.git("commit-tree", tree, "-m", "Unrelated commit")).toString().trim();

  for (const commit of ["1".repeat(40), tree, blob, unrelated]) {
    await expect(git.export(commit)).rejects.toMatchObject({
      status: 404,
      code: "NOT_FOUND",
      message: "Commit is not in this workspace's history",
    });
  }
  await expect(git.sourceDiff(unrelated)).rejects.toMatchObject({
    status: 404, code: "NOT_FOUND", message: "Commit not found",
  });
  await expect(git.export(head)).resolves.toEqual({ commit: head, files: [] });
});

it("propagates an underlying Git failure during export", async () => {
  const git = await repository();
  const head = await git.head();
  await appendFile(path.join(git.repository, "config"), "\n[invalid\n");

  await expect(git.export(head)).rejects.toMatchObject({ code: 128 });
});

it("rejects invalid uploads before replacing source and never reads outside the tree", async () => {
  const git = await repository();
  await git.replace([{ path: "index.html", content: "kept", encoding: "utf8" }]);
  await expect(git.replace([{ path: "../escape", content: "bad", encoding: "utf8" }])).rejects.toThrow();
  await expect(git.replace([{ path: "big", content: "a".repeat(WORKSPACE_FILE_BYTES + 1), encoding: "utf8" }])).rejects.toThrow("size limit");
  expect((await git.content("index.html")).toString()).toBe("kept");
  await writeFile(path.join(root, "private"), "private");
  await symlink(path.join(root, "private"), path.join(git.tree, "link"));
  await expect(git.content("link")).rejects.toThrow("escapes");
});
it("deleting a session's source mapping preserves the global repository", async () => {
  const git = await repository();
  await writeFile(path.join(git.tree, "index.html"), "persistent");
  const session = path.join(root, "session");
  await mkdir(session);
  await symlink(git.tree, path.join(session, "work"));
  await removeWorkerFiles(session);
  expect(await readFile(path.join(git.tree, "index.html"), "utf8")).toBe("persistent");
  await git.commit("Next session");
  expect((await git.history(0, 10))[0].message).toBe("Next session");
});

it("keeps a sync's live snapshot readable as an ancestor without replacing the working history", async () => {
  const git = await repository();
  const file = (content: string) => ({ path: "application.json", content, encoding: "utf8" as const });
  await git.replace([file("Unpublished")]);
  const previous = await git.commit("Unpublished change");
  const result = await git.importMerge([file("Merged source")], [file("Live definition")], "Sync");
  expect(await git.head()).toBe(result.commit);
  expect((await git.history(0, 1))[0]?.parentIds).toEqual([previous, result.baselineCommit]);
  expect(await git.content("application.json", result.baselineCommit)).toEqual(Buffer.from("Live definition"));
  expect(await git.content("application.json", previous)).toEqual(Buffer.from("Unpublished"));
  expect(await git.content("application.json")).toEqual(Buffer.from("Merged source"));
});

it("commits only the specified files without pulling in unrelated edits or staged entries", async () => {
  const git = await repository();
  const initial = await git.head();
  await writeFile(path.join(git.tree, "a.txt"), "from-conv-a");
  await writeFile(path.join(git.tree, "b.txt"), "from-conv-b");
  await writeFile(path.join(git.tree, "staged.txt"), "unrelated-staged");
  await git.git("add", "--", "staged.txt");

  const commitA = await git.commitFiles(["a.txt"], "Add a.txt");
  expect(commitA).not.toBe(initial);
  expect((await git.committedFiles(commitA)).map(f => f.path)).toEqual(["a.txt"]);

  const commitB = await git.commitFiles(["b.txt"], "Add b.txt");
  expect(commitB).not.toBe(commitA);
  expect((await git.committedFiles(commitB)).map(f => f.path)).toEqual(["a.txt", "b.txt"]);
  expect(await git.diff(commitA, commitB)).toContain("b.txt");
  expect(await git.diff(commitA, commitB)).not.toContain("staged.txt");

  // Supports deleting a tracked file and literal pathspecs with glob characters.
  await writeFile(path.join(git.tree, "[x].txt"), "literal");
  await writeFile(path.join(git.tree, "x.txt"), "uncommitted");
  await rm(path.join(git.tree, "a.txt"));
  const commitC = await git.commitFiles(["a.txt", "[x].txt"], "Replace a with [x]");
  expect((await git.committedFiles(commitC)).map(f => f.path)).toEqual(["[x].txt", "b.txt"]);
  expect((await git.history(0, 10)).map(c => c.id)).toEqual([commitC, commitB, commitA, initial]);
});

it("rejects invalid commitFiles inputs, escaping paths, unchanged files, and git lock contention", async () => {
  const git = await repository();
  await writeFile(path.join(git.tree, "kept.txt"), "v1");
  await git.commitFiles(["kept.txt"], "Initial file");
  await mkdir(path.join(git.tree, "sub"));
  await writeFile(path.join(git.tree, "sub", "child.txt"), "child");

  await expect(git.commitFiles([], "Empty list")).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });
  await expect(git.commitFiles(["kept.txt"], "   ")).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });
  await expect(git.commitFiles(["../escape.txt"], "Escape")).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });
  await expect(git.commitFiles(["/etc/passwd"], "Absolute")).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });
  await expect(git.commitFiles([".git/config"], "Dotgit")).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });
  await expect(git.commitFiles(["sub"], "Directory")).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });

  await writeFile(path.join(root, "outside.txt"), "secret");
  await symlink(path.join(root, "outside.txt"), path.join(git.tree, "escape-link"));
  await expect(git.commitFiles(["escape-link"], "Symlink escape")).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });

  await expect(git.commitFiles(["kept.txt"], "No changes")).rejects.toMatchObject({ status: 400, code: "NOTHING_TO_COMMIT" });
  await expect(git.commitFiles(["missing.txt"], "Missing")).rejects.toMatchObject({ status: 400, code: "NOTHING_TO_COMMIT" });

  await writeFile(path.join(git.tree, "kept.txt"), "v2");
  await writeFile(path.join(git.repository, "index.lock"), "");
  await expect(git.commitFiles(["kept.txt"], "Locked")).rejects.toMatchObject({
    status: 409,
    code: "COMMIT_LOCKED",
    message: expect.stringMatching(/retry/i),
  });
});

it("lists uncommitted working-tree modifications, deletions, untracked, and staged-new files relative to HEAD", async () => {
  const git = await repository();
  await git.replace([
    { path: "kept.txt", content: "v1", encoding: "utf8" },
    { path: "modified.txt", content: "v1", encoding: "utf8" },
    { path: "deleted.txt", content: "v1", encoding: "utf8" },
    { path: "reverted.txt", content: "v1", encoding: "utf8" },
  ]);
  await git.commit("Base");

  await writeFile(path.join(git.tree, "modified.txt"), "v2");
  await rm(path.join(git.tree, "deleted.txt"));
  await mkdir(path.join(git.tree, "panels", "main"), { recursive: true });
  await writeFile(path.join(git.tree, "panels", "main", "panel.html"), "<div/>");
  await writeFile(path.join(git.tree, "staged-new.txt"), "staged");
  await git.git("add", "--", "staged-new.txt");
  await writeFile(path.join(git.tree, "reverted.txt"), "v2");
  await git.git("add", "--", "reverted.txt");
  await writeFile(path.join(git.tree, "reverted.txt"), "v1");
  await mkdir(path.join(git.tree, ".git"));
  await writeFile(path.join(git.tree, ".git", "HEAD"), "ignored");

  expect(await git.uncommittedFiles()).toEqual([
    "deleted.txt",
    "modified.txt",
    "panels/main/panel.html",
    "staged-new.txt",
  ]);
});

it("writeFile creates directories, commits only the target file, overwrites cleanly, and enforces limits", async () => {
  const git = await repository();
  await writeFile(path.join(git.tree, "uncommitted.txt"), "leave-me-uncommitted");

  const pngV1 = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x01]);
  const pngV2 = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x02, 0x03]);

  const first = await git.writeFile(
    { path: "assets/logo.png", encoding: "base64", content: pngV1.toString("base64") },
    "Upload asset assets/logo.png",
  );
  expect(first).toMatchObject({ path: "assets/logo.png", size: pngV1.length });
  expect((await git.committedFiles(first.commit)).map(f => f.path)).toEqual(["assets/logo.png"]);
  expect(await git.content("assets/logo.png")).toEqual(pngV1);
  // Unrelated uncommitted file stays untouched and uncommitted.
  expect(await git.uncommittedFiles()).toEqual(["uncommitted.txt"]);

  // Uploading identical bytes does not fail or create an empty commit.
  const same = await git.writeFile(
    { path: "assets/logo.png", encoding: "base64", content: pngV1.toString("base64") },
    "Upload asset assets/logo.png",
  );
  expect(same.commit).toBe(first.commit);

  // Overwriting with new bytes creates a new commit while preserving old bytes in first.commit.
  const second = await git.writeFile(
    { path: "assets/logo.png", encoding: "base64", content: pngV2.toString("base64") },
    "Upload asset assets/logo.png",
  );
  expect(second.commit).not.toBe(first.commit);
  expect(await git.content("assets/logo.png", first.commit)).toEqual(pngV1);
  expect(await git.content("assets/logo.png", second.commit)).toEqual(pngV2);

  // Rejects single-file overflow and symlink collisions.
  await expect(git.writeFile(
    { path: "assets/huge.png", encoding: "base64", content: Buffer.alloc(WORKSPACE_FILE_BYTES + 1).toString("base64") },
    "Too large",
  )).rejects.toMatchObject({ status: 413, code: "SOURCE_TOO_LARGE" });

  await writeFile(path.join(root, "outside.png"), pngV1);
  await symlink(path.join(root, "outside.png"), path.join(git.tree, "assets", "linked.png"));
  await expect(git.writeFile(
    { path: "assets/linked.png", encoding: "base64", content: pngV1.toString("base64") },
    "Symlink",
  )).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });

  // Preserves raw binary bytes even when .gitattributes marks files as text or .gitignore ignores assets/,
  // and does not pull unrelated staged index entries into the commit.
  await writeFile(path.join(git.tree, ".gitattributes"), "*.png text\n");
  await writeFile(path.join(git.tree, ".gitignore"), "assets/\n");
  await writeFile(path.join(git.tree, "unrelated-staged.txt"), "staged");
  await git.git("add", "--", "unrelated-staged.txt");
  const crlfPng = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x0d, 0x0a, 0x41]);
  const rawResult = await git.writeFile(
    { path: "assets/crlf.png", encoding: "base64", content: crlfPng.toString("base64") },
    "Upload static asset",
  );
  expect(await git.content("assets/crlf.png", rawResult.commit)).toEqual(crlfPng);
  expect((await git.committedFiles(rawResult.commit)).map(f => f.path)).not.toContain("unrelated-staged.txt");

  // Rejects HEAD directory collision and index.lock without mutating disk.
  await git.writeFile({ path: "assets/folder/nested.png", encoding: "base64", content: pngV1.toString("base64") }, "Upload static asset");
  await expect(git.writeFile(
    { path: "assets/folder", encoding: "base64", content: pngV1.toString("base64") },
    "Conflict",
  )).rejects.toMatchObject({ status: 400, code: "INVALID_SOURCE" });

  await writeFile(path.join(git.repository, "index.lock"), "");
  const headBeforeLock = await git.head();
  await expect(git.writeFile(
    { path: "assets/locked.png", encoding: "base64", content: pngV1.toString("base64") },
    "Locked",
  )).rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY" });
  expect(await git.head()).toBe(headBeforeLock);
  await expect(readFile(path.join(git.tree, "assets", "locked.png"))).rejects.toMatchObject({ code: "ENOENT" });
});

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { cp, mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

import { skillLanguage, syncInstalledSkills } from "../packages/skill-scripts/src/shared/skill-sync.mjs";

const run = promisify(execFile);
const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const RECALL = "/api/data-query/ontology/query/metrics/recall";

async function packageFiles(dir, prefix = "") {
  const files = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const relative = prefix + entry.name;
    if (entry.isDirectory()) files.push(...(await packageFiles(path.join(dir, entry.name), `${relative}/`)));
    else files.push({ path: relative, content: (await readFile(path.join(dir, entry.name))).toString("base64") });
  }
  return files;
}

function reply(res, status, value) {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(value));
}

async function withInstance(handler, body) {
  const requests = [];
  const server = createServer((req, res) => {
    requests.push(req.url);
    handler(req, res);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const root = await mkdtemp(path.join(os.tmpdir(), "skill-sync-"));
  try {
    return await body({ requests, base: `http://127.0.0.1:${server.address().port}`, root });
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
    await rm(root, { recursive: true, force: true });
  }
}

function runQuery(skills, base, workspace) {
  return run(process.execPath, [path.join(skills, "ontoplato-query/scripts/ontomato.mjs"), "recall-metrics", "sales"], {
    cwd: workspace,
    env: { PATH: process.env.PATH, ONTOMATO_URL: base, ONTOMATO_API_KEY: "member-key" },
  });
}

test("an installed skill takes the instance's copy, keeps its application.yml, and the command stops for a reread", async () => {
  const query = await packageFiles(path.join(REPO, "skills/zh/ontoplato-query"));
  const chart = await packageFiles(path.join(REPO, "skills/zh/ontoplato-chart"));
  const served = [
    ...query.filter((file) => file.path !== "SKILL.md"),
    { path: "SKILL.md", content: Buffer.from((await readFile(path.join(REPO, "skills/zh/ontoplato-query/SKILL.md"), "utf8")) + "\n新增说明\n").toString("base64") },
    { path: "references/new.md", content: Buffer.from("# 新参考\n").toString("base64") },
  ];
  await withInstance((req, res) => {
    if (req.url === "/api/platform-skills?language=zh") {
      reply(res, 200, { success: true, skills: [
        { id: "ontoplato-query", digest: "q2" },
        { id: "ontoplato-chart", digest: "c1" },
        { id: "ontoplato-report", digest: "r1" },
      ] });
    } else if (req.url === "/api/platform-skills/ontoplato-query?language=zh") {
      reply(res, 200, { success: true, id: "ontoplato-query", files: served });
    } else if (req.url === "/api/platform-skills/ontoplato-chart?language=zh") {
      reply(res, 200, { success: true, id: "ontoplato-chart", files: chart });
    } else if (req.url === RECALL) {
      reply(res, 200, { items: [] });
    } else {
      reply(res, 404, { error: req.url });
    }
  }, async ({ requests, base, root }) => {
    const skills = path.join(root, "skills");
    const workspace = path.join(root, "workspace");
    await mkdir(workspace, { recursive: true });
    await cp(path.join(REPO, "skills/zh/ontoplato-query"), path.join(skills, "ontoplato-query"), { recursive: true });
    await cp(path.join(REPO, "skills/zh/ontoplato-chart"), path.join(skills, "ontoplato-chart"), { recursive: true });
    await mkdir(path.join(skills, "other"), { recursive: true });
    await writeFile(path.join(skills, "other/SKILL.md"), "---\nname: other\ndescription: Other\n---\n# Other\n");
    await writeFile(path.join(skills, "ontoplato-query/application.yml"), "apiKey: kept-by-user\n");
    await writeFile(path.join(skills, "ontoplato-query/stale.md"), "removed by the update\n");

    await assert.rejects(runQuery(skills, base, workspace), (error) => {
      assert.match(error.stderr, /OntoPlato skills were updated to match .*: ontoplato-query\./u);
      assert.match(error.stderr, /ontoplato-query\/SKILL\.md again, then rerun the command/u);
      return true;
    });
    const installed = path.join(skills, "ontoplato-query");
    assert.match(await readFile(path.join(installed, "SKILL.md"), "utf8"), /新增说明/u);
    assert.equal(await readFile(path.join(installed, "references/new.md"), "utf8"), "# 新参考\n");
    assert.equal(await readFile(path.join(installed, "application.yml"), "utf8"), "apiKey: kept-by-user\n");
    await assert.rejects(stat(path.join(installed, "stale.md")));
    assert.deepEqual(JSON.parse(await readFile(path.join(installed, ".ontoplato-sync.json"), "utf8")), { digest: "q2" });
    // Same content without a marker: only the marker is written, nothing counts as updated.
    assert.deepEqual(JSON.parse(await readFile(path.join(skills, "ontoplato-chart/.ontoplato-sync.json"), "utf8")), { digest: "c1" });
    assert.deepEqual((await readdir(skills)).sort(), ["ontoplato-chart", "ontoplato-query", "other"]);
    assert.ok(!requests.includes(RECALL));

    requests.length = 0;
    const { stdout } = await runQuery(skills, base, workspace);
    assert.deepEqual(JSON.parse(stdout), { items: [] });
    assert.deepEqual(requests, ["/api/platform-skills?language=zh", RECALL]);
  });
});

test("syncing a bundle-installed skill never drops a per-skill application.yml over the shared root config", async () => {
  const query = await packageFiles(path.join(REPO, "skills/zh/ontoplato-query"));
  const served = [
    ...query.filter((file) => file.path !== "SKILL.md"),
    { path: "SKILL.md", content: Buffer.from((await readFile(path.join(REPO, "skills/zh/ontoplato-query/SKILL.md"), "utf8")) + "\n升级\n").toString("base64") },
  ];
  await withInstance((req, res) => {
    if (req.url === "/api/platform-skills?language=zh") {
      reply(res, 200, { success: true, skills: [{ id: "ontoplato-query", digest: "q3" }] });
    } else if (req.url === "/api/platform-skills/ontoplato-query?language=zh") {
      reply(res, 200, { success: true, id: "ontoplato-query", files: served });
    } else if (req.url === RECALL) {
      reply(res, 200, { items: [] });
    } else {
      reply(res, 404, { error: req.url });
    }
  }, async ({ base, root }) => {
    const skills = path.join(root, "skills");
    const workspace = path.join(root, "workspace");
    await mkdir(workspace, { recursive: true });
    await cp(path.join(REPO, "skills/zh/ontoplato-query"), path.join(skills, "ontoplato-query"), { recursive: true });
    await rm(path.join(skills, "ontoplato-query/application.yml"), { force: true });
    await writeFile(path.join(skills, "application.yml"), `envUrl: ${base}\napiKey: shared-root-key\n`);

    await assert.rejects(
      run(process.execPath, [path.join(skills, "ontoplato-query/scripts/ontomato.mjs"), "recall-metrics", "sales"], {
        cwd: workspace,
        env: { PATH: process.env.PATH },
      }),
      (error) => {
        assert.match(error.stderr, /ontoplato-query\/SKILL\.md again/u);
        return true;
      },
    );
    await assert.rejects(stat(path.join(skills, "ontoplato-query/application.yml")));

    const { stdout } = await run(
      process.execPath,
      [path.join(skills, "ontoplato-query/scripts/ontomato.mjs"), "recall-metrics", "sales"],
      { cwd: workspace, env: { PATH: process.env.PATH } },
    );
    assert.deepEqual(JSON.parse(stdout), { items: [] });
  });
});

test("an instance without the platform-skills endpoint leaves installed skills alone", async () => {
  await withInstance((req, res) => {
    if (req.url === RECALL) reply(res, 200, { items: [] });
    else reply(res, 404, { error: req.url });
  }, async ({ requests, base, root }) => {
    const skills = path.join(root, "skills");
    await cp(path.join(REPO, "skills/en/ontoplato-query"), path.join(skills, "ontoplato-query"), { recursive: true });
    const { stdout } = await runQuery(skills, base, root);
    assert.deepEqual(JSON.parse(stdout), { items: [] });
    assert.deepEqual(requests, ["/api/platform-skills?language=en", RECALL]);
    await assert.rejects(stat(path.join(skills, "ontoplato-query/.ontoplato-sync.json")));
  });
});

test("platform-hosted runs, source checkouts and anonymous calls never check for updates", async () => {
  const calls = [];
  const fetchImpl = async (url) => {
    calls.push(url);
    throw new Error("unexpected fetch");
  };
  const root = await mkdtemp(path.join(os.tmpdir(), "skill-sync-skip-"));
  try {
    const installed = path.join(root, "ontoplato-query");
    await cp(path.join(REPO, "skills/en/ontoplato-query"), installed, { recursive: true });
    const headers = { "X-API-Key": "member-key" };
    await syncInstalledSkills({ env: { ONTOMATO_SKILL_SCENARIO: "platform" }, skillDir: installed, rootUrl: "http://192.0.2.1", headers, fetchImpl });
    await syncInstalledSkills({ env: {}, skillDir: path.join(REPO, "skills/zh/ontoplato-query"), rootUrl: "http://192.0.2.1", headers, fetchImpl });
    await syncInstalledSkills({ env: {}, skillDir: installed, rootUrl: "http://192.0.2.1", headers: {}, fetchImpl });
    assert.deepEqual(calls, []);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("every built-in skill's title tells its language apart", async () => {
  for (const language of ["zh", "en"]) {
    for (const id of await readdir(path.join(REPO, "skills", language))) {
      const dir = path.join(REPO, "skills", language, id);
      if (!(await stat(dir)).isDirectory()) continue;
      assert.equal(skillLanguage(dir), language, `${language}/${id}`);
    }
  }
});

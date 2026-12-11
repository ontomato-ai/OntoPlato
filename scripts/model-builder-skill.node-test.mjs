import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const exec = promisify(execFile);
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const ENTRY_SCRIPTS = [
  path.join(REPO_ROOT, "packages/skill-scripts/src/entries/model-builder.mjs"),
  path.join(REPO_ROOT, "skills/zh/ontoplato-model-builder/scripts/ontomato.mjs"),
  path.join(REPO_ROOT, "skills/en/ontoplato-model-builder/scripts/ontomato.mjs"),
];

async function withDbFixture(fn) {
  const dir = await mkdtemp(path.join(os.tmpdir(), "model-builder-skill-"));
  const logFile = path.join(dir, "db-invocations.log");
  const fakeDb = path.join(dir, "fake-db.mjs");
  const csvFile = path.join(dir, "items.csv");

  // Fake stdin-reading database client that records every invocation and SQL payload.
  await writeFile(
    fakeDb,
    [
      'import fs from "node:fs";',
      "let sql = '';",
      'process.stdin.setEncoding("utf8");',
      'for await (const chunk of process.stdin) sql += chunk;',
      `fs.appendFileSync(${JSON.stringify(logFile)}, sql + "\\n---END---\\n");`,
    ].join("\n"),
    "utf8",
  );
  await writeFile(
    path.join(dir, "application.yml"),
    [
      "databaseType: postgresql",
      `databaseCommand: ${JSON.stringify([process.execPath, fakeDb])}`,
    ].join("\n") + "\n",
    "utf8",
  );
  await writeFile(csvFile, "id,name\n1,Alpha\n2,Beta\n", "utf8");

  try {
    return await fn({ dir, logFile, csvFile });
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

test("db-import and db-sql are rejected up front in platform-hosted sessions without invoking databaseCommand", async () => {
  await withDbFixture(async ({ dir, logFile, csvFile }) => {
    const hostedEnvs = [
      { PATH: process.env.PATH, ONTOMATO_SKILL_SCENARIO: "platform" },
      { PATH: process.env.PATH, ONTOMATO_EXECUTION_CALLBACK: "cb-token" },
      {
        PATH: process.env.PATH,
        ONTOMATO_SKILL_SCENARIO: "platform",
        ONTOMATO_EXECUTION_CALLBACK: "cb-token",
        ONTOMATO_ONTOLOGY_URL: "http://127.0.0.1:1/business/ontology",
      },
    ];

    for (const script of ENTRY_SCRIPTS) {
      for (const env of hostedEnvs) {
        for (const args of [
          ["db-import", "public.items", csvFile],
          ["db-import"],
          ["db-sql", "UPDATE items SET name = 'Gamma' WHERE id = '1';"],
          ["db-sql", "CREATE TABLE blocked (id varchar);"],
          ["db-sql"],
        ]) {
          await assert.rejects(
            exec(process.execPath, [script, ...args], { cwd: dir, env }),
            (error) => {
              assert.equal(error.code, 1);
              assert.match(error.stderr, /platform-hosted session/i);
              assert.match(error.stderr, /cannot connect directly to the business database/i);
              assert.match(error.stderr, /propose-schema/i);
              assert.match(error.stderr, /database side/i);
              return true;
            },
          );
        }
      }
    }

    // Direct DB client must never be spawned in hosted sessions.
    assert.equal(existsSync(logFile), false);
  });
});

test("propose-schema remains available in platform-hosted sessions", async () => {
  await withDbFixture(async ({ dir, logFile }) => {
    const proposalFile = path.join(dir, "proposal.json");
    await writeFile(
      proposalFile,
      JSON.stringify({
        title: "Create demo items table",
        rationale: "Need physical table for e2e demo modeling",
        statements: ["CREATE TABLE demo_items (id varchar PRIMARY KEY, name varchar)"],
      }),
      "utf8",
    );

    const hostedEnv = {
      PATH: process.env.PATH,
      ONTOMATO_SKILL_SCENARIO: "platform",
      ONTOMATO_EXECUTION_CALLBACK: "cb-token",
    };

    const result = await exec(
      process.execPath,
      [ENTRY_SCRIPTS[1], "propose-schema", `@${proposalFile}`],
      { cwd: dir, env: hostedEnv },
    );
    const out = JSON.parse(result.stdout);
    assert.equal(existsSync(out.proposal), true);
    assert.equal(existsSync(out.sql), true);
    assert.match(await readFile(out.sql, "utf8"), /CREATE TABLE demo_items/);
    assert.equal(existsSync(logFile), false);
  });
});

test("standalone CLI keeps db-import and db-sql working and still refuses DDL", async () => {
  await withDbFixture(async ({ dir, logFile, csvFile }) => {
    const standaloneEnv = {
      PATH: process.env.PATH,
      ONTOMATO_SKILL_SCENARIO: "external",
    };

    const imported = await exec(
      process.execPath,
      [ENTRY_SCRIPTS[0], "db-import", "public.items", csvFile],
      { cwd: dir, env: standaloneEnv },
    );
    assert.match(imported.stdout, /2\/2 rows imported into public\.items/);

    const updated = await exec(
      process.execPath,
      [ENTRY_SCRIPTS[2], "db-sql", "UPDATE public.items SET name = 'Gamma' WHERE id = '1';"],
      { cwd: dir, env: { PATH: process.env.PATH } },
    );
    assert.match(updated.stdout, /sql executed/);

    const recorded = await readFile(logFile, "utf8");
    assert.match(recorded, /BEGIN;\nINSERT INTO "public"\."items" \("id", "name"\) VALUES\n\('1', 'Alpha'\),\n\('2', 'Beta'\);\nCOMMIT;/);
    assert.match(recorded, /BEGIN;\nUPDATE public\.items SET name = 'Gamma' WHERE id = '1';\nCOMMIT;/);

    const beforeDdl = recorded;
    await assert.rejects(
      exec(
        process.execPath,
        [ENTRY_SCRIPTS[0], "db-sql", "CREATE TABLE forbidden (id varchar);"],
        { cwd: dir, env: { PATH: process.env.PATH } },
      ),
      (error) => {
        assert.equal(error.code, 1);
        assert.match(error.stderr, /DDL is not executed by this skill/i);
        return true;
      },
    );
    assert.equal(await readFile(logFile, "utf8"), beforeDdl);
  });
});

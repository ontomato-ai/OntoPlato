import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";

describe("offline-upgrade CLI", () => {
  const tempDirs: string[] = [];

  afterEach(() => {
    for (const dir of tempDirs.splice(0)) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("installs runtime defaults before resolving Postgres connection", () => {
    const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "offline-upgrade-cli-"));
    tempDirs.push(tempRoot);
    const domainSkillsRoot = path.join(tempRoot, "domain-skills");
    fs.mkdirSync(domainSkillsRoot, { recursive: true });
    const appDir = path.resolve(import.meta.dirname, "../..");
    const tsxCli = path.join(appDir, "node_modules/tsx/dist/cli.mjs");
    const entry = path.join(appDir, "src/offline-upgrade.ts");
    const inputPath = path.join(tempRoot, "cli-input.json");
    const outputPath = path.join(tempRoot, "cli-output.json");
    fs.writeFileSync(inputPath, JSON.stringify({ domains: [], domainSkillsRoot, legacyAgents: [] }));

    const env = { ...process.env };
    env.DATABASE_URL = "postgresql://test:test@127.0.0.1:1/ontoplato";
    delete env.PG_CONNECTION_STRING;
    env.POSTGRES_HOST = "127.0.0.1";
    env.POSTGRES_PORT = "1";
    env.POSTGRES_USER = "test";
    env.POSTGRES_PASSWORD = "test";

    const run = spawnSync(process.execPath, [tsxCli, entry, "--input", inputPath, "--output", outputPath], {
      cwd: appDir,
      env,
      encoding: "utf8",
      timeout: 15000,
    });
    expect(run.status).not.toBe(0);
    expect(run.stderr).not.toContain("not installed");
    expect(run.stderr).toMatch(/ECONNREFUSED|connect|socket|AggregateError/i);
  });
});

import { execFileSync } from "node:child_process";
import {
  appendFileSync,
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const ADAPTERS_RELATIVE_DIR = "packages/agent-runtime/src/adapters";

export function discoverEngineAssemblies(repoRoot) {
  const adaptersRoot = join(repoRoot, ADAPTERS_RELATIVE_DIR);
  const assemblies = [];
  for (const entry of readdirSync(adaptersRoot, { withFileTypes: true }).sort((a, b) =>
    a.name.localeCompare(b.name),
  )) {
    if (!entry.isDirectory()) continue;
    const dir = join(adaptersRoot, entry.name);
    const manifestPath = join(dir, "assembly.json");
    if (!existsSync(manifestPath)) continue;
    const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
    if (manifest.id !== entry.name) {
      throw new Error(
        `Engine assembly manifest id "${manifest.id}" does not match adapter directory "${entry.name}"`,
      );
    }
    assemblies.push({
      id: manifest.id,
      dir,
      relativeDir: `${ADAPTERS_RELATIVE_DIR}/${entry.name}`,
      manifest,
    });
  }
  return assemblies;
}

export function stageEngineInstallers(repoRoot, destination) {
  const assemblies = discoverEngineAssemblies(repoRoot);
  mkdirSync(destination, { recursive: true });
  const entries = [];
  const pinnedLocks = [];
  for (const { dir, relativeDir, manifest } of assemblies) {
    if (manifest.pinnedLock) {
      pinnedLocks.push(`${relativeDir}/${manifest.pinnedLock}`);
    }
    if (!manifest.downloadInstall) continue;
    const installerDir = join(destination, manifest.id);
    for (const file of manifest.downloadInstall.files) {
      const target = join(installerDir, file);
      mkdirSync(dirname(target), { recursive: true });
      cpSync(join(dir, file), target, { recursive: true });
    }
    entries.push({
      id: manifest.id,
      targetDir: manifest.targetDir,
      script: manifest.downloadInstall.script,
    });
  }
  writeFileSync(join(destination, "manifest.json"), `${JSON.stringify(entries, null, 2)}\n`);
  return { assemblies, pinnedLocks };
}

export function installEngineBinaries(installersDir, outputLibDir, arch) {
  mkdirSync(outputLibDir, { recursive: true });
  const entries = JSON.parse(readFileSync(join(installersDir, "manifest.json"), "utf8"));
  for (const entry of entries) {
    const target = join(outputLibDir, entry.targetDir);
    mkdirSync(target, { recursive: true });
    execFileSync("sh", [join(installersDir, entry.id, entry.script), arch, target], {
      stdio: "inherit",
    });
  }
}

export function stageEnginePayloads(workspaceRoot, outputDir) {
  const libRoot = join(outputDir, "lib");
  const licensesRoot = join(outputDir, "licenses");
  const noticesFile = join(outputDir, "system-notices.txt");
  mkdirSync(libRoot, { recursive: true });
  mkdirSync(licensesRoot, { recursive: true });
  writeFileSync(noticesFile, "");
  for (const { dir, manifest } of discoverEngineAssemblies(workspaceRoot)) {
    const targetDir = join(libRoot, manifest.targetDir);
    if (manifest.payloadFiles?.length) {
      mkdirSync(targetDir, { recursive: true });
      for (const file of manifest.payloadFiles) {
        const dest = join(targetDir, file);
        mkdirSync(dirname(dest), { recursive: true });
        cpSync(join(dir, file), dest, { recursive: true });
      }
    }
    if (manifest.licenses) {
      for (const [destName, srcName] of Object.entries(manifest.licenses)) {
        cpSync(join(dir, srcName), join(licensesRoot, destName));
      }
    }
    if (manifest.notices?.length) {
      appendFileSync(noticesFile, manifest.notices.map((line) => `${line}\n`).join(""));
    }
    if (manifest.stageScript) {
      mkdirSync(targetDir, { recursive: true });
      const scriptPath = join(dir, manifest.stageScript);
      const runner = scriptPath.endsWith(".sh") ? "sh" : process.execPath;
      execFileSync(runner, [scriptPath, targetDir, licensesRoot, noticesFile], {
        stdio: "inherit",
      });
    }
  }
}

export function runEngineIntegrationTests(repoRoot) {
  const arch = process.arch === "arm64" ? "arm64" : "amd64";
  const tempBase = process.env.RUNNER_TEMP || tmpdir();
  const downloadScript = join(repoRoot, "scripts/github-download.sh");
  for (const { dir, manifest } of discoverEngineAssemblies(repoRoot)) {
    if (!manifest.integrationTest) continue;
    const env = { ...process.env, LITELLM_LOCAL_MODEL_COST_MAP: "true" };
    if (manifest.downloadInstall) {
      const target = join(tempBase, manifest.targetDir);
      rmSync(target, { recursive: true, force: true });
      mkdirSync(target, { recursive: true });
      execFileSync("sh", [join(dir, manifest.downloadInstall.script), arch, target], {
        stdio: "inherit",
        env: { ...env, GITHUB_DOWNLOAD_SCRIPT: downloadScript },
      });
      if (manifest.integrationTest.binaryEnv && manifest.integrationTest.binaryPath) {
        env[manifest.integrationTest.binaryEnv] = join(target, manifest.integrationTest.binaryPath);
      }
    }
    execFileSync(
      "pnpm",
      [
        "--filter",
        "@ontomato/agent-runtime",
        "exec",
        "vitest",
        "run",
        "--maxWorkers=2",
        "--minWorkers=1",
        manifest.integrationTest.testFile,
      ],
      { cwd: repoRoot, stdio: "inherit", env },
    );
  }
}

function main(args) {
  const [command, ...rest] = args;
  if (command === "install-binaries") {
    const [installersDir, outputLibDir, arch] = rest;
    if (!installersDir || !outputLibDir || !arch) {
      throw new Error("Usage: engines.mjs install-binaries <installersDir> <outputLibDir> <arch>");
    }
    installEngineBinaries(installersDir, outputLibDir, arch);
    return;
  }
  if (command === "stage-payload") {
    const [workspaceRoot, outputDir] = rest;
    if (!workspaceRoot || !outputDir) {
      throw new Error("Usage: engines.mjs stage-payload <workspaceRoot> <outputDir>");
    }
    stageEnginePayloads(workspaceRoot, outputDir);
    return;
  }
  if (command === "run-integration-tests") {
    const repoRoot = rest[0] ? resolve(rest[0]) : resolve(dirname(fileURLToPath(import.meta.url)), "../..");
    runEngineIntegrationTests(repoRoot);
    return;
  }
  throw new Error(`Unknown command: ${command ?? "(none)"}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2));
}

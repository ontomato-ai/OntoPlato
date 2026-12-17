import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { javaBuiltinApplications } from "./builtin-panels.mjs";

const SLUG = "[a-z0-9]+(?:[-_.][a-z0-9]+)*";
const APPLICATION_MARKET_ID = new RegExp(`^${SLUG}:application:${SLUG}$`, "u");

const IDENTITY_API_SOURCE =
  "packages/data-engine-core/src/main/java/io/ontomato/dataengine/identity/spi/IdentityPluginApi.java";
const ADAPTER_API_SOURCE =
  "packages/data-engine-core/src/main/java/io/ontomato/dataengine/dataAdapter/DataAdapterPluginApi.java";
const EXECUTION_ENGINE_API_SOURCE = "packages/contracts/src/execution-engine-plugins.ts";
const EXECUTION_ENGINE_ADAPTERS_DIR = "packages/agent-runtime/src/adapters";

function extractPositiveInteger(repoRoot, relativePath, pattern, label) {
  const fullPath = join(repoRoot, relativePath);
  const source = readFileSync(fullPath, "utf8");
  const match = pattern.exec(source);
  if (!match) {
    throw new Error(`Unable to extract ${label} from ${relativePath}`);
  }
  const value = Number(match[1]);
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new Error(`Invalid ${label} in ${relativePath}: ${match[1]}`);
  }
  return value;
}

/** Extract target plugin SPI API versions directly from each owner's single source of truth. */
export function collectTargetPluginSpi(repoRoot) {
  return {
    identityApiVersion: extractPositiveInteger(
      repoRoot,
      IDENTITY_API_SOURCE,
      /^\s*public\s+static\s+final\s+int\s+VERSION\s*=\s*([1-9]\d*)\s*;/mu,
      "IdentityPluginApi.VERSION",
    ),
    adapterApiVersion: extractPositiveInteger(
      repoRoot,
      ADAPTER_API_SOURCE,
      /^\s*public\s+static\s+final\s+int\s+VERSION\s*=\s*([1-9]\d*)\s*;/mu,
      "DataAdapterPluginApi.VERSION",
    ),
    executionEngineApiVersion: extractPositiveInteger(
      repoRoot,
      EXECUTION_ENGINE_API_SOURCE,
      /^\s*export\s+const\s+EXECUTION_ENGINE_ADAPTER_API_VERSION\s*=\s*([1-9]\d*)(?:\s+as\s+const)?\s*;/mu,
      "EXECUTION_ENGINE_ADAPTER_API_VERSION",
    ),
  };
}

/** Discover compiled built-in execution engines from `packages/agent-runtime/src/adapters/<engine>/index.ts`. */
export function collectBuiltinExecutionEngines(repoRoot) {
  const adaptersDir = join(repoRoot, EXECUTION_ENGINE_ADAPTERS_DIR);
  return readdirSync(adaptersDir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && existsSync(join(adaptersDir, entry.name, "index.ts")))
    .map((entry) => entry.name)
    .sort((left, right) => left.localeCompare(right));
}

/** Collect market builtin identities, handoff notes, target plugin SPI versions, and built-in execution engines. */
export function collectMarketBuiltins(repoRoot) {
  const builtins = [];
  const seen = new Set();
  for (const application of javaBuiltinApplications(repoRoot)) {
    if (application.market === undefined) continue;
    const { market } = application;
    if (!market || typeof market !== "object" || Array.isArray(market)) {
      throw new Error(`Built-in application ${application.id}: market declaration must be an object`);
    }
    const { id, handoff } = market;
    if (typeof id !== "string" || !APPLICATION_MARKET_ID.test(id)) {
      throw new Error(`Built-in application ${application.id}: invalid market identifier '${id}'`);
    }
    if (typeof handoff !== "string" || handoff.trim() !== handoff || handoff.length === 0) {
      throw new Error(`Built-in application ${application.id}: market handoff must be a non-empty trimmed string`);
    }
    if (seen.has(id)) {
      throw new Error(`Duplicate built-in market identifier: ${id}`);
    }
    seen.add(id);
    builtins.push({ id, kind: "application", builtinId: application.id, handoff });
  }
  builtins.sort((left, right) => left.id.localeCompare(right.id));
  return {
    builtins,
    targetPluginSpi: collectTargetPluginSpi(repoRoot),
    builtinExecutionEngines: collectBuiltinExecutionEngines(repoRoot),
  };
}

export function writeMarketBuiltins(repoRoot, destination) {
  const data = collectMarketBuiltins(repoRoot);
  writeFileSync(destination, `${JSON.stringify(data, null, 2)}\n`);
  return data;
}

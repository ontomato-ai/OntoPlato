import { writeFileSync } from "node:fs";
import { javaBuiltinApplications } from "./builtin-panels.mjs";

const SLUG = "[a-z0-9]+(?:[-_.][a-z0-9]+)*";
const APPLICATION_MARKET_ID = new RegExp(`^${SLUG}:application:${SLUG}$`, "u");

/** Collect market builtin identities and handoff notes declared by built-in registrations. */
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
  return { builtins };
}

export function writeMarketBuiltins(repoRoot, destination) {
  const data = collectMarketBuiltins(repoRoot);
  writeFileSync(destination, `${JSON.stringify(data, null, 2)}\n`);
  return data;
}

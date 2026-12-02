#!/usr/bin/env node
import path from "node:path";
import { fileURLToPath } from "node:url";
import { analystCommand } from "../shared/client.mjs";
import { isPlatformCallbackMode, resolveConnection } from "../shared/connection.mjs";

const argv = process.argv.slice(2);
const platformAgent =
  argv[0] === "agent" &&
  (isPlatformCallbackMode("agent") || process.env.ONTOMATO_SKILL_SCENARIO === "platform");
const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

async function main() {
  if (platformAgent) {
    await analystCommand({}, argv, {});
    return;
  }

  const conn = await resolveConnection("ontology", {
    cwd: process.cwd(),
    skillDir,
    defaultLanguage: "en",
    requireAuth: false,
  });

  await analystCommand({ ontologyUrl: conn.baseUrl }, argv, conn.headers);
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});

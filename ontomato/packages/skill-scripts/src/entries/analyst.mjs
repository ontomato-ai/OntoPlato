#!/usr/bin/env node
import path from "node:path";
import { fileURLToPath } from "node:url";
import { analystCommand } from "../shared/client.mjs";
import { authenticateWithSso, loadApplicationYml } from "../shared/connection.mjs";

const argv = process.argv.slice(2);
const platformAgent = argv[0] === "agent" && process.env.ONTOMATO_SKILL_SCENARIO === "platform";
const dir = path.dirname(fileURLToPath(import.meta.url));
const skillDir = path.resolve(dir, "..");

async function main() {
  if (platformAgent) {
    await analystCommand({}, argv, {});
    return;
  }

  const cfg = loadApplicationYml({ cwd: process.cwd(), skillDir });
  for (const [env, key] of Object.entries({
    ONTOMATO_URL: "envUrl",
    ONTOMATO_ONTOLOGY_URL: "ontologyUrl",
    ONTOMATO_TK: "tk",
    ONTOMATO_API_KEY: "apiKey",
  })) {
    if (process.env[env] !== undefined) cfg[key] = process.env[env];
  }

  const language = process.env.ONTOMATO_LANGUAGE ?? "en";
  let token = cfg.tk;
  const apiKey = cfg.apiKey;
  if (!process.env.ONTOMATO_EXECUTION_CALLBACK && !apiKey && !token && cfg.user) {
    const auth = await authenticateWithSso(cfg, { language });
    token = auth.tk;
  }

  const headers = {
    "Accept-Language": language,
    ...(process.env.ONTOMATO_EXECUTION_CALLBACK
      ? { "X-Ontomato-Callback-Credential": process.env.ONTOMATO_EXECUTION_CALLBACK }
      : {
          ...(process.env.ONTOMATO_SESSION_ID ? { "X-Ontomato-Session-Id": process.env.ONTOMATO_SESSION_ID } : {}),
          ...(process.env.ONTOMATO_RETRIEVAL_CALLER_ID ? { "X-Ontomato-Retrieval-Caller-Id": process.env.ONTOMATO_RETRIEVAL_CALLER_ID } : {}),
          ...(token ? { tk: token } : {}),
          ...(apiKey ? { "X-API-Key": apiKey } : {}),
          ...(process.env.ONTOMATO_RUN_ID ? { "X-Ontomato-Run-Id": process.env.ONTOMATO_RUN_ID } : {}),
        }),
    ...(process.env.ONTOMATO_CORRELATION_ID
      ? { "X-Correlation-Id": process.env.ONTOMATO_CORRELATION_ID }
      : {}),
  };

  await analystCommand(cfg, argv, headers);
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});

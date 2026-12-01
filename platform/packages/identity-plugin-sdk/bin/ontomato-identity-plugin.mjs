#!/usr/bin/env node
import { runPluginContractCheck } from "../src/check.mjs";

function parseArgs(argv) {
  const opts = {};
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg.startsWith("--")) {
      const key = arg.slice(2);
      const next = argv[i + 1];
      if (!next || next.startsWith("--")) {
        opts[key] = true;
      } else {
        opts[key] = next;
        i += 1;
      }
    }
  }
  return opts;
}

async function main() {
  const [command, ...rest] = process.argv.slice(2);
  if (command !== "check") {
    console.error(
      "Usage: ontomato-identity-plugin check --url <http://127.0.0.1:8090> --plugin-id <id> --secret <sharedSecret> [--username <u> --password <p>] [--bad-password <wrong>] [--domain-ids <d1,d2>]"
    );
    process.exit(2);
  }
  const args = parseArgs(rest);
  const domainIds = typeof args["domain-ids"] === "string"
    ? args["domain-ids"].split(",").map((s) => s.trim()).filter(Boolean)
    : [];

  const result = await runPluginContractCheck({
    url: args.url || process.env.PLUGIN_URL,
    pluginId: args["plugin-id"] || process.env.PLUGIN_ID,
    sharedSecret: args.secret || process.env.PLUGIN_SHARED_SECRET,
    username: args.username,
    password: args.password,
    badPassword: args["bad-password"],
    domainIds,
  });

  for (const check of result.checks) {
    const icon = check.ok ? "PASS" : "FAIL";
    console.log(`[${icon}] ${check.name}${check.detail ? ` — ${check.detail}` : ""}`);
  }
  process.exit(result.ok ? 0 : 1);
}

main().catch((err) => {
  console.error(`[FAIL] ${err.message}`);
  process.exit(1);
});

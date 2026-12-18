#!/usr/bin/env node
import { readJsonResponse, reportError, responseError } from "../shared/http-error.mjs";
import { readJson } from "../shared/client.mjs";
import { resolveConnection } from "../shared/connection.mjs";

async function main() {
  const [command, input] = process.argv.slice(2);
  if (command !== "submit" || input === undefined || process.argv.length !== 4)
    throw new Error("Usage: submit <json|@file>");
  const value = readJson(input);
  const conn = await resolveConnection("knowledge-submit", { defaultLanguage: "en" });
  const response = await fetch(conn.baseUrl, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      ...conn.headers,
    },
    body: JSON.stringify(value),
    redirect: "error",
  });
  const result = await readJsonResponse(response);
  if (result?.error) throw responseError(response, result);
  console.log(JSON.stringify(result, null, 2));
}

main().catch(reportError);

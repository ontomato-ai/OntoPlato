#!/usr/bin/env node
/**
 * Page discovery client for an OntoPlato agent run.
 *
 * Uses the per-run callback boundary injected by the platform:
 *   ONTOMATO_PANEL_OPERATIONS_URL
 *   ONTOMATO_EXECUTION_CALLBACK
 *   ONTOMATO_RUN_ID
 * No platform token, curl command, host, or credential has to be assembled by the agent.
 */
import fs from 'node:fs';
import { resolveConnection } from '../shared/connection.mjs';

function die(message, extra) {
  console.error(`✗ ${message}`);
  if (extra !== undefined) console.error(typeof extra === 'string' ? extra : JSON.stringify(extra, null, 2));
  process.exit(1);
}

function readJsonArg(arg, usage) {
  if (!arg) die(usage);
  const text = arg.trim().startsWith('{') ? arg : fs.existsSync(arg) ? fs.readFileSync(arg, 'utf8') : arg.startsWith('@') ? arg.slice(1) : null;
  if (text === null) die(`Not a JSON object, JSON file path, or @inline JSON: ${arg}`);
  try {
    const value = JSON.parse(text);
    if (!value || typeof value !== 'object' || Array.isArray(value)) die('Argument must be a JSON object');
    return value;
  } catch (error) {
    die(`Invalid JSON: ${error.message}`);
  }
}

async function post(endpoint, body) {
  let conn;
  try {
    conn = await resolveConnection('page-control', { defaultLanguage: null });
  } catch (error) {
    die(error instanceof Error ? error.message : String(error));
  }
  const response = await fetch(`${conn.baseUrl}${endpoint}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...conn.headers,
    },
    body: JSON.stringify(body ?? {}),
  }).catch(error => die(`Unable to reach page boundary (${error.cause?.code || error.message})`));
  const text = await response.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(`${endpoint} returned non-JSON (HTTP ${response.status})`, text.slice(0, 500));
  }
  if (!response.ok) die(`${endpoint} failed (HTTP ${response.status})`, json);
  return json;
}

const [command, ...args] = process.argv.slice(2);
let result;
if (command === 'catalog') {
  result = await post('/catalog', args[0] ? { applicationId: args[0] } : {});
} else if (command === 'search') {
  if (!args[0]) die('用法：node client.mjs search <检索词>');
  result = await post('/search', { query: args.join(' ') });
} else if (command === 'description') {
  const [applicationId, entryKey, pageKey] = args;
  if (!applicationId || !entryKey || !pageKey) die('用法：node client.mjs description <applicationId> <entryKey> <pageKey>');
  result = await post('/description', { applicationId, entryKey, pageKey });
} else if (command === 'read') {
  const request = readJsonArg(args[0], '用法：node client.mjs read <read请求JSON文件|@内联JSON|{...}>');
  if (request.inputs === undefined) request.inputs = {};
  result = await post('/read', request);
} else {
  die('用法：node client.mjs catalog [applicationId] | search <检索词> | description <applicationId> <entryKey> <pageKey> | read <read请求JSON>');
}
console.log(JSON.stringify(result, null, 2));

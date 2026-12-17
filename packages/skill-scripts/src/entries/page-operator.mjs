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
import { inferDefaultLanguage, resolveConnection } from '../shared/connection.mjs';

const zh = inferDefaultLanguage({ skillDir: new URL('../', import.meta.url).pathname }) === 'zh-CN';
const usage = (args) => `${zh ? '用法' : 'Usage'}: node client.mjs ${args}`;

function die(message, extra) {
  console.error(`✗ ${message}`);
  if (extra !== undefined) console.error(typeof extra === 'string' ? extra : JSON.stringify(extra, null, 2));
  process.exit(1);
}

function readJsonArg(arg) {
  if (!arg) die(usage('read <json|@file>'));
  const input = arg.trim().replace(/^@/, '').trim();
  try {
    const text = input.startsWith('{') ? input : fs.readFileSync(input, 'utf8');
    const value = JSON.parse(text);
    if (!value || typeof value !== 'object' || Array.isArray(value)) die('Argument must be a JSON object');
    return value;
  } catch (error) {
    die(error.message);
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
  if (!args[0]) die(usage('search <query>'));
  result = await post('/search', { query: args.join(' ') });
} else if (command === 'description') {
  const [applicationId, entryKey, pageKey] = args;
  if (!applicationId || !entryKey || !pageKey) die(usage('description <applicationId> <entryKey> <pageKey>'));
  result = await post('/description', { applicationId, entryKey, pageKey });
} else if (command === 'read') {
  const request = readJsonArg(args[0]);
  if (request.inputs === undefined) request.inputs = {};
  result = await post('/read', request);
} else {
  die(usage('catalog [applicationId] | search <query> | description <applicationId> <entryKey> <pageKey> | read <json|@file>'));
}
console.log(JSON.stringify(result, null, 2));

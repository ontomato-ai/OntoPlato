#!/usr/bin/env node
/**
 * OntoPlato workflow operator client.
 *
 * Acts as the authenticated user to discover permitted Actions/workflow steps,
 * execute pull-based Actions, handle Praxis inbox/approvals/assignments/runs,
 * and manage temporary workflows (DRAFT -> ACTIVE -> run -> deactivate/delete).
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  authenticateWithSso,
  inferDefaultLanguage,
  isPlatformCallbackMode,
  resolveConnection,
  resolveExternalUrls,
} from '../shared/connection.mjs';

const SKILL_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DEFAULT_LANGUAGE = inferDefaultLanguage({ skillDir: SKILL_DIR });
const IS_ZH = DEFAULT_LANGUAGE.toLowerCase().startsWith('zh');
const msg = (zh, en) => (IS_ZH ? zh : en);
const RAW_ARGV = process.argv.slice(2);
const VALUE_FLAGS = new Set(['--token', '--api-key', '--user', '--password', '--domain']);
function flagValue(name) {
  const index = RAW_ARGV.indexOf(name);
  return index >= 0 ? RAW_ARGV[index + 1] : undefined;
}
const CLI_TOKEN = flagValue('--token') || '';
const CLI_API_KEY = flagValue('--api-key') || '';
const CLI_USER = flagValue('--user') || '';
const CLI_PASS = flagValue('--password') || '';
let DOMAIN = flagValue('--domain') || process.env.OA_DOMAIN || '';
let CODE = CLI_USER || process.env.OA_CODE || '';
let PASS = CLI_PASS || process.env.OA_PASS || '';
let EXPLICIT_USER_LOGIN = Boolean(CLI_USER || CLI_PASS);
const DRY = RAW_ARGV.includes('--dry-run');
const ARGV = [];
for (let index = 0; index < RAW_ARGV.length; index += 1) {
  if (VALUE_FLAGS.has(RAW_ARGV[index])) {
    index += 1;
    continue;
  }
  if (RAW_ARGV[index] === '--dry-run') continue;
  ARGV.push(RAW_ARGV[index]);
}

function buildEffectiveEnv() {
  const env = { ...process.env };
  if (!isPlatformCallbackMode('ontology', env) && env.OA_BASE) {
    env.ONTOMATO_ONTOLOGY_URL = env.OA_BASE;
  }
  if (!isPlatformCallbackMode('praxis', env) && env.PRAXIS_BASE) {
    env.ONTOMATO_PRAXIS_URL = env.PRAXIS_BASE;
  }
  if (CLI_TOKEN) {
    env.ONTOMATO_TK = CLI_TOKEN;
    delete env.ONTOMATO_API_KEY;
  } else if (CLI_API_KEY) {
    env.ONTOMATO_API_KEY = CLI_API_KEY;
  } else {
    if (!env.ONTOMATO_API_KEY && env.OA_API_KEY) env.ONTOMATO_API_KEY = env.OA_API_KEY;
    if (!env.ONTOMATO_TK && env.OA_TOKEN) env.ONTOMATO_TK = env.OA_TOKEN;
  }
  return env;
}

const EXTERNAL_URLS = resolveExternalUrls({
  env: buildEffectiveEnv(),
  cwd: process.cwd(),
  skillDir: SKILL_DIR,
});
const BASE = (
  isPlatformCallbackMode('ontology')
    ? process.env.ONTOMATO_ONTOLOGY_URL
    : EXTERNAL_URLS.ontologyUrl || 'http://localhost:8080/api/data-query'
).replace(/\/+$/, '');
const AUTH = process.env.OA_AUTH || '';
const PRAXIS = (
  isPlatformCallbackMode('praxis')
    ? process.env.ONTOMATO_PRAXIS_URL
    : EXTERNAL_URLS.praxisUrl || `${BASE.replace(/\/api\/data-query$/, '')}/api/praxis`
).replace(/\/+$/, '');

function die(message, extra) {
  console.error(`✗ ${message}`);
  if (extra !== undefined) console.error(typeof extra === 'string' ? extra : JSON.stringify(extra, null, 2));
  process.exit(1);
}

function readJsonArg(arg) {
  if (!arg) die(msg('需要一个 JSON（文件路径、@文件路径，或直接给 {…}）', 'JSON argument required (file path, @file path, or inline {...})'));
  const trimmed = arg.trim();
  let text;
  if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
    text = trimmed;
  } else if (trimmed.startsWith('@')) {
    const rest = trimmed.slice(1).trim();
    if (rest.startsWith('{') || rest.startsWith('[')) {
      text = rest;
    } else {
      if (!rest || !fs.existsSync(rest)) die(msg(`既不是 JSON 也不是存在的文件: ${arg}`, `Not valid JSON or an existing file: ${arg}`));
      text = fs.readFileSync(rest, 'utf8');
    }
  } else {
    if (!fs.existsSync(trimmed)) die(msg(`既不是 JSON 也不是存在的文件: ${trimmed}`, `Not valid JSON or an existing file: ${trimmed}`));
    text = fs.readFileSync(trimmed, 'utf8');
  }
  try {
    return JSON.parse(text);
  } catch (e) {
    die(msg(`不是合法 JSON: ${arg}`, `Invalid JSON: ${arg}`), e.message);
  }
}

let cachedHeaders = null;
let cachedMe = null;
let authMode = null;

function authHeaders() {
  return { ...(cachedHeaders || { 'Accept-Language': process.env.ONTOMATO_LANGUAGE || DEFAULT_LANGUAGE }) };
}

async function currentUser(headers) {
  const response = await fetch(`${BASE}/user/getCur`, { headers }).catch((e) =>
    die(`Cannot reach backend ${BASE} (${e.cause ? e.cause.code || e.cause.message : e.message})`),
  );
  const text = await response.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(`/user/getCur returned non-JSON (HTTP ${response.status})`, text.slice(0, 300));
  }
  if (!response.ok || json.success === false || !json.data?.id) {
    die('Authentication failed: invalid or expired credentials', json);
  }
  if (!DOMAIN && json.data.domainId) DOMAIN = String(json.data.domainId);
  return json.data;
}

async function login() {
  if (cachedHeaders) return cachedHeaders;
  const env = buildEffectiveEnv();
  const language = env.ONTOMATO_LANGUAGE || DEFAULT_LANGUAGE;

  // 1. In-platform callback mode always takes precedence.
  if (isPlatformCallbackMode('ontology', env)) {
    const conn = await resolveConnection('ontology', {
      env,
      cwd: process.cwd(),
      skillDir: SKILL_DIR,
      defaultLanguage: DEFAULT_LANGUAGE,
    });
    cachedHeaders = conn.headers;
    authMode = 'callback';
    return cachedHeaders;
  }

  // 2. Explicit username/password login (CLI flags, login command, or OA_CODE/OA_PASS without token/API key).
  if (CODE && PASS && (EXPLICIT_USER_LOGIN || (!env.ONTOMATO_API_KEY && !env.ONTOMATO_TK))) {
    if (!DOMAIN) die('Username/password login requires a domain ID: set OA_DOMAIN or pass --domain');
    try {
      const auth = await authenticateWithSso(
        { ontologyUrl: BASE, user: CODE, password: PASS, domainId: DOMAIN },
        { language, authUrl: AUTH || undefined },
      );
      cachedHeaders = { tk: auth.tk, 'Accept-Language': language };
      authMode = 'password';
      return cachedHeaders;
    } catch (error) {
      die(error instanceof Error ? error.message : String(error));
    }
  }

  // 3. External env vars (ONTOMATO_API_KEY / ONTOMATO_TK / OA_*) or application.yml (+ SSO).
  let conn;
  try {
    conn = await resolveConnection('ontology', {
      env: { ...env, ONTOMATO_ONTOLOGY_URL: BASE },
      cwd: process.cwd(),
      skillDir: SKILL_DIR,
      defaultLanguage: DEFAULT_LANGUAGE,
      requireAuth: true,
    });
  } catch (error) {
    die(error instanceof Error ? error.message : String(error));
  }
  cachedHeaders = conn.headers;
  authMode = conn.headers['X-API-Key'] ? 'apikey' : 'token';
  await currentUser(cachedHeaders);
  return cachedHeaders;
}

async function me() {
  if (cachedMe) return cachedMe;
  const data = await get('/user/getCur');
  if (!data || !data.id) die(msg('当前凭据没有用户 id', 'Current credentials returned no user id'));
  cachedMe = data;
  return cachedMe;
}

async function post(backendPath, body) {
  if (DRY) {
    console.log(JSON.stringify({ dryRun: true, method: 'POST', path: backendPath, body }, null, 2));
    return { dryRun: true };
  }
  await login();
  const r = await fetch(`${BASE}${backendPath}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(body === undefined ? {} : body),
  }).catch((e) => die(msg(
    `连不上后端 ${BASE}（${e.cause ? e.cause.code || e.cause.message : e.message}）`,
    `Cannot reach backend ${BASE} (${e.cause ? e.cause.code || e.cause.message : e.message})`,
  )));
  const text = await r.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(msg(`${backendPath} 返回非 JSON（HTTP ${r.status}）`, `${backendPath} returned non-JSON (HTTP ${r.status})`), text.slice(0, 500));
  }
  if (json.success === false) die(msg(`${backendPath} 失败`, `${backendPath} failed`), json.message || json);
  return json.data !== undefined ? json.data : json;
}

async function postTolerant(backendPath, body) {
  if (DRY) {
    console.log(JSON.stringify({ dryRun: true, method: 'POST', path: backendPath, body }, null, 2));
    return { ok: true, dryRun: true };
  }
  try {
    await login();
    const response = await fetch(`${BASE}${backendPath}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body === undefined ? {} : body),
    });
    const text = await response.text();
    let json;
    try {
      json = JSON.parse(text);
    } catch {
      return { ok: false, error: msg(`${backendPath} 返回非 JSON（HTTP ${response.status}）`, `${backendPath} returned non-JSON (HTTP ${response.status})`) };
    }
    if (!response.ok || json.success === false) {
      return { ok: false, error: json.message || json.code || `HTTP ${response.status}` };
    }
    return { ok: true, data: json.data !== undefined ? json.data : json };
  } catch (error) {
    return { ok: false, error: error.message };
  }
}

async function get(backendPath) {
  if (DRY) {
    console.log(JSON.stringify({ dryRun: true, method: 'GET', path: backendPath }, null, 2));
    return { dryRun: true };
  }
  await login();
  const r = await fetch(`${BASE}${backendPath}`, { headers: authHeaders() });
  const text = await r.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(msg(`${backendPath} 返回非 JSON（HTTP ${r.status}）`, `${backendPath} returned non-JSON (HTTP ${r.status})`), text.slice(0, 500));
  }
  if (json.success === false) die(msg(`${backendPath} 失败`, `${backendPath} failed`), json.message || json);
  return json.data !== undefined ? json.data : json;
}

async function praxis(method, path, body) {
  if (DRY) {
    console.log(JSON.stringify({ dryRun: true, method, praxis: PRAXIS + path, body }, null, 2));
    return { dryRun: true };
  }
  await login();
  const target = new URL(`${PRAXIS}${path}`);
  if (DOMAIN && !target.searchParams.has('domainId')) target.searchParams.set('domainId', DOMAIN);
  const r = await fetch(target, {
    method,
    headers: {
      "content-type": "application/json",
      ...authHeaders(),
      ...(DOMAIN ? { "x-ontomato-domain-id": DOMAIN } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch((e) => die(msg(
    `连不上 Praxis ${PRAXIS}（${e.cause ? e.cause.code || e.cause.message : e.message}）\n  Praxis 没起时，OntoPlato 的拉式 Action 仍可用，但账本/待办/审批不可用。`,
    `Cannot reach Praxis ${PRAXIS} (${e.cause ? e.cause.code || e.cause.message : e.message})\n  When Praxis is offline, OntoPlato pull-based Actions still work, but ledger/inbox/approvals are unavailable.`,
  )));
  const text = await r.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(msg(`Praxis ${path} 返回非 JSON（HTTP ${r.status}）`, `Praxis ${path} returned non-JSON (HTTP ${r.status})`), text.slice(0, 500));
  }
  if (!r.ok) die(msg(`Praxis ${path} 失败（HTTP ${r.status}）`, `Praxis ${path} failed (HTTP ${r.status})`), json.error || json);
  return json;
}

async function praxisTolerant(method, path, body) {
  if (DRY) return { ok: true, dryRun: true, data: null };
  try {
    await login();
    const target = new URL(`${PRAXIS}${path}`);
    if (DOMAIN && !target.searchParams.has('domainId')) target.searchParams.set('domainId', DOMAIN);
    const r = await fetch(target, {
      method,
      headers: {
        'content-type': 'application/json',
        ...authHeaders(),
        ...(DOMAIN ? { 'x-ontomato-domain-id': DOMAIN } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await r.text();
    let json;
    try {
      json = JSON.parse(text);
    } catch {
      return { ok: false, error: `HTTP ${r.status}` };
    }
    if (!r.ok) return { ok: false, error: json.error || `HTTP ${r.status}` };
    return { ok: true, data: json };
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error) };
  }
}

async function enrichInbox(rawItems) {
  if (!Array.isArray(rawItems) || rawItems.length === 0) return [];
  const runIds = [...new Set(rawItems.map((item) => item?.runId).filter(Boolean))];
  const runsById = new Map();
  await Promise.all(runIds.map(async (runId) => {
    const res = await praxisTolerant('GET', `/runs/${encodeURIComponent(runId)}`);
    runsById.set(runId, res.ok ? res.data : null);
  }));
  const workflowNames = new Map();
  const workflowsRes = await postTolerant('/workflow/query', {});
  if (workflowsRes.ok && Array.isArray(workflowsRes.data)) {
    for (const wf of workflowsRes.data) {
      if (wf?.id && wf?.name) workflowNames.set(String(wf.id), String(wf.name));
    }
  }
  return rawItems.map((item) => {
    const run = runsById.get(item.runId) || null;
    const workflowId = run?.templateRef ? String(run.templateRef).replace(/^workflow:/, '') : null;
    const workflowName = (workflowId && workflowNames.get(workflowId)) || run?.model?.name || run?.goalText || null;
    const node = (run?.model?.nodes || []).find((candidate) => candidate.id === item.nodeId) || null;
    const nodeName = node?.name || node?.title || null;
    return {
      ...item,
      workflowId,
      workflowName,
      nodeName,
      requester: run?.requester ?? null,
      actsOn: Array.isArray(run?.actsOn) ? run.actsOn : [],
      runStatus: run?.status ?? null,
    };
  });
}

function actionFailure(actionId, message) {
  const line = /at program\.py line (\d+)/.exec(message || '');
  return {
    ok: false,
    actionId,
    message,
    ...(line ? {
      programLine: Number(line[1]),
      hint: 'The Action program rejected this run. Inspect its logic and current business state before retrying.',
    } : {}),
  };
}

async function executeAction(actionId, param) {
  if (DRY) {
    console.log(JSON.stringify({
      dryRun: true,
      method: 'POST',
      path: '/action/execute',
      multipart: { id: actionId, param: param || {} },
    }, null, 2));
    return { ok: true, dryRun: true };
  }
  await login();
  const fd = new FormData();
  fd.append('id', actionId);
  fd.append('param', JSON.stringify(param || {}));
  const r = await fetch(`${BASE}/action/execute`, {
    method: 'POST',
    headers: authHeaders(),
    body: fd,
  });
  const text = await r.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(msg(`/action/execute 返回非 JSON（HTTP ${r.status}）`, `/action/execute returned non-JSON (HTTP ${r.status})`), text.slice(0, 500));
  }
  if (!r.ok || json.success !== true) {
    return actionFailure(actionId, json.message || `HTTP ${r.status}`);
  }
  const data = json.data || {};
  if (data.error) return actionFailure(actionId, data.error);
  let result = data.result;
  try {
    result = JSON.parse(result);
  } catch {
    /* keep string */
  }
  return { ok: true, result };
}

function rowsOf(data) {
  if (Array.isArray(data)) return data;
  if (!data) return [];
  return data.rows || data.data || data.records || data.list || [];
}

function requireArg(args, index, usage) {
  if (!args[index]) die(msg(`用法: ${usage}`, `Usage: ${usage}`));
  return args[index];
}

async function myActions() {
  const [user, actions] = await Promise.all([
    me(),
    post('/action/queryList', { purpose: 'execute' }),
  ]);
  return {
    user: { id: user.id, loginCode: user.loginCode, userName: user.userName },
    actions: actions.map(({ id, name, description, status, approvalMode, target, function: definition }) => ({
      actionId: id, name, description, status, approvalMode, target,
      parameters: definition?.parameters ?? [],
    })),
  };
}

function matchTokens(text) {
  const lower = String(text || "").toLocaleLowerCase();
  const tokens = new Set((lower.match(/[a-z0-9_]{2,}/g) || []));
  for (const run of lower.match(/[\p{Script=Han}]{2,}/gu) || []) {
    for (let index = 0; index + 1 < run.length; index += 1) {
      tokens.add(run.slice(index, index + 2));
    }
  }
  return [...tokens];
}

async function workflowOptions(question = "") {
  const [workflows, actions] = await Promise.all([
    post("/workflow/query", { status: "ACTIVE" }),
    post("/action/queryList", {}),
  ]);
  const actionById = new Map((actions || []).map((action) => [action.id, action]));
  const query = String(question || "").trim().toLocaleLowerCase();
  const tokens = matchTokens(query);
  const matches = (workflows || [])
    .filter((workflow) => !workflow.status || workflow.status === "ACTIVE")
    .map((workflow) => {
      const steps = (workflow.steps || []).map((step, index) => {
        const action = actionById.get(step.actionId) || {};
        return {
          stepRef: `s${step.stepNo ?? index + 1}`,
          stepNo: step.stepNo ?? index + 1,
          name: step.name ?? null,
          description: step.description ?? null,
          roleCode: step.roleCode ?? null,
          actionId: step.actionId ?? null,
          actionName: action.name ?? null,
          actionDescription: action.description ?? null,
          actionType: step.actionType ?? null,
          invocationMode: step.invocationMode ?? "manual",
          caseScoped: step.caseScoped === true,
          actorPolicy: step.actorPolicy ?? { mode: "none" },
        };
      });
      const searchable = [
        workflow.name,
        workflow.description,
        ...steps.flatMap((step) => [
          step.name,
          step.description,
          step.roleCode,
          step.actionName,
          step.actionDescription,
        ]),
      ].filter(Boolean).join(" ").toLocaleLowerCase();
      let score = 0;
      if (query && workflow.name && query.includes(String(workflow.name).toLocaleLowerCase())) {
        score += 100;
      }
      const matchedTerms = tokens.filter((token) => searchable.includes(token));
      score += matchedTerms.reduce((total, token) => total + (token.length > 1 ? 2 : 1), 0);
      return {
        workflowId: workflow.id,
        name: workflow.name ?? null,
        description: workflow.description ?? null,
        version: workflow.version ?? null,
        runClassName: workflow.runClassName ?? null,
        temporary: workflow.temporary === true || workflow.runClassName === "workflow_case",
        score,
        matchedTerms: [...new Set(matchedTerms)].slice(0, 20),
        steps,
      };
    })
    .filter((workflow) => !query || workflow.score > 0)
    .sort((left, right) => right.score - left.score || String(left.name).localeCompare(String(right.name)));
  return {
    question: question || null,
    count: matches.length,
    matches,
    routing: {
      workflowMatch: "If a business request names a process, stage, role or operation that appears here, use start for a new Run or inbox for an existing Run; do not call the step Action directly.",
      directActionOnly: "Use run only when no ACTIVE workflow is the source of the operation and the Action is a standalone direct capability.",
    },
  };
}

// ---------------------------------------------------------------- dispatch
const [cmd, ...args] = ARGV;

if (cmd === 'login') {
  if (args[0]) {
    CODE = args[0];
    EXPLICIT_USER_LOGIN = true;
  }
  if (args[1]) PASS = args[1];
  if (args[2]) DOMAIN = args[2];
  await login();
  const user = await currentUser(authHeaders());
  console.log(JSON.stringify({ ok: true, authMode, loginCode: user.loginCode, domainId: user.domainId, domainName: user.domainName }, null, 2));
} else if (cmd === 'me') {
  const u = await me();
  console.log(JSON.stringify({ id: u.id, loginCode: u.loginCode, userName: u.userName, domainId: u.domainId, domainName: u.domainName, roles: u.roles, isAdmin: u.isAdmin }, null, 2));
} else if (cmd === 'me-full') {
  console.log(JSON.stringify(await me(), null, 2));
} else if (cmd === 'ping') {
  const data = await post('/workflow/query', {});
  console.log(JSON.stringify({ ok: true, workflows: Array.isArray(data) ? data.length : undefined }, null, 2));
} else if (cmd === 'praxis-health') {
  const runs = await praxis('GET', '/runs?limit=1');
  console.log(JSON.stringify({ ok: true, praxis: PRAXIS, runs: Array.isArray(runs) ? runs.length : undefined }, null, 2));
} else if (cmd === 'org-graph') {
  console.log(JSON.stringify(await post('/org-scope/graph', {}), null, 2));
} else if (cmd === 'subjects') {
  console.log(JSON.stringify(await post('/workflow/subjects', {}), null, 2));
} else if (cmd === 'roles') {
  const data = await post('/role/getRoleInfoPage', { pageNum: 1, pageSize: 200, cdt: '' });
  console.log(JSON.stringify(rowsOf(data).map((r) => ({ id: r.id, roleName: r.roleName, roleDesc: r.roleDesc })), null, 2));
} else if (cmd === 'dsl') {
  const body = readJsonArg(requireArg(args, 0, 'dsl <json|@json>'));
  console.log(JSON.stringify(await post('/dsl/executeV1', body), null, 2));
} else if (cmd === 'my-actions') {
  const result = await myActions();
  console.log(JSON.stringify(result, null, 2));
} else if (cmd === 'workflows') {
  const question = args.join(' ').trim();
  console.log(JSON.stringify(await workflowOptions(question), null, 2));
} else if (cmd === 'action') {
  const actionId = requireArg(args, 0, 'action <actionId>');
  const action = await post('/action/queryById', { id: actionId, purpose: 'execute' });
  if (!action) die(msg(`Action 不存在: ${actionId}`, `Action not found: ${actionId}`));
  console.log(JSON.stringify(action, null, 2));
} else if (cmd === 'find') {
  const question = requireArg(args, 0, msg('find <需求描述> [className]', 'find <query> [className]'));
  const className = args[1] || undefined;
  const mine = await myActions();
  const terms = question.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const rows = mine.actions
    .filter((action) => !className || action.target?.className === className
      || action.parameters.some((parameter) => parameter.classNames?.includes(className)))
    .filter((action) => {
      const searchable = [
        action.name,
        action.description,
        ...action.parameters.flatMap((parameter) => [parameter.name, parameter.description]),
      ].filter(Boolean).join(' ').toLocaleLowerCase();
      return terms.length === 0 || terms.some((term) => searchable.includes(term));
    })
    .map((action) => ({ ...action, allowed: true }));
  console.log(JSON.stringify({
    question,
    className: className ?? null,
    mode: 'authorized-local',
    allowed: rows,
    denied: [],
    note: msg('在动作属主返回的当前主体可独立执行动作中查找。', 'Searched across standalone executable Actions returned for the current subject.'),
  }, null, 2));
} else if (cmd === 'inbox') {
  const user = await me();
  const rawItems = await praxis('GET', `/inbox?assignee=${encodeURIComponent(user.loginCode)}`);
  const items = await enrichInbox(rawItems);
  console.log(JSON.stringify(items, null, 2));
} else if (cmd === 'item') {
  const runId = requireArg(args, 0, 'item <runId> <workItemId>');
  const workItemId = requireArg(args, 1, 'item <runId> <workItemId>');
  const run = await praxis('GET', `/runs/${encodeURIComponent(runId)}`);
  const item = (run.workItems || []).find((candidate) => candidate.id === workItemId);
  if (!item) die(msg(`WorkItem 不存在: ${workItemId}`, `WorkItem not found: ${workItemId}`));
  const node = (run.model?.nodes || []).find((candidate) => candidate.id === item.nodeId) || null;
  console.log(JSON.stringify({ runId, runStatus: run.status, item, node }, null, 2));
} else if (cmd === 'runs') {
  const query = new URLSearchParams();
  for (let i = 0; i < args.length; i += 1) {
    const arg = args[i];
    if (arg === '--mine') {
      const user = await me();
      query.set('requester', user.loginCode);
    } else if (arg === '--workflow') {
      query.set('workflowId', requireArg(args, i + 1, 'runs --workflow <workflowId>'));
      i += 1;
    } else if (arg === '--requester') {
      query.set('requester', requireArg(args, i + 1, 'runs --requester <loginCode>'));
      i += 1;
    } else if (!arg.startsWith('--') && !query.has('status')) {
      query.set('status', arg);
    }
  }
  const qs = query.toString();
  console.log(JSON.stringify(await praxis('GET', `/runs${qs ? `?${qs}` : ''}`), null, 2));
} else if (cmd === 'run-status') {
  console.log(JSON.stringify(await praxis('GET', `/runs/${encodeURIComponent(requireArg(args, 0, 'run-status <runId>'))}`), null, 2));
} else if (cmd === 'case') {
  const runId = requireArg(args, 0, 'case <runId>');
  console.log(JSON.stringify(await praxis('GET', `/runs/${encodeURIComponent(runId)}/case`), null, 2));
} else if (cmd === 'case-submit') {
  const runId = requireArg(args, 0, 'case-submit <runId> <json|@json>');
  const payload = readJsonArg(requireArg(args, 1, 'case-submit <runId> <json|@json>'));
  console.log(JSON.stringify(await praxis('POST', `/runs/${encodeURIComponent(runId)}/case/submit`, { payload }), null, 2));
} else if (cmd === 'case-fill') {
  const runId = requireArg(args, 0, 'case-fill <runId> <json|@json>');
  const payload = readJsonArg(requireArg(args, 1, 'case-fill <runId> <json|@json>'));
  console.log(JSON.stringify(await praxis('POST', `/runs/${encodeURIComponent(runId)}/case/fill`, { payload }), null, 2));
} else if (cmd === 'case-close') {
  const runId = requireArg(args, 0, 'case-close <runId>');
  console.log(JSON.stringify(await praxis('POST', `/runs/${encodeURIComponent(runId)}/case/close`, {}), null, 2));
} else if (cmd === 'start') {
  const workflowId = requireArg(args, 0, 'start <workflowId> [inputsJson] [--no-auto]');
  const inputs = args[1] && !args[1].startsWith('--') ? JSON.parse(args[1]) : {};
  const requester = DRY ? CODE : (await me()).loginCode;
  const run = await praxis('POST', '/runs', { workflowId, requester, inputs, auto: !args.includes('--no-auto') });
  console.log(JSON.stringify(run, null, 2));
} else if (cmd === 'bind') {
  const runId = requireArg(args, 0, 'bind <runId> <targetClass> <targetId>');
  const targetClass = requireArg(args, 1, 'bind <runId> <targetClass> <targetId>');
  const targetId = requireArg(args, 2, 'bind <runId> <targetClass> <targetId>');
  console.log(JSON.stringify(await praxis('POST', `/runs/${encodeURIComponent(runId)}/acts-on`, { targetClass, targetId }), null, 2));
} else if (cmd === 'template') {
  console.log(JSON.stringify(await praxis('GET', `/workflows/${encodeURIComponent(requireArg(args, 0, 'template <workflowId>'))}/template`), null, 2));
} else if (cmd === 'tick') {
  console.log(JSON.stringify(await praxis('POST', `/runs/${encodeURIComponent(requireArg(args, 0, 'tick <runId>'))}/tick`, {}), null, 2));
} else if (cmd === 'run') {
  const actionId = requireArg(args, 0, 'run <actionId> <paramJson>');
  const param = args[1] ? JSON.parse(args[1]) : {};
  const out = await executeAction(actionId, param);
  console.log(JSON.stringify(out, null, 2));
  if (!out.ok) process.exit(2);
} else if (cmd === 'decide') {
  const stepId = requireArg(args, 0, 'decide <stepId> <approve|reject> [comment]');
  const verdict = requireArg(args, 1, 'decide <stepId> <approve|reject> [comment]');
  if (!['approve', 'reject'].includes(verdict)) die(msg('verdict 只能是 approve 或 reject', 'verdict must be approve or reject'));
  const decider = DRY ? CODE : (await me()).loginCode;
  const body = { verdict, decider, comment: args[2] ?? null };
  console.log(JSON.stringify(await praxis('POST', `/steps/${encodeURIComponent(stepId)}/decide`, body), null, 2));
} else if (cmd === 'decide-item') {
  const runId = requireArg(args, 0, 'decide-item <runId> <workItemId> <approve|reject> [comment]');
  const workItemId = requireArg(args, 1, 'decide-item <runId> <workItemId> <approve|reject> [comment]');
  const verdict = requireArg(args, 2, 'decide-item <runId> <workItemId> <approve|reject> [comment]');
  if (!['approve', 'reject'].includes(verdict)) die(msg('verdict 只能是 approve 或 reject', 'verdict must be approve or reject'));
  const decider = DRY ? CODE : (await me()).loginCode;
  console.log(JSON.stringify(await praxis(
    'POST',
    `/runs/${encodeURIComponent(runId)}/work-items/${encodeURIComponent(workItemId)}/decide`,
    { verdict, decider, comment: args[3] ?? null },
  ), null, 2));
} else if (cmd === 'assign') {
  const stepId = requireArg(args, 0, 'assign <stepId> <principal|--clear>');
  const principal = args[1] === '--clear' ? null : requireArg(args, 1, 'assign <stepId> <principal|--clear>');
  const assignedBy = DRY ? CODE : (await me()).loginCode;
  console.log(JSON.stringify(await praxis('POST', `/steps/${encodeURIComponent(stepId)}/assign`, { principal, assignedBy }), null, 2));
} else if (cmd === 'assign-item') {
  const runId = requireArg(args, 0, 'assign-item <runId> <workItemId> <principal>');
  const workItemId = requireArg(args, 1, 'assign-item <runId> <workItemId> <principal>');
  const principal = requireArg(args, 2, 'assign-item <runId> <workItemId> <principal>');
  const assignedBy = DRY ? CODE : (await me()).loginCode;
  console.log(JSON.stringify(await praxis(
    'POST',
    `/runs/${encodeURIComponent(runId)}/work-items/${encodeURIComponent(workItemId)}/assign`,
    { principal, assignedBy },
  ), null, 2));
} else if (cmd === 'answer-item') {
  const runId = requireArg(args, 0, 'answer-item <runId> <workItemId> <message> [--option <n>]');
  const workItemId = requireArg(args, 1, 'answer-item <runId> <workItemId> <message> [--option <n>]');
  const message = requireArg(args, 2, 'answer-item <runId> <workItemId> <message> [--option <n>]');
  const optionIndex = args.indexOf('--option');
  const selectedOption = optionIndex >= 0 ? Number(requireArg(args, optionIndex + 1, 'answer-item --option <n>')) : undefined;
  console.log(JSON.stringify(await praxis(
    'POST',
    `/runs/${encodeURIComponent(runId)}/work-items/${encodeURIComponent(workItemId)}/answer`,
    { message, ...(selectedOption === undefined ? {} : { selectedOption }) },
  ), null, 2));
} else if (cmd === 'candidates') {
  const stepId = requireArg(args, 0, 'candidates <stepId>');
  console.log(JSON.stringify(await praxis('GET', `/steps/${encodeURIComponent(stepId)}/candidates`), null, 2));
} else if (cmd === 'temp-save') {
  const body = readJsonArg(requireArg(args, 0, 'temp-save <json>{name?,steps,runClassName,runContract?} [--draft] [--run <inputsJson>] [--no-auto]'));
  const draft = args.includes('--draft');
  const stamp = new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14);
  body.name = body.name || `TMP-${stamp}`;
  body.description = `[temporary] ${body.description || body.name}`;
  const saved = await post('/workflow/save', body);
  const workflowId = saved.id;
  const out = { workflowId, name: saved.name, status: saved.status, version: saved.version, activated: false, runId: null };
  if (!draft && !DRY) {
    const activated = await post('/workflow/activate', { id: workflowId });
    out.status = activated.status;
    out.version = activated.version;
    out.activated = true;
    out.activationNotes = activated.activationNotes;
    const runIndex = args.indexOf('--run');
    if (runIndex >= 0) {
      const inputs = readJsonArg(args[runIndex + 1]);
      const requester = DRY ? CODE : (await me()).loginCode;
      const run = await praxis('POST', '/runs', {
        workflowId,
        requester,
        inputs,
        auto: !args.includes('--no-auto'),
      });
      out.runId = run.id;
      out.runStatus = run.status;
    }
  }
  out.note = msg(
    '这是“临时流程”的生命周期实现：DRAFT→ACTIVE→可选 Run；结束后用 temp-clean 停用并删除。',
    'Temporary workflow lifecycle: DRAFT -> ACTIVE -> optional Run; deactivate and delete with temp-clean when finished.',
  );
  console.log(JSON.stringify(out, null, 2));
} else if (cmd === 'temp-clean') {
  const workflowId = requireArg(args, 0, 'temp-clean <workflowId>');
  const deactivation = await postTolerant('/workflow/deactivate', { id: workflowId });
  const deactivated = deactivation.ok && deactivation.data?.status !== 'ACTIVE';
  if (!deactivation.ok) {
    console.error(msg(
      `! 停用失败（可能本来就不是 ACTIVE）：${deactivation.error}`,
      `! Deactivation failed (it may not be ACTIVE): ${deactivation.error}`,
    ));
  } else if (deactivation.data?.status === 'ACTIVE') {
    die(msg(`临时流程 ${workflowId} 仍是 ACTIVE，未删除`, `Temporary workflow ${workflowId} is still ACTIVE; not deleted`));
  }
  await post('/workflow/delete', { id: workflowId });
  console.log(JSON.stringify({
    ok: true,
    workflowId,
    deactivated,
    deleted: true,
    note: msg(
      '已冻结的 Run 模板仍留在 Praxis 账本，不受影响',
      'Frozen Run templates remain intact in the Praxis ledger.',
    ),
  }, null, 2));
} else {
  console.log(msg(`OntoPlato 流程办理客户端

认证（三选一，无默认账号）：
  OA_CODE / OA_PASS / OA_DOMAIN   用户名+密码
  ONTOMATO_TK / OA_TOKEN          平台 token
  ONTOMATO_API_KEY / OA_API_KEY   OntoPlato API Key
  优先级：--token > --api-key > 用户名+密码；也可用 --user/--password/--domain。

端点：ONTOMATO_ONTOLOGY_URL 或 OA_BASE / OA_AUTH / PRAXIS_BASE
写命令支持 --dry-run（纯本地，不登录、不访问服务端、不执行）。

身份与发现
  login [--token <tk> | --api-key <key> | <code> <pass> [domainId]]
                                   验证当前认证
  me / ping                        当前账号（简要）/ 平台可达
  me-full                          当前账号完整信息（含 API/菜单权限）
  praxis-health                    当前域 Praxis 产品入口是否可达
  org-graph                        我的组织子树：下级组织、成员、角色、可执行能力
  subjects / roles                 主体 / 角色
  my-actions                       当前主体可独立执行的已发布动作
  workflows [需求]                 在 ACTIVE Workflow 中匹配流程、步骤、Action 和角色，决定调用链
  action <actionId>                看动作完整参数（类型/枚举/返回）
  find <需求> [className]          语义找动作，并标记我是否有权限
  dsl <json|@json>                 直接执行 DSL（用于读自己的数据/验证行权限）

执行（两条路径）
  run <actionId> <paramJson>       OntoPlato 拉式执行动作；前置条件判定是否轮到
  inbox                            Praxis 我的待办（唯一待办来源，含流程名、节点名、发起人与 actsOn）
  item <runId> <workItemId>        读取 canonical WorkItem 与节点定义
  runs [status] / run-status <id>  账本列表 / 单个 Run
  start <workflowId> [inputsJson] [--no-auto]  以我的身份创建 Run
  bind <runId> <targetClass> <targetId>        绑定业务对象（审批动作的 run_id）
  template <workflowId>            看冻结模板
  case <runId>                     读临时流程单（Case）
  case-submit <runId> <json>       发起人按 form_schema 写 Case
  case-fill <runId> <json>         当前办理人补写 Case
  case-close <runId>               结案（之后 Case 不可再写）
  tick <runId>                     手动推进
  decide-item <runId> <workItemId> approve|reject [comment]
                                   canonical WorkItem 审批
  assign-item <runId> <workItemId> <principal>
                                   canonical WorkItem 改钉
  answer-item <runId> <workItemId> <message> [--option <n>]
                                   回答 Agent waiting_input
  decide <stepId> approve|reject [comment]   旧固定步骤兼容
  assign <stepId> <principal|--clear>        旧固定步骤补钉/清钉
  candidates <stepId>              谁可以决定这一步

临时流程
  temp-save <json> [--draft] [--run <inputsJson>] [--no-auto]
                                   保存临时 Workflow；默认激活；可立即起 Run
  temp-clean <workflowId>          停用并删除临时 Workflow

注意：
- OntoPlato 的“流转”是拉式的：run 只是显式执行一个动作，是否允许由动作自己的
  submissionCriteria 和角色授权决定。
- Praxis 的 run 是账本：inbox 找 waiting 步，decide 让引擎以决定人身份执行审批动作。
  同一件事不要既 run 又 decide，会重复执行。
- 临时 Workflow 不是平台原生概念，是“唯一命名的 DRAFT→ACTIVE→运行→停用/删除”生命周期。
  它需要当前账号有 workflow 保存/激活权限；没有就先用 ontoplato-workflow-admin。
`, `OntoPlato Workflow Operator Client

Authentication (choose one; no default account):
  OA_CODE / OA_PASS / OA_DOMAIN   Username + password
  ONTOMATO_TK / OA_TOKEN          Platform token
  ONTOMATO_API_KEY / OA_API_KEY   OntoPlato API Key
  Precedence: --token > --api-key > username+password; flags --user/--password/--domain also supported.

Endpoints: ONTOMATO_ONTOLOGY_URL or OA_BASE / OA_AUTH / PRAXIS_BASE
Write commands support --dry-run (local only; no login, network call, or persistence).

Identity & Discovery
  login [--token <tk> | --api-key <key> | <code> <pass> [domainId]]
                                   Verify current authentication
  me / ping                        Current user summary / platform reachability
  me-full                          Full current user info (including permissions)
  praxis-health                    Check Praxis product endpoint reachability
  org-graph                        My org subtree: units, members, roles, executable capabilities
  subjects / roles                 Subjects / roles
  my-actions                       Published Actions the current subject can execute standalone
  workflows [query]                Match ACTIVE workflows, steps, Actions, and roles
  action <actionId>                Inspect full Action parameters (types/enums/returns)
  find <query> [className]         Search executable Actions and check permission
  dsl <json|@json>                 Execute DSL directly (read data / verify row permissions)

Execution (Two Paths)
  run <actionId> <paramJson>       OntoPlato pull-based Action execution (submissionCriteria + grants)
  inbox                            Praxis inbox (single source of to-do items, with workflow/node names, requester, and actsOn)
  item <runId> <workItemId>        Read a canonical WorkItem and its node definition
  runs [status] / run-status <id>  Ledger run list / single Run detail
  start <workflowId> [inputsJson] [--no-auto]  Start a Run as current user
  bind <runId> <targetClass> <targetId>        Bind business object (run_id for approval Actions)
  template <workflowId>            Inspect frozen workflow template
  case <runId>                     Read temporary workflow Case
  case-submit <runId> <json>       Requester writes Case fields per form_schema
  case-fill <runId> <json>         Current assignee updates Case fields
  case-close <runId>               Close Case (read-only afterwards)
  tick <runId>                     Advance Run manually
  decide-item <runId> <workItemId> approve|reject [comment]
                                   Decide a canonical WorkItem
  assign-item <runId> <workItemId> <principal>
                                   Assign a canonical WorkItem
  answer-item <runId> <workItemId> <message> [--option <n>]
                                   Answer Agent waiting_input
  decide <stepId> approve|reject [comment]   Legacy fixed-step compatibility
  assign <stepId> <principal|--clear>        Legacy fixed-step pin / clear
  candidates <stepId>              List eligible approvers for a step

Temporary Workflows
  temp-save <json> [--draft] [--run <inputsJson>] [--no-auto]
                                   Save temporary workflow (activates by default; optional Run)
  temp-clean <workflowId>          Deactivate and delete temporary workflow

Notes:
- OntoPlato flow progression is pull-based: run executes an Action explicitly; eligibility is
  enforced by submissionCriteria and role grants.
- Praxis runs are ledger records: use inbox to find waiting steps and decide to let the engine
  execute the approval Action. Do not call both run and decide for the same step.
- A temporary workflow uses a uniquely named DRAFT -> ACTIVE -> Run -> deactivate/delete lifecycle.
  It requires workflow save/activate permissions; otherwise configure them with ontoplato-workflow-admin.
`));
  if (cmd && !['help', '--help', '-h'].includes(cmd)) {
    process.exitCode = 1;
  }
}

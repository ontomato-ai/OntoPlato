#!/usr/bin/env node
/**
 * OntoPlato workflow administrator client.
 *
 * Manages organization, members, roles, policies, Actions, Workflows,
 * Triggers, activation grants, and readiness verification for a domain.
 */
import fs from 'node:fs';
import crypto from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  authenticateWithSso,
  encryptRsaPkcs1,
  fetchSsoPublicKey,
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
function normalizeWorkbenchApiBase(raw) {
  const clean = String(raw || '').trim().replace(/\/+$/, '');
  if (!clean) return '';
  return clean.endsWith('/api') ? clean : `${clean}/api`;
}

const WORKBENCH = (
  isPlatformCallbackMode('workbench')
    ? process.env.ONTOMATO_WORKBENCH_URL
    : normalizeWorkbenchApiBase(
        EXTERNAL_URLS.workbenchUrl || EXTERNAL_URLS.envUrl || BASE.replace(/\/api\/data-query$/, ''),
      )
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

async function post(backendPath, body) {
  if (DRY) {
    const dryBody = backendPath === '/businessConfig/useMultiDataSource' ? redactConnectionSecrets(body) : body;
    console.log(JSON.stringify({ dryRun: true, method: 'POST', path: backendPath, body: dryBody }, null, 2));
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
  if (json.success === false) {
    die(
      json.code
        ? msg(`${backendPath} 失败 (${json.code})`, `${backendPath} failed (${json.code})`)
        : msg(`${backendPath} 失败`, `${backendPath} failed`),
      json.message || json,
    );
  }
  return json.data !== undefined ? json.data : json;
}

async function triggerRequest(method, suffix, body, headers = {}) {
  const path = '/platform/triggers' + suffix;
  if (DRY) return { dryRun: true, method, path, headers, body };
  await login();
  const response = await fetch(BASE + path, {
    method,
    headers: { ...authHeaders(), 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify(body),
  });
  if (!response.ok) die(`${method} ${path} (HTTP ${response.status})`, await response.text());
  return response.status === 204 ? { ok: true } : response.json();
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
  if (json.success === false) {
    die(
      json.code
        ? msg(`${backendPath} 失败 (${json.code})`, `${backendPath} failed (${json.code})`)
        : msg(`${backendPath} 失败`, `${backendPath} failed`),
      json.message || json,
    );
  }
  return json.data !== undefined ? json.data : json;
}

async function workbenchRequest(method, backendPath, body) {
  if (DRY) {
    console.log(JSON.stringify({ dryRun: true, method, workbench: WORKBENCH + backendPath, body }, null, 2));
    return { dryRun: true };
  }
  await login();
  const response = await fetch(`${WORKBENCH}${backendPath}`, {
    method,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...authHeaders(),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch((error) => die(msg(`连不上 Workbench ${WORKBENCH}（${error.message}）`, `Cannot reach Workbench ${WORKBENCH} (${error.message})`)));
  const text = await response.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(msg(`${backendPath} 返回非 JSON（HTTP ${response.status}）`, `${backendPath} returned non-JSON (HTTP ${response.status})`), text.slice(0, 500));
  }
  if (!response.ok || json.success === false) {
    die(msg(`${backendPath} 失败（HTTP ${response.status}）`, `${backendPath} failed (HTTP ${response.status})`), json.message || json.error || json);
  }
  return json.data !== undefined ? json.data : json;
}

async function workbenchUpload(file, overwrite) {
  if (DRY) {
    console.log(JSON.stringify({
      dryRun: true,
      method: 'POST',
      workbench: `${WORKBENCH}/skills/import${overwrite ? '?overwrite=true' : ''}`,
      multipart: { file },
    }, null, 2));
    return { dryRun: true };
  }
  if (!fs.existsSync(file)) die(msg(`技能包不存在: ${file}`, `Skill package not found: ${file}`));
  await login();
  const form = new FormData();
  form.append('file', new Blob([fs.readFileSync(file)], { type: 'application/zip' }), file.split('/').at(-1));
  const response = await fetch(`${WORKBENCH}/skills/import${overwrite ? '?overwrite=true' : ''}`, {
    method: 'POST',
    headers: authHeaders(),
    body: form,
  }).catch((error) => die(msg(`连不上 Workbench ${WORKBENCH}（${error.message}）`, `Cannot reach Workbench ${WORKBENCH} (${error.message})`)));
  const text = await response.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    die(msg(`/skills/import 返回非 JSON（HTTP ${response.status}）`, `/skills/import returned non-JSON (HTTP ${response.status})`), text.slice(0, 500));
  }
  if (!response.ok || json.success === false) die(msg('/skills/import 失败', '/skills/import failed'), json.message || json.error || json);
  return json;
}

async function workbenchDownload(backendPath, output) {
  if (DRY) {
    console.log(JSON.stringify({
      dryRun: true,
      method: 'GET',
      workbench: WORKBENCH + backendPath,
      output,
    }, null, 2));
    return { dryRun: true };
  }
  await login();
  const response = await fetch(`${WORKBENCH}${backendPath}`, { headers: authHeaders() })
    .catch((error) => die(msg(`连不上 Workbench ${WORKBENCH}（${error.message}）`, `Cannot reach Workbench ${WORKBENCH} (${error.message})`)));
  if (!response.ok) die(msg(`${backendPath} 失败（HTTP ${response.status}）`, `${backendPath} failed (HTTP ${response.status})`), await response.text());
  fs.writeFileSync(output, Buffer.from(await response.arrayBuffer()));
  return { output, bytes: fs.statSync(output).size };
}

async function praxisGet(path, domainId = DOMAIN) {
  if (DRY) {
    console.log(JSON.stringify({ dryRun: true, method: 'GET', praxis: PRAXIS + path, domainId }, null, 2));
    return { dryRun: true };
  }
  await login();
  const target = new URL(`${PRAXIS}${path}`);
  if (domainId && !target.searchParams.has('domainId')) target.searchParams.set('domainId', domainId);
  const response = await fetch(target, {
    headers: authHeaders(),
  }).catch((error) => die(msg(`连不上 Praxis 产品接口 ${PRAXIS}: ${error.message}`, `Cannot reach Praxis API ${PRAXIS}: ${error.message}`)));
  const text = await response.text();
  let body;
  try {
    body = JSON.parse(text);
  } catch {
    die(msg(`Praxis ${path} 返回非 JSON（HTTP ${response.status}）`, `Praxis ${path} returned non-JSON (HTTP ${response.status})`), text.slice(0, 500));
  }
  if (!response.ok) die(msg(`Praxis ${path} 失败（HTTP ${response.status}）`, `Praxis ${path} failed (HTTP ${response.status})`), body.error || body);
  return body;
}

const page = { pageNum: 1, pageSize: 200, cdt: '' };
const PRAXIS_LEDGER_CLASSES = [
  'workflow_run',
  'workflow_case',
  'step_run',
  'node_instance',
  'node_transition',
  'work_item',
  'artifact',
  'approval_decision',
  'model_decision',
  'context_assembly',
  'assignment_request',
  'agent_execution_request',
  'agent_mailbox_item',
];
const PRAXIS_LEDGER_RELATIONSHIPS = [
  'workflow_run_workflow_case',
  'workflow_run_steps',
  'workflow_run_nodes',
  'workflow_run_transitions',
  'workflow_run_work_items',
  'workflow_run_artifacts',
  'node_instance_work_items',
  'node_instance_artifacts',
  'node_instance_outgoing_transitions',
  'work_item_artifacts',
  'workflow_run_approvals',
  'step_run_approvals',
  'workflow_run_model_decisions',
  'step_run_model_decisions',
  'workflow_run_contexts',
  'step_run_contexts',
  'workflow_run_assignments',
  'step_run_assignments',
  'workflow_run_agent_requests',
  'node_instance_agent_requests',
  'work_item_agent_requests',
];

function queryString(params) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') query.set(name, String(value));
  }
  const text = query.toString();
  return text ? `?${text}` : '';
}

function requireObject(value, usage) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) die(msg(`${usage} 需要一个 JSON 对象`, `${usage} requires a JSON object`));
  return value;
}

function redactConnectionSecrets(body) {
  const copy = structuredClone(body);
  for (const source of copy?.dataSources || []) {
    if (!source.connection || typeof source.connection !== 'object') continue;
    for (const name of ['password', 'secret', 'token', 'apiKey']) {
      if (source.connection[name]) source.connection[name] = '***';
    }
  }
  return copy;
}

function praxisMultiSourceDefinition(input) {
  const body = requireObject(input, 'praxis-multisource-save');
  const rawSources = Array.isArray(body.dataSources) ? body.dataSources : null;
  const business = body.business ?? rawSources?.find((source) => source.id === 'business');
  const ledger = body.ledger ?? rawSources?.find((source) => source.id === 'ledger');
  if (!business || !ledger) {
    die(msg(
      'praxis-multisource-save 需要 business 和 ledger 两个源；也可直接提交含 id=business/ledger 的 dataSources',
      'praxis-multisource-save requires both business and ledger sources (or dataSources entries with id="business" and id="ledger")',
    ));
  }
  const builtInLedger = ledger.builtin === true;
  const validatedSources = builtInLedger ? [['business', business]] : [['business', business], ['ledger', ledger]];
  for (const [id, source] of validatedSources) {
    if (!source.adapterType || String(source.adapterType).trim() === '' || source.adapterType === 'multi') {
      die(msg(`${id} 源必须指定已安装的非 multi adapterType`, `${id} source must specify an installed non-multi adapterType`));
    }
    if (!source.connection || typeof source.connection !== 'object' || Array.isArray(source.connection)) {
      die(msg(`${id} 源必须提供 connection 对象`, `${id} source must provide a connection object`));
    }
  }
  const businessClasses = body.businessClasses
    ?? body.classes?.filter((route) => route.sourceId === 'business').map((route) => route.forOntoMap)
    ?? [];
  if (!Array.isArray(businessClasses) || businessClasses.length === 0) {
    die(msg('praxis-multisource-save 需要 businessClasses，至少包含一个业务对象类', 'praxis-multisource-save requires businessClasses with at least one business object class'));
  }
  const ledgerClasses = body.ledgerClasses ?? PRAXIS_LEDGER_CLASSES;
  if (!Array.isArray(ledgerClasses) || ledgerClasses.length === 0) {
    die(msg('ledgerClasses 不能为空', 'ledgerClasses cannot be empty'));
  }
  const classes = [
    ...businessClasses.map((forOntoMap) => ({ forOntoMap, sourceId: 'business' })),
    ...ledgerClasses.map((forOntoMap) => ({ forOntoMap, sourceId: 'ledger' })),
  ];
  if (new Set(classes.map((route) => route.forOntoMap)).size !== classes.length) {
    die(msg('businessClasses 与 ledgerClasses 含重复类名；一个类只能路由到一个源', 'Duplicate class names between businessClasses and ledgerClasses; each class can route to only one source'));
  }
  const ledgerEntry = builtInLedger
    ? {
        id: 'ledger',
        ...(ledger.label ? { label: ledger.label } : {}),
        builtin: true,
      }
    : {
        id: 'ledger',
        label: ledger.label || msg('Praxis 账本（只读）', 'Praxis Ledger (Read-only)'),
        adapterType: ledger.adapterType,
        readOnly: true,
        connection: ledger.connection,
      };
  return {
    dataSources: [
      {
        id: 'business',
        label: business.label || msg('业务库', 'Business DB'),
        adapterType: business.adapterType,
        readOnly: false,
        connection: business.connection,
      },
      ledgerEntry,
    ],
    classes,
    relationships: Array.isArray(body.relationships) ? body.relationships : [],
  };
}

async function saveActions(jsonArg) {
  const input = readJsonArg(jsonArg);
  if (!input || typeof input !== 'object' || (Array.isArray(input) && input.length === 0)) {
    die(msg('action-save 需要一个 Action 对象或非空数组', 'action-save requires an Action object or a non-empty array'));
  }
  const items = Array.isArray(input) ? input : [input];
  const results = [];
  for (const item of items) {
    const saved = await post('/action/save', item);
    if (!DRY) {
      results.push({
        id: saved.id,
        name: saved.name,
        status: saved.status,
        function: saved.function ? { id: saved.function.id } : undefined,
        codeHash: saved.codeHash,
      });
    }
  }
  if (!DRY) {
    console.log(JSON.stringify(Array.isArray(input) ? results : results[0], null, 2));
  }
}

async function trialAction(id, jsonArg) {
  const body = { id };
  if (jsonArg !== undefined) {
    const extra = readJsonArg(jsonArg);
    if (!extra || typeof extra !== 'object' || Array.isArray(extra)) {
      die(msg(
        'action-trial 第二个参数应为 JSON 对象：{"sample"?:{...},"parameters"?:{...}}',
        'Second argument to action-trial must be a JSON object: {"sample"?:{...},"parameters"?:{...}}',
      ));
    }
    const unknown = Object.keys(extra).filter((key) => key !== 'sample' && key !== 'parameters');
    if (unknown.length > 0) {
      die(msg(
        `action-trial 仅接受 sample 和 parameters 字段，发现多余字段: ${unknown.join(', ')}`,
        `action-trial only accepts sample and parameters fields; unexpected: ${unknown.join(', ')}`,
      ));
    }
    if (extra.sample !== undefined) body.sample = extra.sample;
    if (extra.parameters !== undefined) body.parameters = extra.parameters;
  }
  const data = await post('/action/trial', body);
  if (DRY) return;
  console.log(JSON.stringify(data, null, 2));
  if (data && data.passed === false) process.exit(1);
}

async function setStatus(asset, id, status, extra = {}) {
  const res = await post(`/${asset}/setStatus`, { ids: [id], status, ...extra });
  if (DRY) return;
  const item = res?.items?.[0];
  if (!item || item.outcome !== 'success') {
    const reason = item?.error?.message || item?.message || item?.code || msg('未知拒绝原因', 'Unknown rejection reason');
    die(msg(`${asset} ${status} 失败 (${id}): ${reason}`, `${asset} ${status} failed (${id}): ${reason}`), item);
  }
  const saved = item.data || {};
  const out = { id: saved.id || item.id || id, status: saved.status || status };
  if (saved.codeHash !== undefined) out.codeHash = saved.codeHash;
  console.log(JSON.stringify(out, null, 2));
}

// Who may use a MetricView after its first publication: the whole domain, or one authorization policy.
function metricPublicationAccess(value) {
  if (value === 'domain') return { kind: 'domain' };
  const policyId = value.startsWith('policy:') ? value.slice('policy:'.length) : '';
  if (!policyId) die(msg('--access 只接受 domain 或 policy:<policyId>', '--access requires domain or policy:<policyId>'));
  return { kind: 'policy', policyId };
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
  const u = await get('/user/getCur');
  console.log(JSON.stringify({ id: u.id, loginCode: u.loginCode, userName: u.userName, domainId: u.domainId, domainName: u.domainName, roles: u.roles, isAdmin: u.isAdmin }, null, 2));
} else if (cmd === 'me-full') {
  console.log(JSON.stringify(await get('/user/getCur'), null, 2));
} else if (cmd === 'ping') {
  const data = await post('/workflow/query', {});
  console.log(JSON.stringify({ ok: true, workflows: Array.isArray(data) ? data.length : undefined }, null, 2));
} else if (cmd === 'domains') {
  console.log(JSON.stringify(await post('/domain/list', {}), null, 2));
} else if (cmd === 'domain-create') {
  const body = readJsonArg(requireArg(args, 0, 'domain-create <json>{domainName,domainDesc,adminLoginCode,adminPassword}'));
  if (!body.adminPassword || !String(body.adminPassword).trim()) die(msg('建域必须提供 adminPassword', 'domain-create requires adminPassword'));
  const plainPasswd = body.adminPasswordEncrypted ? null : String(body.adminPassword);
  delete body.adminPasswordEncrypted;
  if (plainPasswd && !DRY) {
    await login();
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const publicKeyPem = await fetchSsoPublicKey(`${BASE}/sso`, { language: process.env.ONTOMATO_LANGUAGE || DEFAULT_LANGUAGE });
      const payload = { ...body, adminPassword: encryptRsaPkcs1(plainPasswd, publicKeyPem) };
      const r = await fetch(`${BASE}/domain/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify(payload),
      }).catch((e) => die(msg(
        `连不上后端 ${BASE}（${e.cause ? e.cause.code || e.cause.message : e.message}）`,
        `Cannot reach backend ${BASE} (${e.cause ? e.cause.code || e.cause.message : e.message})`,
      )));
      const text = await r.text();
      let json;
      try {
        json = JSON.parse(text);
      } catch {
        die(msg(`/domain/create 返回非 JSON（HTTP ${r.status}）`, `/domain/create returned non-JSON (HTTP ${r.status})`), text.slice(0, 500));
      }
      if (json.success === false && json.data === 'AUTH_KEY_EXPIRED' && attempt === 0) continue;
      if (json.success === false) {
        die(
          json.code
            ? msg(`/domain/create 失败 (${json.code})`, `/domain/create failed (${json.code})`)
            : msg('/domain/create 失败', '/domain/create failed'),
          json.message || json,
        );
      }
      const data = json.data !== undefined ? json.data : json;
      console.log(JSON.stringify({
        ...data,
        note: msg('Praxis ledger 会在后台自动开通，用 domain-praxis-check 核对', 'Praxis ledger is provisioned automatically in the background; verify with domain-praxis-check'),
      }, null, 2));
      break;
    }
  } else {
    const data = await post('/domain/create', body);
    console.log(JSON.stringify({
      ...data,
      note: msg('Praxis ledger 会在后台自动开通，用 domain-praxis-check 核对', 'Praxis ledger is provisioned automatically in the background; verify with domain-praxis-check'),
    }, null, 2));
  }
} else if (cmd === 'domain-praxis-check') {
  if (!DRY) await login();
  const domainId = args[0] || DOMAIN;
  if (!domainId) {
    die(msg(
      'domain-praxis-check 需要目标域的域成员凭据（请使用该域管理员/成员账号并传入或推导 domainId）',
      'domain-praxis-check requires credentials belonging to the target domain (sign in as a member of that domain)',
    ));
  }
  const runs = await praxisGet('/runs?limit=1', domainId);
  console.log(JSON.stringify({ ok: true, domainId, praxis: PRAXIS, runs: Array.isArray(runs) ? runs.length : undefined }, null, 2));
} else if (cmd === 'schema-overview') {
  console.log(JSON.stringify(await get('/ontology/query/overview'), null, 2));
} else if (cmd === 'object-types') {
  console.log(JSON.stringify(await get('/ontology/model/object-types'), null, 2));
} else if (cmd === 'object-type') {
  const className = requireArg(args, 0, 'object-type <className>');
  console.log(JSON.stringify(await get(`/ontology/model/object-type${queryString({ className })}`), null, 2));
} else if (cmd === 'object-type-create') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'object-type-create <json>{className,primaryKeyName,showName,classDesc}')), 'object-type-create');
  console.log(JSON.stringify(await post('/ontology/model/object-type/create', body), null, 2));
} else if (cmd === 'object-type-update') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'object-type-update <json>{className,showName,classDesc}')), 'object-type-update');
  console.log(JSON.stringify(await post('/ontology/model/object-type/update', body), null, 2));
} else if (cmd === 'object-type-delete') {
  const className = requireArg(args, 0, 'object-type-delete <className>');
  console.log(JSON.stringify(await post('/ontology/model/object-type/delete', { className }), null, 2));
} else if (cmd === 'attributes') {
  const className = args[0];
  console.log(JSON.stringify(await get(`/ontology/model/attributes${queryString({ className })}`), null, 2));
} else if (cmd === 'attribute-create') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'attribute-create <json>{className,name,showName,type,attrDesc,enable,businessKey,primaryKey,options?}')), 'attribute-create');
  console.log(JSON.stringify(await post('/ontology/model/attribute/create', body), null, 2));
} else if (cmd === 'attribute-update') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'attribute-update <json>{className,name,showName,attrDesc,enable,businessKey,primaryKey?,options?}')), 'attribute-update');
  if (Object.hasOwn(body, 'type')) {
    die(msg(
      'attribute-update 不能直接改 type；新建同义属性并迁移数据，或按平台模型升级流程处理',
      'attribute-update cannot change type directly; create a new attribute and migrate data, or follow the model upgrade flow',
    ));
  }
  console.log(JSON.stringify(await post('/ontology/model/attribute/update', body), null, 2));
} else if (cmd === 'attribute-primary-key') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'attribute-primary-key <json>{className,name}')), 'attribute-primary-key');
  console.log(JSON.stringify(await post('/ontology/model/attribute/primary-key', body), null, 2));
} else if (cmd === 'attribute-delete') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'attribute-delete <json>{className,name}')), 'attribute-delete');
  console.log(JSON.stringify(await post('/ontology/model/attribute/delete', body), null, 2));
} else if (cmd === 'relationships') {
  const className = args[0];
  console.log(JSON.stringify(await get(`/ontology/model/relationships${queryString({ className })}`), null, 2));
} else if (cmd === 'relationship') {
  const relationship = requireArg(args, 0, 'relationship <relationship>');
  console.log(JSON.stringify(await get(`/ontology/model/relationship${queryString({ relationship })}`), null, 2));
} else if (cmd === 'relationship-create') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'relationship-create <json>{relationship,fromclass,toclass,desc,fromField,toField}')), 'relationship-create');
  console.log(JSON.stringify(await post('/ontology/model/relationship/create', body), null, 2));
} else if (cmd === 'relationship-update') {
  const body = requireObject(readJsonArg(requireArg(args, 0, 'relationship-update <json>{relationship,desc,fromField,toField}')), 'relationship-update');
  console.log(JSON.stringify(await post('/ontology/model/relationship/update', body), null, 2));
} else if (cmd === 'relationship-delete') {
  const relationship = requireArg(args, 0, 'relationship-delete <relationship>');
  console.log(JSON.stringify(await post('/ontology/model/relationship/delete', { relationship }), null, 2));
} else if (cmd === 'knowledge-search') {
  const body = readJsonArg(requireArg(args, 0, 'knowledge-search <json>'));
  console.log(JSON.stringify(await post('/ontology/query/knowledge/search', body), null, 2));
} else if (cmd === 'capability-map') {
  console.log(JSON.stringify(await workbenchRequest('GET', '/platform-ontology/schema'), null, 2));
} else if (cmd === 'subjects') {
  console.log(JSON.stringify(await post('/workflow/subjects', {}), null, 2));
} else if (cmd === 'roles') {
  const data = await post('/role/getRoleInfoPage', page);
  console.log(JSON.stringify(rowsOf(data).map((r) => ({ id: r.id, roleName: r.roleName, roleType: r.roleType, roleDesc: r.roleDesc })), null, 2));
} else if (cmd === 'role-save') {
  const body = readJsonArg(requireArg(args, 0, 'role-save <json>{id?,roleName,roleDesc,roleType?}'));
  if (!body.roleDesc) {
    body.roleDesc = body.roleName ? msg(`${body.roleName}（业务流程角色）`, `${body.roleName} (workflow role)`) : '';
    console.error(msg(`! 未提供 roleDesc，已补为「${body.roleDesc}」`, `! roleDesc omitted; defaulted to "${body.roleDesc}"`));
  }
  const id = await post('/role/saveOrUpdate', body);
  console.log(JSON.stringify({ roleId: id }, null, 2));
} else if (cmd === 'role-members') {
  const roleId = requireArg(args, 0, msg('role-members <roleId> [userIds逗号分隔]', 'role-members <roleId> [comma-separated userIds]'));
  if (DRY) {
    console.log(JSON.stringify({
      dryRun: true,
      note: msg('实际会先读当前成员再取并集', 'Live runs read current members first and merge as a union'),
      path: '/role/addRoleUserRlt',
      body: { roleId, userIds: args[1] ? args[1].split(',').filter(Boolean) : [] },
    }, null, 2));
  } else {
    const current = rowsOf(await post('/role/getRoleUsers', { id: roleId })).map((r) => r.userId).filter(Boolean);
    if (!args[1]) {
      console.log(JSON.stringify({ roleId, members: current }, null, 2));
    } else {
      const wanted = args[1].split(',').map((s) => s.trim()).filter(Boolean);
      const merged = [...new Set([...current, ...wanted])];
      await post('/role/addRoleUserRlt', { roleId, userIds: merged });
      console.log(JSON.stringify({ roleId, before: current, now: merged, note: msg('replace 语义，已保留原成员', 'Replace semantics; existing members preserved') }, null, 2));
    }
  }
} else if (cmd === 'role-posts') {
  const roleId = requireArg(args, 0, msg('role-posts <roleId> [postIds逗号分隔]', 'role-posts <roleId> [comma-separated postIds]'));
  if (DRY) {
    console.log(JSON.stringify({ dryRun: true, path: '/role/addRolePostRlt', body: { roleId, postIds: args[1] ? args[1].split(',').filter(Boolean) : [] } }, null, 2));
  } else {
    const current = rowsOf(await post('/role/getRolePosts', { id: roleId })).map((r) => r.postId).filter(Boolean);
    if (!args[1]) {
      console.log(JSON.stringify({ roleId, postIds: current }, null, 2));
    } else {
      const wanted = args[1].split(',').map((s) => s.trim()).filter(Boolean);
      const merged = [...new Set([...current, ...wanted])];
      await post('/role/addRolePostRlt', { roleId, postIds: merged });
      console.log(JSON.stringify({ roleId, before: current, now: merged }, null, 2));
    }
  }
} else if (cmd === 'role-posts-set') {
  const roleId = requireArg(args, 0, msg('role-posts-set <roleId> <postIds逗号分隔>', 'role-posts-set <roleId> <comma-separated postIds>'));
  const postIds = args[1] ? args[1].split(',').map((s) => s.trim()).filter(Boolean) : [];
  await post('/role/addRolePostRlt', { roleId, postIds });
  console.log(JSON.stringify({ roleId, postIds, note: msg('exact replace；不保留旧岗位', 'Exact replace; previous policies not retained') }, null, 2));
} else if (cmd === 'post-delete') {
  const id = requireArg(args, 0, 'post-delete <postId>');
  await post('/post/deleteById', { id });
  console.log(JSON.stringify({ ok: true, postId: id }, null, 2));
} else if (cmd === 'users') {
  const data = await post('/user/getUserInfoPage', page);
  console.log(JSON.stringify(rowsOf(data), null, 2));
} else if (cmd === 'user-save') {
  const body = readJsonArg(requireArg(args, 0, 'user-save <json>{id?,loginCode,userName,loginPasswd?,roles?,permissionAttributes?}'));
  if (!body.id && !body.loginPasswd) die(msg('新建用户必须提供 loginPasswd', 'New users require loginPasswd'));
  // Encrypt loginPasswd with the instance SSO RSA public key and retry once on key rotation.
  const plainPasswd = body.loginPasswd && !body.loginPasswdEncrypted ? body.loginPasswd : null;
  delete body.loginPasswdEncrypted;
  if (plainPasswd && !DRY) {
    await login();
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const publicKeyPem = await fetchSsoPublicKey(`${BASE}/sso`, { language: process.env.ONTOMATO_LANGUAGE || DEFAULT_LANGUAGE });
      const payload = { ...body, loginPasswd: encryptRsaPkcs1(plainPasswd, publicKeyPem) };
      const r = await fetch(`${BASE}/user/saveOrUpdate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify(payload),
      }).catch((e) => die(msg(
        `连不上后端 ${BASE}（${e.cause ? e.cause.code || e.cause.message : e.message}）`,
        `Cannot reach backend ${BASE} (${e.cause ? e.cause.code || e.cause.message : e.message})`,
      )));
      const text = await r.text();
      let json;
      try {
        json = JSON.parse(text);
      } catch {
        die(msg(`/user/saveOrUpdate 返回非 JSON（HTTP ${r.status}）`, `/user/saveOrUpdate returned non-JSON (HTTP ${r.status})`), text.slice(0, 500));
      }
      if (json.success === false && json.data === 'AUTH_KEY_EXPIRED' && attempt === 0) continue;
      if (json.success === false) {
        die(
          json.code
            ? msg(`/user/saveOrUpdate 失败 (${json.code})`, `/user/saveOrUpdate failed (${json.code})`)
            : msg('/user/saveOrUpdate 失败', '/user/saveOrUpdate failed'),
          json.message || json,
        );
      }
      console.log(JSON.stringify(json.data !== undefined ? json.data : json, null, 2));
      break;
    }
  } else {
    console.log(JSON.stringify(await post('/user/saveOrUpdate', body), null, 2));
  }
} else if (cmd === 'user-delete') {
  const ids = requireArg(args, 0, 'user-delete <userId1,userId2>').split(',').map((s) => s.trim()).filter(Boolean);
  await post('/user/deleteByIds', ids);
  console.log(JSON.stringify({ ok: true, userIds: ids }, null, 2));
} else if (cmd === 'user-apikey') {
  const userId = requireArg(args, 0, 'user-apikey <userId> [--regenerate]');
  const results = await post('/user/issueApiKeyBatch', {
    userIds: [userId], regenerate: args.includes('--regenerate'), name: 'workflow-admin',
  });
  // A dry run has already printed the request and has no results.
  if (!DRY) {
    const [result] = results;
    console.log(JSON.stringify(result.issued
      ? { userId, issued: true, apiKey: result.apiKey, note: msg('明文只返回一次', 'Plaintext is returned only once') }
      : { userId, issued: false, note: msg('该成员已有 API Key，未签发；需要换 Key 时加 --regenerate（会吊销其已有的全部 Key）', 'The member already has an API Key, so none was issued; pass --regenerate to revoke all of their keys and issue a new one') },
    null, 2));
  }
} else if (cmd === 'business-config') {
  console.log(JSON.stringify(await get('/businessConfig/getConfig'), null, 2));
} else if (cmd === 'datasource-multi') {
  const body = readJsonArg(requireArg(args, 0, 'datasource-multi <json>{dataSources,classes,relationships}'));
  await post('/businessConfig/useMultiDataSource', body);
  console.log(JSON.stringify({ ok: true, note: msg('multiSource 已保存；新查询会使用最新配置', 'multiSource saved; subsequent queries use the new configuration') }, null, 2));
} else if (cmd === 'praxis-multisource-save') {
  const definition = praxisMultiSourceDefinition(readJsonArg(requireArg(args, 0, msg('praxis-multisource-save <json> 或 reference 示例', 'praxis-multisource-save <json>'))));
  await post('/businessConfig/useMultiDataSource', definition);
  console.log(JSON.stringify({
    ok: true,
    businessClasses: definition.classes.filter((route) => route.sourceId === 'business').map((route) => route.forOntoMap),
    ledgerClasses: definition.classes.filter((route) => route.sourceId === 'ledger').map((route) => route.forOntoMap),
    note: msg('multiSource 已保存；新查询会使用最新配置', 'multiSource saved; subsequent queries use the new configuration'),
  }, null, 2));
} else if (cmd === 'praxis-multisource-check') {
  const config = await get('/businessConfig/getConfig');
  const schema = await get('/admin/getSchema');
  const definition = config?.multiDataSource;
  const checks = [];
  const sources = new Map((definition?.dataSources || []).map((source) => [source.id, source]));
  const routes = new Map((definition?.classes || []).map((route) => [route.forOntoMap.replace(/^\/+/, ''), route.sourceId]));
  checks.push({ check: 'dataAdapter=multi', ok: config?.dataAdapter === 'multi', value: config?.dataAdapter });
  checks.push({
    check: 'business source',
    ok: sources.has('business')
      && sources.get('business')?.readOnly !== true
      && sources.get('business')?.adapterType
      && sources.get('business')?.adapterType !== 'multi',
    value: sources.get('business')?.label,
  });
  checks.push({
    check: 'ledger source readOnly',
    ok: sources.has('ledger')
      && sources.get('ledger')?.readOnly === true
      && sources.get('ledger')?.adapterType
      && sources.get('ledger')?.adapterType !== 'multi',
    value: sources.get('ledger')?.label,
  });
  const missingLedger = PRAXIS_LEDGER_CLASSES.filter((className) => routes.get(className) !== 'ledger');
  checks.push({ check: 'Praxis ledger routes', ok: missingLedger.length === 0, value: { missing: missingLedger } });
  const classNames = new Set(schema?.classList || []);
  const missingClasses = PRAXIS_LEDGER_CLASSES.filter((className) => !classNames.has(className));
  checks.push({ check: 'Praxis ontology classes', ok: missingClasses.length === 0, value: { missing: missingClasses } });
  const relationships = new Set(Object.keys(schema?.relationshipDefs || {}));
  const missingRelationships = PRAXIS_LEDGER_RELATIONSHIPS.filter((name) => !relationships.has(name));
  checks.push({
    check: 'Praxis ontology relationships',
    ok: missingRelationships.length === 0,
    value: { missing: missingRelationships },
  });
  const ok = checks.every((check) => check.ok);
  console.log(JSON.stringify({
    ok,
    expected: {
      ledgerClasses: PRAXIS_LEDGER_CLASSES.length,
      ledgerRelationships: PRAXIS_LEDGER_RELATIONSHIPS.length,
    },
    checks,
  }, null, 2));
  if (!ok) process.exitCode = 2;
} else if (cmd === 'org-tree') {
  console.log(JSON.stringify(await get('/organization/snapshot'), null, 2));
} else if (cmd === 'org-unit-save') {
  const body = readJsonArg(requireArg(args, 0, 'org-unit-save <json>{id?,parentId?,name,code?,description?,sort?}'));
  const id = await post('/organization/unit/save', body);
  console.log(JSON.stringify({ orgId: id, note: msg('每个域只允许一个根；code 缺省时由平台生成 org-<uuid>', 'Each domain allows one root unit; omitted code defaults to org-<uuid>') }, null, 2));
} else if (cmd === 'org-unit-delete') {
  const id = requireArg(args, 0, 'org-unit-delete <orgId>');
  await post('/organization/unit/delete', { id });
  console.log(JSON.stringify({ ok: true, orgId: id }, null, 2));
} else if (cmd === 'member-save') {
  const userId = requireArg(args, 0, 'member-save <userId> <orgId>');
  const orgId = requireArg(args, 1, 'member-save <userId> <orgId>');
  await post('/organization/membership/save', { userId, orgId });
  console.log(JSON.stringify({ ok: true, userId, orgId }, null, 2));
} else if (cmd === 'member-remove') {
  const userId = requireArg(args, 0, 'member-remove <userId> <orgId>');
  const orgId = requireArg(args, 1, 'member-remove <userId> <orgId>');
  await post('/organization/membership/remove', { userId, orgId });
  console.log(JSON.stringify({ ok: true, userId, orgId }, null, 2));
} else if (cmd === 'member-lock') {
  const userId = requireArg(args, 0, 'member-lock <userId> <orgId> true|false');
  const orgId = requireArg(args, 1, 'member-lock <userId> <orgId> true|false');
  const locked = args[2] === 'true';
  await post('/organization/membership/lock', { userId, orgId, locked });
  console.log(JSON.stringify({ ok: true, userId, orgId, locked }, null, 2));
} else if (cmd === 'position-save') {
  const body = readJsonArg(requireArg(args, 0, 'position-save <json>{id?,orgId,name,description?,assigneeIds:[]}'));
  if (!Array.isArray(body.assigneeIds)) die(msg('position-save 必须提供 assigneeIds 数组（空数组表示清空）', 'position-save requires an assigneeIds array (use [] to clear)'));
  const id = await post('/organization/position/state/save', body);
  console.log(JSON.stringify({ positionId: id }, null, 2));
} else if (cmd === 'position-delete') {
  const id = requireArg(args, 0, 'position-delete <positionId>');
  await post('/organization/position/delete', { id });
  console.log(JSON.stringify({ ok: true, positionId: id }, null, 2));
} else if (cmd === 'grant-save') {
  const body = readJsonArg(requireArg(args, 0, 'grant-save <json>{original?,recipient:{grantType,sourceId},roleIds:[],scopes:[]}'));
  await post('/organization/grant/save', body);
  console.log(JSON.stringify({ ok: true, note: msg('grantType: organization|subtree|position；scopeType 另见 SKILL.md', 'grantType: organization|subtree|position; see SKILL.md for scopeType') }, null, 2));
} else if (cmd === 'grant-delete') {
  const body = readJsonArg(requireArg(args, 0, 'grant-delete <json>{grantType,sourceId}'));
  await post('/organization/grant/delete', body);
  console.log(JSON.stringify({ ok: true }, null, 2));
} else if (cmd === 'posts') {
  const data = await post('/post/getPostInfoPage', page);
  console.log(JSON.stringify(rowsOf(data), null, 2));
} else if (cmd === 'post-save') {
  const body = readJsonArg(requireArg(args, 0, 'post-save <json>{id?,postName,postType,fullData,postDesc,sort,parentId}'));
  const id = await post('/post/saveOrUpdate', body);
  console.log(JSON.stringify({ postId: id }, null, 2));
} else if (cmd === 'management-catalog') {
  console.log(JSON.stringify(await get('/platform/governance/policy-configuration/management-catalog'), null, 2));
} else if (cmd === 'post-management') {
  const policyId = requireArg(args, 0, msg('post-management <policyId> [operationIds逗号分隔]', 'post-management <policyId> [comma-separated operationIds]'));
  if (args[1] === undefined) {
    console.log(JSON.stringify(await post('/platform/governance/policy-configuration/management', { policyId }), null, 2));
  } else {
    const operationIds = args[1].split(',').map((s) => s.trim()).filter(Boolean);
    await post('/platform/governance/policy-configuration/management/replace', { policyId, operationIds });
    console.log(JSON.stringify({ ok: true, policyId, operationIds }, null, 2));
  }
} else if (cmd === 'post-objects') {
  const policyId = requireArg(args, 0, 'post-objects <policyId>');
  console.log(JSON.stringify(await post('/platform/governance/policy-configuration/objects', { policyId }), null, 2));
} else if (cmd === 'post-data') {
  const postId = requireArg(args, 0, 'post-data <postId>');
  console.log(JSON.stringify(await post('/platform/governance/policy-configuration/data', { policyId: postId }), null, 2));
} else if (cmd === 'data-permission-save') {
  const body = readJsonArg(requireArg(args, 0, 'data-permission-save <json>{id?,postId,dataType,className,permission}'));
  const id = await post('/platform/governance/policy-configuration/data/save', body);
  console.log(JSON.stringify({ id }, null, 2));
} else if (cmd === 'data-permission-delete') {
  const id = requireArg(args, 0, 'data-permission-delete <id>');
  await post('/platform/governance/policy-configuration/data/delete', { id });
  console.log(JSON.stringify({ ok: true, id }, null, 2));
} else if (cmd === 'metric-list') {
  const body = { status: args[0] || null, className: args[1] || null };
  console.log(JSON.stringify(await post('/metricView/queryList', body), null, 2));
} else if (cmd === 'metric-get') {
  const id = requireArg(args, 0, 'metric-get <metricId>');
  console.log(JSON.stringify(await post('/metricView/queryById', { id }), null, 2));
} else if (cmd === 'metric-save') {
  const body = readJsonArg(requireArg(args, 0, 'metric-save <json|@json>'));
  console.log(JSON.stringify(await post('/metricView/save', body), null, 2));
} else if (cmd === 'metric-set-status') {
  const usage = 'metric-set-status <metricId> <status> [--access domain|policy:<policyId>]';
  const accessIndex = args.indexOf('--access');
  const extra = {};
  if (accessIndex >= 0) extra.publicationAccess = metricPublicationAccess(requireArg(args.splice(accessIndex, 2), 1, usage));
  await setStatus('metricView', requireArg(args, 0, usage), requireArg(args, 1, usage), extra);
} else if (cmd === 'metric-delete') {
  const id = requireArg(args, 0, 'metric-delete <metricId>');
  console.log(JSON.stringify(await post('/metricView/delete', { id }), null, 2));
} else if (cmd === 'function-list') {
  const body = { operation: args[0] || null, className: args[1] || null };
  console.log(JSON.stringify(await post('/function/queryList', body), null, 2));
} else if (cmd === 'function-get') {
  const id = requireArg(args, 0, 'function-get <functionId>');
  console.log(JSON.stringify(await post('/function/queryById', { id }), null, 2));
} else if (cmd === 'function-save') {
  const body = readJsonArg(requireArg(args, 0, 'function-save <json|@json>'));
  console.log(JSON.stringify(await post('/function/save', body), null, 2));
} else if (cmd === 'function-delete') {
  const id = requireArg(args, 0, 'function-delete <functionId>');
  console.log(JSON.stringify(await post('/function/delete', { id }), null, 2));
} else if (cmd === 'skills') {
  console.log(JSON.stringify(await workbenchRequest('GET', '/skills'), null, 2));
} else if (cmd === 'skill-files') {
  const id = requireArg(args, 0, 'skill-files <skillId>');
  console.log(JSON.stringify(await workbenchRequest('GET', `/skills/${encodeURIComponent(id)}/files`), null, 2));
} else if (cmd === 'skill-import') {
  const file = requireArg(args, 0, 'skill-import <file.zip> [--overwrite]');
  console.log(JSON.stringify(await workbenchUpload(file, args.includes('--overwrite')), null, 2));
} else if (cmd === 'skill-export') {
  const id = requireArg(args, 0, 'skill-export <skillId> <output.zip>');
  const output = requireArg(args, 1, 'skill-export <skillId> <output.zip>');
  console.log(JSON.stringify(await workbenchDownload(`/skills/${encodeURIComponent(id)}/export`, output), null, 2));
} else if (cmd === 'skill-delete') {
  const id = requireArg(args, 0, 'skill-delete <skillId>');
  console.log(JSON.stringify(await workbenchRequest('DELETE', `/skills/${encodeURIComponent(id)}`), null, 2));
} else if (cmd === 'actions') {
  const data = await post('/action/queryList', { status: args[0] || null });
  console.log(JSON.stringify(rowsOf(data).map((a) => ({ id: a.id, name: a.name, status: a.status, trialStatus: a.trialStatus, approvalMode: a.approvalMode, operation: a.function && a.function.operation })), null, 2));
} else if (cmd === 'action-get') {
  console.log(JSON.stringify(await post('/action/queryById', { id: requireArg(args, 0, 'action-get <actionId>') }), null, 2));
} else if (cmd === 'action-save') {
  await saveActions(requireArg(args, 0, 'action-save <json|@json>'));
} else if (cmd === 'action-trial') {
  await trialAction(requireArg(args, 0, 'action-trial <actionId> [<json|@json>]'), args[1]);
} else if (cmd === 'action-reexplain') {
  const body = readJsonArg(requireArg(args, 0, 'action-reexplain <json>{ids:[...]}'));
  console.log(JSON.stringify(await post('/action/re-explain', { ...body, missingOnly: body.missingOnly ?? false }), null, 2));
} else if (cmd === 'action-publish') {
  await setStatus('action', requireArg(args, 0, 'action-publish <actionId>'), 'PUBLISHED');
} else if (cmd === 'action-retire') {
  await setStatus('action', requireArg(args, 0, 'action-retire <actionId>'), 'UNUSED');
} else if (cmd === 'wf-save') {
  const body = readJsonArg(requireArg(args, 0, 'wf-save <json>{name,definition,steps,runClassName,runContract,temporary,caseFormSchema}'));
  const data = await post('/workflow/save', body);
  console.log(JSON.stringify({ id: data.id, name: data.name, status: data.status, version: data.version }, null, 2));
} else if (cmd === 'wf-query') {
  console.log(JSON.stringify(await post('/workflow/query', args[0] ? { id: args[0] } : {}), null, 2));
} else if (cmd === 'wf-activate') {
  const data = await post('/workflow/activate', { id: requireArg(args, 0, 'wf-activate <workflowId>') });
  console.log(JSON.stringify({ id: data.id, status: data.status, version: data.version, activationNotes: data.activationNotes }, null, 2));
} else if (cmd === 'wf-deactivate') {
  const data = await post('/workflow/deactivate', { id: requireArg(args, 0, 'wf-deactivate <workflowId>') });
  console.log(JSON.stringify({ id: data.id, status: data.status, version: data.version }, null, 2));
} else if (cmd === 'wf-delete') {
  await post('/workflow/delete', { id: requireArg(args, 0, 'wf-delete <workflowId>') });
  console.log(JSON.stringify({ ok: true }));
} else if (cmd === 'wf-grants') {
  console.log(JSON.stringify(await post('/workflow/grants', {}), null, 2));
} else if (cmd === 'wf-access') {
  console.log(JSON.stringify(await post('/workflow/platform-access', {}), null, 2));
} else if (cmd === 'trigger-create') {
  const body = readJsonArg(requireArg(args, 0, 'trigger-create <json> [--publish]'));
  console.log(JSON.stringify(await triggerRequest('POST', '?enabled=' + args.includes('--publish'), body,
    { 'Idempotency-Key': crypto.randomUUID() }), null, 2));
} else if (cmd === 'trigger-list' || cmd === 'trigger-targets') {
  const path = cmd === 'trigger-targets' ? '/targets' : args[0] ? '?status=' + encodeURIComponent(args[0]) : '';
  console.log(JSON.stringify(await triggerRequest('GET', path), null, 2));
} else if (['trigger-get', 'trigger-update', 'trigger-status', 'trigger-run', 'trigger-history', 'trigger-delete'].includes(cmd)) {
  const path = '/' + encodeURIComponent(requireArg(args, 0, cmd + ' <id>'));
  let result;
  switch (cmd) {
    case 'trigger-get':
      result = await triggerRequest('GET', path);
      break;
    case 'trigger-update':
      result = await triggerRequest('PUT', path, readJsonArg(requireArg(args, 1, 'trigger-update <id> <json with revision>')));
      break;
    case 'trigger-status':
      result = await triggerRequest('PUT', path + '/status', {
        status: requireArg(args, 1, 'trigger-status <id> <status> <revision>'),
        revision: Number(requireArg(args, 2, 'trigger-status <id> <status> <revision>')),
      });
      break;
    case 'trigger-run':
      result = await triggerRequest('POST', path + '/runs', undefined, { 'Idempotency-Key': crypto.randomUUID() });
      break;
    case 'trigger-history':
      result = await triggerRequest('GET', path + '/runs' + (args[1] ? '/' + encodeURIComponent(args[1]) : ''));
      break;
    case 'trigger-delete':
      result = await triggerRequest('DELETE', path, undefined, {
        'If-Match': '"' + requireArg(args, 1, 'trigger-delete <id> <revision>') + '"',
      });
      break;
  }
  console.log(JSON.stringify(result, null, 2));
} else if (cmd === 'verify') {
  const workflowId = requireArg(args, 0, 'verify <workflowId>');
  const [workflow, subjects, roles, publishedMetrics] = await Promise.all([
    post('/workflow/query', { id: workflowId, status: 'ACTIVE' }),
    post('/workflow/subjects', {}),
    post('/role/getRoleInfoPage', page),
    post('/metricView/queryList', { status: 'PUBLISHED' }),
  ]);
  const roleIdsByCode = new Map();
  for (const role of rowsOf(roles)) {
    const code = String(role.roleName || '').toUpperCase();
    if (!code || !role.id) continue;
    if (!roleIdsByCode.has(code)) roleIdsByCode.set(code, new Set());
    roleIdsByCode.get(code).add(role.id);
  }
  const subjectRoleIds = new Set((subjects || []).flatMap((s) => s.roleIds || []));
  const checks = [];
  checks.push({ check: 'status=ACTIVE', ok: workflow?.status === 'ACTIVE', value: workflow?.status });
  checks.push({ check: 'version>=1', ok: Number(workflow?.version) >= 1, value: workflow?.version });
  checks.push({ check: 'runContract or temporary declared', ok: Boolean(workflow?.runContract) || workflow?.temporary === true, value: workflow?.runContract || workflow?.temporary });
  const definition = workflow?.definition;
  checks.push({ check: 'definition present', ok: Boolean(definition), value: definition ? 'ontomato.workflow.v2' : 'missing' });
  if (definition) {
    const nodes = Array.isArray(definition.nodes) ? definition.nodes : [];
    const transitions = Array.isArray(definition.transitions) ? definition.transitions : [];
    const nodeIds = nodes.map((node) => String(node?.id || ''));
    const nodeIdSet = new Set(nodeIds.filter(Boolean));
    checks.push({ check: 'definition schema', ok: definition.schema === 'ontomato.workflow.v2', value: definition.schema });
    checks.push({ check: 'definition nodes', ok: nodes.length > 0, value: nodes.length });
    checks.push({ check: 'definition node IDs unique', ok: nodeIdSet.size === nodeIds.length && nodeIds.every(Boolean), value: nodeIds });
    checks.push({ check: 'definition startNode', ok: nodeIdSet.has(String(definition.startNode || '')), value: definition.startNode });
    const brokenTransitions = transitions.filter((transition) =>
      !nodeIdSet.has(String(transition?.from || '')) || !nodeIdSet.has(String(transition?.to || '')));
    checks.push({ check: 'definition transition endpoints', ok: brokenTransitions.length === 0, value: brokenTransitions });
    const completion = (value) => ['singleImmediate', 'all', 'any', 'manual'].includes(value)
      || (value && typeof value === 'object'
        && ((value.kind === 'quorum' && Number(value.count) > 0)
          || (value.kind === 'percentage' && Number(value.percent) > 0 && Number(value.percent) <= 100)));
    for (const node of nodes) {
      const id = String(node?.id || '<missing>');
      checks.push({ check: `node ${id} capability`, ok: typeof node?.capability === 'string' && node.capability.length > 0, value: node?.capability });
      checks.push({ check: `node ${id} performer`, ok: ['human', 'service', 'agent'].includes(node?.performer), value: node?.performer });
      checks.push({ check: `node ${id} completionPolicy`, ok: completion(node?.completionPolicy), value: node?.completionPolicy });
      if (node?.performer === 'human') {
        checks.push({ check: `node ${id} actor`, ok: Boolean(node?.actor), value: node?.actor || 'missing' });
        checks.push({ check: `node ${id} executionIdentity`, ok: node?.executionIdentity === 'actor', value: node?.executionIdentity });
      }
      if (node?.performer === 'service') {
        checks.push({ check: `node ${id} actor`, ok: !node?.actor, value: node?.actor || null });
      }
      if (node?.performer === 'agent') {
        checks.push({ check: `node ${id} agent config`, ok: Boolean(node?.agent?.id && node?.agent?.instruction), value: node?.agent || 'missing' });
        if (node?.executionIdentity === 'actor') {
          checks.push({ check: `node ${id} actor proxy`, ok: Boolean(node?.actor), value: node?.actor || 'missing' });
        }
      }
      if (node?.actor) {
        const expansion = node.actor.expansion?.kind;
        const multiplicity = node.actor.multiplicity;
        const dispatch = node.actor.dispatch;
        const eligible = node.actor.eligible?.kind;
        const selector = node.actor.selector?.kind;
        checks.push({ check: `node ${id} actor expansion`, ok: ['none', 'actors', 'items', 'outcomes'].includes(expansion), value: expansion });
        checks.push({ check: `node ${id} actor multiplicity`, ok: ['single', 'perUnit'].includes(multiplicity), value: multiplicity });
        checks.push({ check: `node ${id} actor dispatch`, ok: ['assign', 'preset', 'claim'].includes(dispatch), value: dispatch });
        checks.push({ check: `node ${id} actor timing`, ok: ['onRunCreate', 'onEnter', 'onClaim'].includes(node.actor.timing), value: node.actor.timing });
        checks.push({
          check: `node ${id} actor expansion/multiplicity`,
          ok: !(expansion === 'none' && multiplicity === 'perUnit') && !(expansion !== 'none' && multiplicity === 'single'),
          value: { expansion, multiplicity },
        });
        checks.push({ check: `node ${id} actors assign`, ok: expansion !== 'actors' || dispatch === 'assign', value: dispatch });
        checks.push({ check: `node ${id} itemOwner expansion`, ok: eligible !== 'itemOwner' || expansion === 'items', value: { eligible, expansion } });
        checks.push({ check: `node ${id} outcomeOwner expansion`, ok: eligible !== 'outcomeOwner' || expansion === 'outcomes', value: { eligible, expansion } });
        checks.push({ check: `node ${id} selector dispatch`, ok: !['rule', 'agent'].includes(selector) || dispatch === 'assign', value: { selector, dispatch } });
        if (expansion === 'outcomes') {
          checks.push({
            check: `node ${id} outcome sourceNode`,
            ok: nodeIdSet.has(String(node.actor.expansion.sourceNode || '')),
            value: node.actor.expansion.sourceNode,
          });
        }
      }
    }
    checks.push({
      check: 'steps grant projection',
      ok: Array.isArray(workflow?.steps) && workflow.steps.length > 0,
      value: Array.isArray(workflow?.steps) ? workflow.steps.length : 0,
    });
  }
  if (workflow?.runContract) {
    // activationNotes on Workflow is response-only on wf-activate (never persisted on /workflow/query),
    // so verify checks the actual published MetricViews generated for this active version instead.
    const wfVersion = Number(workflow?.version);
    const generated = rowsOf(publishedMetrics).filter(
      (m) => m?.workflowSource?.workflowId === workflowId && Number(m?.workflowSource?.version) === wfVersion
    );
    const pendingMetric = generated.find((m) => m?.workflowSource?.purpose === 'pending');
    const detailMetric = generated.find((m) => m?.workflowSource?.purpose === 'detail');
    checks.push({
      check: 'workflow pending MetricView generated',
      ok: Boolean(pendingMetric),
      value: pendingMetric ? pendingMetric.id : 'missing (inspect wf-activate activationNotes and ensure domain embedding model is configured)',
    });
    checks.push({
      check: 'workflow detail MetricView generated',
      ok: Boolean(detailMetric),
      value: detailMetric ? detailMetric.id : 'missing (inspect wf-activate activationNotes and ensure domain embedding model is configured)',
    });
  }
  for (const step of workflow?.steps || []) {
    const code = String(step.roleCode || '').toUpperCase();
    const roleIds = roleIdsByCode.get(code) || new Set();
    const members = [...subjectRoleIds].filter((id) => roleIds.has(id)).length;
    checks.push({ check: `step ${step.stepNo} role ${step.roleCode} has members`, ok: Boolean(code) && members > 0, value: members });
    checks.push({ check: `step ${step.stepNo} actionId`, ok: Boolean(step.actionId), value: step.actionId });
    const invocation = step.invocationMode || 'manual';
    checks.push({
      check: `step ${step.stepNo} invocationMode`,
      ok: invocation === 'manual',
      value: invocation === 'automatic' ? 'automatic is reserved and not implemented yet' : invocation,
    });
    const policy = step.actorPolicy || { mode: 'none' };
    const policyMode = policy.mode || 'none';
    checks.push({ check: `step ${step.stepNo} actorPolicy mode`, ok: ['none', 'rule', 'agent'].includes(policyMode), value: policyMode });
    if (policyMode === 'rule') {
      checks.push({
        check: `step ${step.stepNo} rule MetricView`,
        ok: Boolean(policy.metricViewId && policy.metricRevision),
        value: { metricViewId: policy.metricViewId, metricRevision: policy.metricRevision },
      });
    }
    if (policyMode === 'agent') {
      checks.push({ check: `step ${step.stepNo} agentId`, ok: Boolean(policy.agentId), value: policy.agentId });
      checks.push({
        check: `step ${step.stepNo} agent executionPrincipalId`,
        ok: Boolean(String(policy.executionPrincipalId || '').trim()),
        value: policy.executionPrincipalId || 'missing (agent routing requires an enabled domain member as executionPrincipalId)',
      });
    }
  }
  console.log(JSON.stringify({ workflowId, hasDraft: workflow?.hasDraft ?? false, ok: checks.every((c) => c.ok), checks }, null, 2));
} else {
  console.log(msg(`OntoPlato 流程管理员客户端

认证（三选一，无默认账号）：
  OA_CODE / OA_PASS / OA_DOMAIN   用户名+密码
  ONTOMATO_TK / OA_TOKEN          平台 token
  ONTOMATO_API_KEY / OA_API_KEY   OntoPlato API Key
  优先级：--token > --api-key > 用户名+密码；也可用 --user/--password/--domain。

环境变量：ONTOMATO_ONTOLOGY_URL 或 OA_BASE / OA_AUTH；PRAXIS_BASE 可覆盖产品 Praxis 入口；
          ONTOMATO_WORKBENCH_URL 可覆盖平台 /api 入口
写命令都支持 --dry-run（纯本地，不登录、不访问服务端、不落库）。

身份与环境
  login [--token <tk> | --api-key <key> | <code> <pass> [domainId]]
                                   验证当前认证
  me                               当前账号（简要）
  me-full                          当前账号完整信息（含 API/菜单权限）
  ping                             workflow 接口是否可达
  domains / domain-create <json>   域列表 / 建域（superAdmin）
  domain-praxis-check [domainId]   核对域 ledger 是否已自动开通

主体与组织
  subjects                         域内主体及有效角色
  users                            用户分页
  user-save <json>                 新建/修改用户（新建必须有 loginPasswd）
  user-delete <id1,id2>            删除用户
  user-apikey <userId> [--regenerate]
                                   为没有 Key 的成员签发 API Key（明文只返回一次）；--regenerate 先吊销其全部 Key 再签发
  business-config                  当前业务配置
  datasource-multi <json>          配置 multiSource（业务 + 账本）
  praxis-multisource-save <json>   用 business/ledger 双源模板保存 multiSource
  praxis-multisource-check         核对双源、13 个 Praxis ledger 视图与 21 条本体关系
  org-tree                         组织快照（单位/岗位/成员/授权）
  org-unit-save <json>             建/改组织单位
  org-unit-delete <id>             删组织单位
  member-save <userId> <orgId>     加成员
  member-remove <userId> <orgId>   移除成员
  member-lock <userId> <orgId> <true|false>
  position-save <json>             岗位（assigneeIds 必填）
  position-delete <id>
  grant-save <json>                组织授权（recipient + roleIds + scopes）
  grant-delete <json>              {grantType,sourceId}

角色与权限
  roles / role-save <json>         角色列表 / 新建或改名
  role-members <roleId> [ids]      看/合并角色成员
  role-posts <roleId> [postIds]    看/合并角色岗位
  role-posts-set <roleId> <postIds> 精确替换角色岗位（不保留旧值）
  posts / post-save <json>         岗位列表 / 新建或改名
  post-delete <id>                 删除岗位
  management-catalog              查看属主登记的管理操作
  post-management <policyId> [operationIds] 查看/替换策略管理操作
  post-objects <policyId>         查看策略的具体入口和对象授权
  post-data <postId>               看岗位数据权限
  data-permission-save <json>      建/改数据权限（dataType 1 行 / 2 字段）
  data-permission-delete <id>      删数据权限

概念组件
  schema-overview                  本体对象与关系统计
  capability-map                   平台概念能力图谱
  object-types / object-type <class> / object-type-create|update|delete
  attributes [class] / attribute-create|update|delete|primary-key
  relationships [class] / relationship <name> / relationship-create|update|delete
  knowledge-search <json>          查业务知识
  metric-list|get|save|delete
  metric-set-status <id> <status> [--access domain|policy:<policyId>]
                                   改指标视图状态；首次发布（PUBLISHED）须带 --access，受众由用户决定
  function-list|get|save|delete
  skills / skill-files <id>        技能目录 / 包内文件
  skill-import <zip> [--overwrite] / skill-export <id> <zip> / skill-delete <id>

能力与流程
  actions [status]                 动作列表
  action-get <id>                  动作详情
  action-save <json|@json>         保存动作草稿（新建省略 id，由服务端返回）
  action-trial <id> [json|@json]   沙箱试跑已保存动作（唯一试跑入口，POST /action/trial）
  action-reexplain <json>          刷新动作解释
  action-publish <id>              解读就绪且当前版本试跑通过后置为 PUBLISHED（setStatus）
  action-retire <id>               把动作置为 UNUSED（退休，不删）（setStatus）
  wf-save <json>                   存流程草稿（definition 为 v2 运行图，steps 为授权投影）
  wf-query [id]                    查流程
  wf-activate <id>                 激活：冻结版本 + 落授权
  wf-deactivate <id>               失效：回收该版本授权
  wf-delete <id>                   删除草稿/已失效流程
  wf-grants / wf-access            生效授权 / 角色平台操作
  trigger-create <json> [--publish] / trigger-update <id> <json with revision>
  trigger-list [status] / trigger-get <id> / trigger-targets
  trigger-status <id> <status> <revision> / trigger-delete <id> <revision>
  trigger-run <id> / trigger-history <id> [runId]
  verify <workflowId>              检查激活状态、授权、每步角色成员、runContract
`, `OntoPlato Workflow Admin Client

Authentication (choose one; no default account):
  OA_CODE / OA_PASS / OA_DOMAIN   Username + password
  ONTOMATO_TK / OA_TOKEN          Platform token
  ONTOMATO_API_KEY / OA_API_KEY   OntoPlato API Key
  Precedence: --token > --api-key > username+password; flags --user/--password/--domain also supported.

Environment: ONTOMATO_ONTOLOGY_URL or OA_BASE / OA_AUTH; PRAXIS_BASE overrides the Praxis API base;
             ONTOMATO_WORKBENCH_URL overrides the platform /api base.
Write commands support --dry-run (local only; no login, network call, or persistence).

Identity & Environment
  login [--token <tk> | --api-key <key> | <code> <pass> [domainId]]
                                   Verify current authentication
  me                               Current user summary
  me-full                          Full current user info (including permissions)
  ping                             Check workflow endpoint reachability
  domains / domain-create <json>   List domains / create domain (superAdmin)
  domain-praxis-check [domainId]   Verify domain Praxis ledger readiness

Subjects & Organization
  subjects                         Domain subjects and effective roles
  users                            List users (paged)
  user-save <json>                 Create/update user (new user requires loginPasswd)
  user-delete <id1,id2>            Delete users
  user-apikey <userId> [--regenerate]
                                   Issue an API Key to a member without one (shown once); --regenerate revokes all of their keys first
  business-config                  Read current business configuration
  datasource-multi <json>          Configure multiSource (business + ledger)
  praxis-multisource-save <json>   Save multiSource using the business/ledger template
  praxis-multisource-check         Verify multiSource and all 13 Praxis ledger views/classes + 21 relations
  org-tree                         Organization snapshot (units/positions/members/grants)
  org-unit-save <json>             Create/update org unit
  org-unit-delete <id>             Delete org unit
  member-save <userId> <orgId>     Add org member
  member-remove <userId> <orgId>   Remove org member
  member-lock <userId> <orgId> <true|false>
  position-save <json>             Save position (assigneeIds required)
  position-delete <id>
  grant-save <json>                Save org grant (recipient + roleIds + scopes)
  grant-delete <json>              {grantType,sourceId}

Roles & Policies
  roles / role-save <json>         List roles / create or rename role
  role-members <roleId> [ids]      Read/merge role members
  role-posts <roleId> [postIds]    Read/merge role policies
  role-posts-set <roleId> <postIds> Exact replace of role policies
  posts / post-save <json>         List policies / create or rename policy
  post-delete <id>                 Delete policy
  management-catalog              List owner-registered management operations
  post-management <policyId> [operationIds] Read/replace management operations on a policy
  post-objects <policyId>         List entry and object grants on a policy
  post-data <postId>               List business data permissions on a policy
  data-permission-save <json>      Create/update data permission (dataType 1=row, 2=field)
  data-permission-delete <id>      Delete data permission

Conceptual Components
  schema-overview                  Ontology object and relationship summary
  capability-map                   Platform capability map
  object-types / object-type <class> / object-type-create|update|delete
  attributes [class] / attribute-create|update|delete|primary-key
  relationships [class] / relationship <name> / relationship-create|update|delete
  knowledge-search <json>          Search business knowledge
  metric-list|get|save|delete
  metric-set-status <id> <status> [--access domain|policy:<policyId>]
                                   Change MetricView status; first publication (PUBLISHED) requires --access, chosen by the user
  function-list|get|save|delete
  skills / skill-files <id>        Skill catalog / files in a skill package
  skill-import <zip> [--overwrite] / skill-export <id> <zip> / skill-delete <id>

Capabilities & Workflows
  actions [status]                 List Actions
  action-get <id>                  Inspect Action detail
  action-save <json|@json>         Save Action draft (omit id on create)
  action-trial <id> [json|@json]   Run sandbox trial on saved Action (POST /action/trial)
  action-reexplain <json>          Refresh Action code explanation
  action-publish <id>              Publish Action once explained and trial-passed (setStatus)
  action-retire <id>               Retire Action to UNUSED without deleting (setStatus)
  wf-save <json>                   Save draft (definition=v2 runtime graph, steps=grant projection)
  wf-query [id]                    Query workflows
  wf-activate <id>                 Activate: freeze version + apply grants
  wf-deactivate <id>               Deactivate: revoke grants for that version
  wf-delete <id>                   Delete draft/deactivated workflow
  wf-grants / wf-access            Active grants / role platform operations
  trigger-create <json> [--publish] / trigger-update <id> <json with revision>
  trigger-list [status] / trigger-get <id> / trigger-targets
  trigger-status <id> <status> <revision> / trigger-delete <id> <revision>
  trigger-run <id> / trigger-history <id> [runId]
  verify <workflowId>              Check activation, grants, role members per step, and runContract
`));
}

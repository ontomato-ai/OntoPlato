#!/usr/bin/env node
/**
 * OntoPlato workflow administrator client.
 *
 * Manages Workflow v2 / Case definitions, Praxis multiSource ledger config,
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
} else if (cmd === 'subjects') {
  const res = await post('/platform/governance/members', {});
  console.log(JSON.stringify(res?.members || [], null, 2));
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
  const [workflow, subjectsRes, roles, publishedMetrics] = await Promise.all([
    post('/workflow/query', { id: workflowId, status: 'ACTIVE' }),
    post('/platform/governance/members', {}),
    post('/role/getRoleInfoPage', page),
    post('/metricView/queryList', { status: 'PUBLISHED' }),
  ]);
  const subjects = subjectsRes?.members || [];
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
      if (node?.timeout !== undefined) {
        const afterSeconds = Number(node?.timeout?.afterSeconds);
        checks.push({ check: `node ${id} timeout performer`, ok: node?.performer === 'human', value: node?.performer });
        checks.push({
          check: `node ${id} timeout afterSeconds`,
          ok: Number.isFinite(afterSeconds) && afterSeconds > 0 && afterSeconds <= 365 * 24 * 60 * 60,
          value: node?.timeout?.afterSeconds,
        });
        checks.push({ check: `node ${id} timeout wait conflict`, ok: !node?.wait, value: node?.wait || null });
        const hasTimedOutTransition = transitions.some((transition) =>
          String(transition?.from || '') === id && String(transition?.outcome || '') === 'timed_out');
        checks.push({
          check: `node ${id} timed_out transition`,
          ok: hasTimedOutTransition,
          value: hasTimedOutTransition,
        });
      }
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

环境变量：ONTOMATO_ONTOLOGY_URL 或 OA_BASE / OA_AUTH；PRAXIS_BASE 可覆盖产品 Praxis 入口
写命令都支持 --dry-run（纯本地，不登录、不访问服务端、不落库）。

身份与环境
  login [--token <tk> | --api-key <key> | <code> <pass> [domainId]]
                                   验证当前认证
  me                               当前账号（简要）
  me-full                          当前账号完整信息（含 API/菜单权限）
  ping                             workflow 接口是否可达
  domains / domain-create <json>   域列表 / 建域（superAdmin）
  domain-praxis-check [domainId]   核对域 ledger 是否已自动开通
  subjects                         域内主体及有效角色（核对步骤角色成员）

Praxis 双源账本
  business-config                  当前业务配置
  datasource-multi <json>          配置 multiSource（业务 + 账本）
  praxis-multisource-save <json>   用 business/ledger 双源模板保存 multiSource
  praxis-multisource-check         核对双源、13 个 Praxis ledger 视图与 21 条本体关系

流程与触发器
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

对象建模用 ontoplato-model-builder，动作/指标/函数用 ontoplato-capability-builder，权限治理用 ontoplato-permission。
`, `OntoPlato Workflow Admin Client

Authentication (choose one; no default account):
  OA_CODE / OA_PASS / OA_DOMAIN   Username + password
  ONTOMATO_TK / OA_TOKEN          Platform token
  ONTOMATO_API_KEY / OA_API_KEY   OntoPlato API Key
  Precedence: --token > --api-key > username+password; flags --user/--password/--domain also supported.

Environment: ONTOMATO_ONTOLOGY_URL or OA_BASE / OA_AUTH; PRAXIS_BASE overrides the Praxis API base.
Write commands support --dry-run (local only; no login, network call, or persistence).

Identity & Environment
  login [--token <tk> | --api-key <key> | <code> <pass> [domainId]]
                                   Verify current authentication
  me                               Current user summary
  me-full                          Full current user info (including permissions)
  ping                             Check workflow endpoint reachability
  domains / domain-create <json>   List domains / create domain (superAdmin)
  domain-praxis-check [domainId]   Verify domain Praxis ledger readiness
  subjects                         Domain subjects and effective roles (check step role members)

Praxis Multi-Source Ledger
  business-config                  Read current business configuration
  datasource-multi <json>          Configure multiSource (business + ledger)
  praxis-multisource-save <json>   Save multiSource using the business/ledger template
  praxis-multisource-check         Verify multiSource and all 13 Praxis ledger views/classes + 21 relations

Workflows & Triggers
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

Use ontoplato-model-builder for fact objects, ontoplato-capability-builder for Actions/MetricViews/Functions, and ontoplato-permission for permissions.
`));
}

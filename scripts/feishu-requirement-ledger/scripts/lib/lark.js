'use strict';

/**
 * lark-cli 适配层：台账只通过官方 CLI 与飞书交互，本文件负责
 *   - 找得到 lark-cli（PATH / npm 全局目录 / LARK_CLI_BIN 覆盖）
 *   - 解析 lark-cli 的 JSON 信封（成功看 ok==true，失败在 stderr）
 *   - 把台账需要的 base 命令包成函数，统一错误与提示
 *   - 读分页、写分批（单批上限 200，串行）
 *
 * 不依赖任何第三方包；凭证由 lark-cli 自己管（OS 密钥链），这里不碰 token。
 */

const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const { execSync } = require('child_process');

const SKILL_ROOT = path.resolve(__dirname, '..', '..');
const DEFAULT_CONFIG = path.join(SKILL_ROOT, 'config.json');
const MAX_BATCH = 200;

class LedgerError extends Error {
  constructor(message, { type = 'cli', hint = '', code = 0, detail = null } = {}) {
    super(message);
    this.name = 'LedgerError';
    this.type = type;
    this.hint = hint;
    this.code = code;
    this.detail = detail;
  }
}

const HINTS = {
  not_configured: '运行 `lark-cli config init --new`（或 `lark-cli config init` 绑定已有应用），再 `lark-cli auth login --recommend`。',
  auth: '登录失效：`lark-cli auth login --recommend`，用 `lark-cli auth status` 确认。',
  permission: '当前身份没有这张表的权限：请表格所有者把该成员/应用加成协作者（可编辑），或换 `--as bot`。',
  not_found: 'base_token / table_id 不对，或表被删：重新 `init --url "<多维表格链接>"`。',
  validation: '参数不合法：检查字段名与取值（单选要传数组、日期用 YYYY-MM-DD）。',
  network: '网络或代理问题：检查是否能访问 open.feishu.cn。',
};

function hintFor(type, subtype, raw) {
  const key = String(subtype || type || '').toLowerCase();
  for (const k of Object.keys(HINTS)) if (key.includes(k)) return HINTS[k];
  if (/permission|forbidden|access/i.test(String(raw || ''))) return HINTS.permission;
  return '';
}

let cachedCli = null;

/** 定位 lark-cli 可执行文件，返回 { file, prefixArgs }（结果缓存，避免每次跑 npm） */
function resolveCli() {
  if (cachedCli !== null) return cachedCli || null;
  cachedCli = doResolveCli() || false;
  return cachedCli || null;
}

function doResolveCli() {
  const override = process.env.LARK_CLI_BIN;
  if (override) {
    const abs = path.resolve(override);
    if (!fs.existsSync(abs)) return null;
    if (/\.(c|m)?js$/.test(abs)) return { file: process.execPath, prefixArgs: [abs], source: 'LARK_CLI_BIN(js)' };
    return { file: abs, prefixArgs: [], source: 'LARK_CLI_BIN' };
  }
  const candidates = [];
  try {
    const prefix = execSync('npm config get prefix', {
      encoding: 'utf8',
      timeout: 15000,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
    if (prefix) {
      candidates.push(path.join(prefix, 'node_modules', '@larksuite', 'cli', 'bin', 'lark-cli.exe'));
      candidates.push(path.join(prefix, 'node_modules', '@larksuite', 'cli', 'bin', 'lark-cli'));
    }
  } catch (e) {
    /* npm 不可用就继续靠 PATH */
  }
  for (const c of candidates) if (fs.existsSync(c)) return { file: c, prefixArgs: [], source: c };
  // PATH 兜底：Windows 用 where，其他平台 which
  try {
    const cmd = process.platform === 'win32' ? 'where lark-cli' : 'command -v lark-cli';
    const out = execSync(cmd, { encoding: 'utf8', timeout: 15000, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] })
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    const exe = out.find((p) => /\.exe$/i.test(p)) || out[0];
    if (exe) return { file: exe, prefixArgs: [], source: exe };
  } catch (e) {
    /* 没装 */
  }
  return null;
}

function cliMissingError() {
  return new LedgerError('找不到 lark-cli（飞书官方 CLI）', {
    type: 'cli_missing',
    hint: '安装一次即可（使用本技能即视为同意安装）：\n  npm i -g @larksuite/cli\n然后 `lark-cli config init --new` 与 `lark-cli auth login --recommend`。',
  });
}

/** 跑一条 lark-cli 命令，返回成功信封里的 data / meta */
function runCli(args, opts = {}) {
  const cli = resolveCli();
  if (!cli) throw cliMissingError();
  const argv = [...cli.prefixArgs, ...args];
  const res = spawnSync(cli.file, argv, {
    encoding: 'utf8',
    timeout: opts.timeout || 180000,
    windowsHide: true,
    maxBuffer: 128 * 1024 * 1024,
    cwd: opts.cwd || process.cwd(),
  });
  if (res.error) {
    if (res.error.code === 'ETIMEDOUT') {
      throw new LedgerError('lark-cli 执行超时', { type: 'timeout', hint: '网络慢或授权弹窗未完成；稍后重试或先 `lark-cli auth status` 确认。' });
    }
    throw new LedgerError(`lark-cli 执行失败：${res.error.message}`, { type: 'spawn' });
  }
  const stdout = (res.stdout || '').trim();
  const stderr = (res.stderr || '').trim();
  const envelope = parseEnvelope(stdout) || parseEnvelope(stderr);
  const status = res.status;

  if (status === 10) {
    throw new LedgerError('该操作属于高风险写，需要用户确认', {
      type: 'high_risk',
      hint: '把 lark-cli 给出的确认参数追加到命令末尾重试（先向用户确认要改什么）。',
      detail: envelope,
    });
  }
  if (envelope && envelope.ok === true) {
    return { data: envelope.data === undefined ? null : envelope.data, meta: envelope.meta || {}, identity: envelope.identity || '' };
  }
  if (envelope && envelope.ok === false) {
    const err = envelope.error || {};
    const message = `[lark-cli] ${err.message || '调用失败'}`;
    throw new LedgerError(message, {
      type: err.type || 'cli',
      code: err.code || 0,
      hint: err.hint || hintFor(err.type, err.subtype, err.message),
      detail: envelope,
    });
  }
  throw new LedgerError(`lark-cli 输出无法解析（exit ${status}）`, {
    type: 'output',
    hint: (stdout || stderr).slice(0, 400),
    detail: { status, stdout: stdout.slice(0, 2000), stderr: stderr.slice(0, 2000) },
  });
}

function parseEnvelope(text) {
  if (!text) return null;
  const start = text.indexOf('{');
  const end = text.lastIndexOf('}');
  if (start === -1 || end <= start) return null;
  try {
    return JSON.parse(text.slice(start, end + 1));
  } catch (e) {
    return null;
  }
}

// ---------------- 台账坐标配置 ----------------

function loadConfig(explicitPath) {
  const filePath = explicitPath ? path.resolve(explicitPath) : DEFAULT_CONFIG;
  let file = {};
  if (fs.existsSync(filePath)) {
    try {
      const raw = fs.readFileSync(filePath, 'utf8').replace(/^\uFEFF/, '');
      file = raw.trim() ? JSON.parse(raw) : {};
    } catch (e) {
      throw new LedgerError(`config.json 解析失败：${e.message}`, { type: 'config', hint: filePath });
    }
  }
  return {
    configPath: filePath,
    app: {
      base_token: file.base_token || '',
      table_id: file.table_id || '',
      base_url: file.base_url || '',
      base_name: file.base_name || '',
      table_name: file.table_name || '',
      task_table_id: file.task_table_id || '',
      task_table_name: file.task_table_name || '',
      as: file.as === 'bot' ? 'bot' : 'user',
      operator: file.operator || '',
    },
    raw: file,
  };
}

function saveConfig(updates, explicitPath) {
  const filePath = explicitPath ? path.resolve(explicitPath) : DEFAULT_CONFIG;
  let file = {};
  if (fs.existsSync(filePath)) {
    try {
      const raw = fs.readFileSync(filePath, 'utf8').replace(/^\uFEFF/, '');
      file = raw.trim() ? JSON.parse(raw) : {};
    } catch (e) {
      file = {};
    }
  }
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, JSON.stringify({ ...file, ...updates }, null, 2) + '\n', 'utf8');
  return filePath;
}

function requireBinding(cfg) {
  if (!cfg.base_token || !cfg.table_id) {
    throw new LedgerError('尚未绑定多维表格', {
      type: 'not_bound',
      hint: '运行 `node scripts/feishu_ledger.js --action init --url "<多维表格链接>"` 绑定一张表。',
    });
  }
}

// ---------------- base 命令封装 ----------------

function identityFlag(cfg) {
  return ['--as', cfg.as || 'user'];
}

function version() {
  const cli = resolveCli();
  if (!cli) throw cliMissingError();
  const res = spawnSync(cli.file, [...cli.prefixArgs, '--version'], { encoding: 'utf8', timeout: 30000, windowsHide: true });
  const text = `${res.stdout || ''} ${res.stderr || ''}`.trim();
  if (res.status !== 0 && !text) throw new LedgerError('lark-cli 无法执行', { type: 'cli', hint: '重装：npm i -g @larksuite/cli' });
  return text.split(/\r?\n/)[0] || 'unknown';
}

/** `auth status` 输出的是裸 JSON（没有 ok 信封），单独处理 */
function authStatus() {
  const cli = resolveCli();
  if (!cli) return { ok: false, error: cliMissingError() };
  const res = spawnSync(cli.file, [...cli.prefixArgs, 'auth', 'status'], {
    encoding: 'utf8',
    timeout: 60000,
    windowsHide: true,
  });
  const env = parseEnvelope(`${res.stdout || ''}`) || parseEnvelope(`${res.stderr || ''}`);
  if (!env) return { ok: false, error: new LedgerError('auth status 输出无法解析', { type: 'output' }) };
  if (env.ok === false) {
    const err = env.error || {};
    return {
      ok: false,
      error: new LedgerError(`[lark-cli] ${err.message || '未登录'}`, {
        type: err.type || 'auth',
        hint: err.hint || HINTS.not_configured,
      }),
    };
  }
  const user = env.identities && env.identities.user;
  if (user && user.available === false) {
    return {
      ok: false,
      error: new LedgerError('[lark-cli] 尚未以用户身份登录', { type: 'auth', hint: HINTS.not_configured }),
      data: env,
    };
  }
  return { ok: true, data: env };
}

function resolveUrl(url, cfg) {
  const { data } = runCli(['base', '+url-resolve', '--url', url, '--format', 'json', ...identityFlag(cfg)]);
  return data || {};
}

function baseGet(baseToken, cfg) {
  const { data } = runCli(['base', '+base-get', '--base-token', baseToken, '--format', 'json', ...identityFlag(cfg)]);
  return data || {};
}

function listTables(baseToken, cfg) {
  const { data } = runCli(['base', '+table-list', '--base-token', baseToken, '--format', 'json', ...identityFlag(cfg)]);
  return extractList(data, ['tables']);
}

function listFields(baseToken, tableId, cfg) {
  const { data } = runCli(['base', '+field-list', '--base-token', baseToken, '--table-id', tableId, '--format', 'json', ...identityFlag(cfg)]);
  return extractList(data, ['fields']);
}

/** 读记录：json 格式单页最多 200，按 offset 翻页 */
function listRecords(baseToken, tableId, cfg, opts = {}) {
  const pageLimit = Math.min(Number(opts.pageSize || MAX_BATCH), MAX_BATCH);
  const maxRecords = Number(opts.maxRecords || 4000);
  const out = [];
  let offset = Number(opts.offset || 0);
  for (let page = 0; page < 40 && out.length < maxRecords; page++) {
    const args = [
      'base', '+record-list',
      '--base-token', baseToken,
      '--table-id', tableId,
      '--format', 'json',
      '--limit', String(pageLimit),
      '--offset', String(offset),
      ...identityFlag(cfg),
    ];
    if (opts.filterJson) args.push('--filter-json', opts.filterJson);
    const { data, meta } = runCli(args);
    const rows = extractList(data, ['items', 'records', 'rows']);
    out.push(...rows);
    const hasMore =
      (data && (data.has_more === true || data.hasMore === true)) ||
      (meta && (meta.has_more === true || meta.hasMore === true));
    if (rows.length === 0) break;
    if (!hasMore) break;
    offset += rows.length;
  }
  return out.slice(0, maxRecords);
}

/** 新增记录：单批 200，串行 */
function createRecords(baseToken, tableId, records, cfg) {
  const created = [];
  for (let i = 0; i < records.length; i += MAX_BATCH) {
    const chunk = records.slice(i, i + MAX_BATCH);
    const payload = JSON.stringify({ create_records: chunk });
    const { data } = runCli([
      'base', '+record-batch-create',
      '--base-token', baseToken,
      '--table-id', tableId,
      '--json', payload,
      '--format', 'json',
      ...identityFlag(cfg),
    ]);
    created.push(...extractRecordIds(data));
  }
  return created;
}

/** 更新记录：{ record_id: fields } */
function updateRecords(baseToken, tableId, updates, cfg) {
  const entries = Object.entries(updates);
  const ignored = [];
  for (let i = 0; i < entries.length; i += MAX_BATCH) {
    const chunk = Object.fromEntries(entries.slice(i, i + MAX_BATCH));
    const payload = JSON.stringify({ update_records: chunk });
    const { data } = runCli([
      'base', '+record-batch-update',
      '--base-token', baseToken,
      '--table-id', tableId,
      '--json', payload,
      '--format', 'json',
      ...identityFlag(cfg),
    ]);
    if (data && Array.isArray(data.ignored_fields)) ignored.push(...data.ignored_fields);
  }
  return { ignored };
}

function createBase(name, tableName, fields, cfg, opts = {}) {
  const args = [
    'base', '+base-create',
    '--name', name,
    '--table-name', tableName,
    '--fields', JSON.stringify(fields),
    '--format', 'json',
    ...identityFlag(cfg),
  ];
  if (opts.folderToken) args.push('--folder-token', opts.folderToken);
  if (opts.timeZone) args.push('--time-zone', opts.timeZone);
  const { data } = runCli(args);
  return data || {};
}

function createTable(baseToken, name, fields, cfg) {  const { data } = runCli([
    'base', '+table-create',
    '--base-token', baseToken,
    '--name', name,
    '--fields', JSON.stringify(fields),
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  return data || {};
}

function createField(baseToken, tableId, field, cfg) {
  const { data } = runCli([
    'base', '+field-create',
    '--base-token', baseToken,
    '--table-id', tableId,
    '--json', JSON.stringify(field),
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  return data || {};
}

// ---------------- 输出形状容错 ----------------

function extractList(data, keys) {
  if (Array.isArray(data)) return data;
  if (!data || typeof data !== 'object') return [];
  for (const key of keys) if (Array.isArray(data[key])) return data[key];
  // lark-cli 的 --format json 是矩阵式：fields=[列名...], data=[[值...]], record_id_list=[rec...]
  if (Array.isArray(data.data) && Array.isArray(data.fields)) {
    const ids = Array.isArray(data.record_id_list) ? data.record_id_list : [];
    return data.data.map((row, idx) => {
      const obj = { record_id: ids[idx] || '' };
      data.fields.forEach((name, i) => {
        obj[name] = Array.isArray(row) ? row[i] : row;
      });
      return obj;
    });
  }
  if (Array.isArray(data.columns) && Array.isArray(data.rows)) {
    return data.rows.map((row) => {
      const obj = {};
      data.columns.forEach((col, idx) => {
        const name = col.name || col.field_name || col;
        obj[name] = row[idx];
      });
      return obj;
    });
  }
  return [];
}

function extractRecordIds(data) {
  if (!data) return [];
  if (Array.isArray(data)) return data.map((r) => (typeof r === 'string' ? r : r.record_id || r.id)).filter(Boolean);
  for (const key of ['record_id_list', 'record_ids', 'recordIdList']) {
    if (Array.isArray(data[key])) return data[key];
  }
  if (Array.isArray(data.records)) return data.records.map((r) => r.record_id || r.id).filter(Boolean);
  if (data.record_id) return [data.record_id];
  return [];
}

/** 视图列表：[{id, name, type}] */
function listViews(baseToken, tableId, cfg) {
  const { data } = runCli([
    'base', '+view-list',
    '--base-token', baseToken,
    '--table-id', tableId,
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  return extractList(data, ['views', 'items']);
}

/** 视图分组：返回 group_config 数组（字段名 + desc） */
function getViewGroup(baseToken, tableId, viewId, cfg) {
  const { data } = runCli([
    'base', '+view-get-group',
    '--base-token', baseToken,
    '--table-id', tableId,
    '--view-id', viewId,
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  const raw = (data && (data.group_config || data.group)) || (data && data.view && data.view.group_config);
  return Array.isArray(raw) ? raw : [];
}

/** 设置视图分组；传空数组即清除分组 */
function setViewGroup(baseToken, tableId, viewId, groupConfig, cfg) {
  const payload = JSON.stringify({ group_config: groupConfig });
  const { data } = runCli([
    'base', '+view-set-group',
    '--base-token', baseToken,
    '--table-id', tableId,
    '--view-id', viewId,
    '--json', payload,
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  return data || {};
}

/** 新建视图：{ name, type: grid|kanban } */
function createView(baseToken, tableId, view, cfg) {
  const { data } = runCli([
    'base', '+view-create',
    '--base-token', baseToken,
    '--table-id', tableId,
    '--json', JSON.stringify(view),
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  return data || {};
}

/** 重命名视图 */
function renameView(baseToken, tableId, viewId, name, cfg) {
  const { data } = runCli([
    'base', '+view-rename',
    '--base-token', baseToken,
    '--table-id', tableId,
    '--view-id', viewId,
    '--name', name,
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  return data || {};
}

/** 设置视图可见字段（完整有序列表，遗漏即隐藏） */
function setViewVisibleFields(baseToken, tableId, viewId, fields, cfg) {
  const payload = JSON.stringify({ visible_fields: fields });
  const { data } = runCli([
    'base', '+view-set-visible-fields',
    '--base-token', baseToken,
    '--table-id', tableId,
    '--view-id', viewId,
    '--json', payload,
    '--format', 'json',
    ...identityFlag(cfg),
  ]);
  return data || {};
}

module.exports = {
  SKILL_ROOT,
  DEFAULT_CONFIG,
  MAX_BATCH,
  LedgerError,
  resolveCli,
  runCli,
  loadConfig,
  saveConfig,
  requireBinding,
  identityFlag,
  version,
  authStatus,
  resolveUrl,
  baseGet,
  listTables,
  listFields,
  listRecords,
  listViews,
  getViewGroup,
  setViewGroup,
  createView,
  renameView,
  setViewVisibleFields,
  createRecords,
  updateRecords,
  createTable,
  createBase,
  createField,
  extractList,
  extractRecordIds,
  parseEnvelope,
};

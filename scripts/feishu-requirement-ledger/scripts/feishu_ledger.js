'use strict';

/**
 * 需求台账 CLI（基于飞书官方 lark-cli，零第三方依赖）。
 *
 *   node scripts/feishu_ledger.js --action <doctor|init|add|update|get|list|report|selftest> [选项]
 *
 * 全局参数：--json / --dry-run / --config <path> / --as user|bot
 */

const path = require('path');
const {
  FIELDS,
  FIELD_BY_NAME,
  FIELD_NAMES,
  TASK_FIELDS,
  TASK_FIELD_NAMES,
  TASK_KIND_OPTIONS,
  STATUS_OPTIONS,
  buildTableFields,
  buildFieldJson,
  buildTaskFieldJson,
  buildTaskTableFields,
  diffFields,
  diffTaskFields,
  describeFields,
  formatMs,
  rowFromRecord,
  rowFromTaskRecord,
  toCellValues,
  toTaskCellValues,
  normalizeTaskFields,
  coerceKind,
  nextRequirementId,
  normalizeFields,
  parseDateToMs,
} = require('./lib/schema');
const {
  LedgerError,
  resolveCli,
  loadConfig,
  saveConfig,
  requireBinding,
  DEFAULT_CONFIG,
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
  createBase,
  createTable,
  createField,
} = require('./lib/lark');
const setup = require('./lib/setup');
const { filterRows, sortRows, summarize, renderRowsTable, renderReport, isOverdue, overdueDays } = require('./lib/report');

const FLAG_TO_FIELD = {
  title: '需求标题',
  module: '模块',
  desc: '需求描述',
  owner: '负责人',
  requester: '提出人',
  status: '状态',
  progress: '进度',
  priority: '优先级',
  due: '计划完成',
  note: '备注',
};

const KNOWN_FLAGS = new Set([
  'action', 'json', 'config', 'dry-run', 'as', 'help', 'debug', 'max-records',
  'url', 'table-name', 'force', 'name', 'folder-token',
  'scope', 'continue', 'no-install', 'app-id', 'app-secret', 'brand', 'operator',
  'out', 'allow-no-credentials', 'with-credentials', 'email', 'perm',
  'fields', 'set', 'id', 'keep-updated',
  'query', 'overdue', 'stale-days', 'limit', 'sort', 'module',
  'view-id', 'group-by', 'clear',
  'req', 'op', 'kind', 'change', 'task-table-name',
  ...Object.keys(FLAG_TO_FIELD),
]);

function parseArgs(argv) {
  const opts = {};
  const positional = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const body = a.slice(2);
      const eq = body.indexOf('=');
      if (eq !== -1) {
        opts[body.slice(0, eq)] = body.slice(eq + 1);
        continue;
      }
      const next = argv[i + 1];
      if (next === undefined || (next.startsWith('--') && next.length > 2)) {
        opts[body] = true;
      } else {
        opts[body] = next;
        i++;
      }
    } else positional.push(a);
  }
  opts._ = positional;
  return opts;
}

function assertKnownFlags(opts) {
  const unknown = Object.keys(opts).filter((k) => k !== '_' && !KNOWN_FLAGS.has(k));
  if (unknown.length) {
    const hint = opts._ && opts._.length ? `；如果这是取值（取值本身以 -- 开头），改用 --flag=value 写法` : '';
    throw new Error(`未知参数：${unknown.map((k) => '--' + k).join('、')}（--action help 查看可用参数）${hint}`);
  }
}

function printJson(obj) {
  process.stdout.write(JSON.stringify(obj, null, 2) + '\n');
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function fail(err, opts = {}) {
  const payload = { ok: false, error: err.message, type: err.type || '', hint: err.hint || '' };
  if (opts.json) process.stderr.write(JSON.stringify(payload, null, 2) + '\n');
  else {
    process.stderr.write(`✗ ${err.message}\n`);
    if (err.hint) process.stderr.write(`   → ${err.hint}\n`);
  }
  process.exitCode = 1;
}

function loadCtx(opts) {
  const { configPath, app } = loadConfig(opts.config);
  if (opts.as === 'bot' || opts.as === 'user') app.as = opts.as;
  if (opts.operator && opts.operator !== true) app.operator = normalizeOperator(String(opts.operator));
  return { configPath, cfg: app };
}

function fieldsFromFlags(opts) {
  const fields = {};
  if (opts.fields) {
    let parsed;
    try {
      parsed = typeof opts.fields === 'string' ? JSON.parse(opts.fields) : opts.fields;
    } catch (e) {
      throw new Error(`--fields 不是合法 JSON：${e.message}`);
    }
    Object.assign(fields, parsed);
  }
  for (const [flag, name] of Object.entries(FLAG_TO_FIELD)) {
    if (opts[flag] !== undefined && opts[flag] !== true) fields[name] = opts[flag];
  }
  if (opts.set) {
    let parsed;
    try {
      parsed = typeof opts.set === 'string' ? JSON.parse(opts.set) : opts.set;
    } catch (e) {
      throw new Error(`--set 不是合法 JSON：${e.message}`);
    }
    Object.assign(fields, parsed);
  }
  return fields;
}

function recordUrl(cfg, recordId) {
  const base = String(cfg.base_url || '').split('?')[0].replace(/\/$/, '');
  if (!base) return '';
  const q = [`table=${cfg.table_id}`];
  if (recordId) q.push(`record=${recordId}`);
  return `${base}?${q.join('&')}`;
}

function currentValue(row, name) {
  switch (name) {
    case '需求ID': return row.id;
    case '需求标题': return row.title;
    case '模块': return row.module;
    case '需求描述': return row.desc;
    case '提出人': return row.requester;
    case '负责人': return row.owner;
    case '状态': return row.status;
    case '进度': return row.progress;
    case '优先级': return row.priority;
    case '计划完成': return row.due;
    case '备注': return row.note;
    default: return '';
  }
}

function previewBlock(row, changes) {
  const lines = ['📌 准备写入需求台账'];
  if (!changes) {
    lines.push(
      `新增 ${row.id} ｜ ${row.title}${row.module ? ` ｜ 模块：${row.module}` : ''} ｜ 负责人：${row.owner} ｜ 状态：${row.status} ｜ 进度：${row.progress ?? 0}% ｜ 优先级：${row.priority}${row.due ? ` ｜ 计划完成：${row.due}` : ''}`
    );
  } else {
    lines.push(`更新 ${row.id} ｜ ${row.title}`);
    for (const [k, v] of Object.entries(changes)) lines.push(`- ${k}：${v.from} → ${v.to}`);
  }
  return lines.join('\n');
}

function similarity(a, b) {
  const norm = (s) => String(s || '').toLowerCase().replace(/[\s\p{P}\p{S}]/gu, '');
  const x = norm(a);
  const y = norm(b);
  if (!x || !y) return 0;
  if (x === y) return 1;
  const grams = (s) => {
    const set = new Set();
    for (let i = 0; i < s.length - 1; i++) set.add(s.slice(i, i + 2));
    return set;
  };
  const gx = grams(x);
  const gy = grams(y);
  if (!gx.size || !gy.size) return x.includes(y) || y.includes(x) ? 0.9 : 0;
  let inter = 0;
  for (const g of gx) if (gy.has(g)) inter++;
  return (2 * inter) / (gx.size + gy.size);
}

function duplicateCandidates(rows, title) {
  return rows
    .map((r) => ({ row: r, score: similarity(r.title, title) }))
    .filter((x) => x.score >= 0.55)
    .filter((x) => x.row.title)
    .sort((a, b) => b.score - a.score)
    .slice(0, 3)
    .map((x) => ({ id: x.row.id, title: x.row.title, status: x.row.status, owner: x.row.owner, score: Number(x.score.toFixed(2)) }));
}

function readRows(cfg, opts = {}) {
  const raw = listRecords(cfg.base_token, cfg.table_id, cfg, {
    maxRecords: Number(opts['max-records'] || 4000),
  });
  return raw.map(rowFromRecord);
}

/** 写入人标记：bot 身份时飞书只记「应用」，靠这个字段追溯 */
function normalizeOperator(raw) {
  const name = String(raw || '').trim();
  if (!name) return '';
  if (/的\s*AI$/i.test(name)) return name.replace(/\s+/g, '');
  return `${name.replace(/\s+/g, '')}的AI`;
}

function operatorName(cfg) {
  if (cfg.operator) return cfg.operator;
  let who = '';
  try {
    who = require('os').userInfo().username || '';
  } catch (e) {
    who = '';
  }
  return who ? normalizeOperator(who) : '';
}

// ---------------- package / grant ----------------

function copyTree(src, dest, skip) {
  const fs = require('fs');
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    if (skip.includes(entry.name)) continue;
    const s = path.join(src, entry.name);
    const d = path.join(dest, entry.name);
    if (entry.isDirectory()) copyTree(s, d, skip);
    else fs.copyFileSync(s, d);
  }
}

function actionPackage(opts) {
  const fs = require('fs');
  const os = require('os');
  const { spawnSync } = require('child_process');
  const out = opts.out && opts.out !== true ? path.resolve(String(opts.out)) : path.join(setup.SKILL_ROOT, 'dist', 'feishu-requirement-ledger.zip');
  const cfgFile = path.join(setup.SKILL_ROOT, 'config.json');
  if (!fs.existsSync(cfgFile)) {
    throw new LedgerError('缺少 config.json', { type: 'package', hint: '先 create 或 init 绑定表格，否则同事不知道该写哪张表' });
  }
  const withCredentials = opts['with-credentials'] === true;
  const skip = ['_state', 'dist', 'node_modules', '.git'];
  if (!withCredentials) skip.push('credentials.json');

  const stage = fs.mkdtempSync(path.join(os.tmpdir(), 'ledger-pkg-'));
  copyTree(setup.SKILL_ROOT, stage, skip);

  // 清掉打包机上的个人信息：操作人必须由每个使用者自己登记
  const stageCfgPath = path.join(stage, 'config.json');
  try {
    const c = JSON.parse(fs.readFileSync(stageCfgPath, 'utf8').replace(/^\uFEFF/, ''));
    c.operator = '';
    c.as = withCredentials ? c.as || 'bot' : 'user';
    fs.writeFileSync(stageCfgPath, JSON.stringify(c, null, 2) + '\n', 'utf8');
  } catch (e) {
    /* config 解析不了就原样打进去 */
  }

  fs.mkdirSync(path.dirname(out), { recursive: true });
  if (fs.existsSync(out)) fs.unlinkSync(out);

  let res;
  if (process.platform === 'win32') {
    res = spawnSync('powershell', ['-NoProfile', '-Command', `Compress-Archive -Path '${stage}\\*' -DestinationPath '${out}' -Force`], {
      encoding: 'utf8',
      timeout: 120000,
    });
  } else {
    res = spawnSync('zip', ['-qr', out, '.'], { cwd: stage, encoding: 'utf8', timeout: 120000 });
  }
  const ok = res.status === 0 && fs.existsSync(out);
  let files = 0;
  const walk = (d) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      if (e.isDirectory()) walk(path.join(d, e.name));
      else files += 1;
    }
  };
  walk(stage);
  fs.rmSync(stage, { recursive: true, force: true });

  return {
    ok,
    zip: out,
    size_kb: ok ? Math.round(fs.statSync(out).size / 1024) : 0,
    files,
    with_credentials: withCredentials,
    identity_mode: withCredentials ? '可切 bot（零扫码）' : 'user（每人扫自己的飞书）',
    note: ok
      ? withCredentials
        ? '包含应用凭据；同事端可零扫码，但请自行承担 secret 外流风险'
        : '不含任何凭据；同事解压后自己扫两次码（创建本机应用 + 登录），写入人显示本人'
      : (res.stderr || res.stdout || '打包失败').slice(0, 300),
  };
}

function actionGrant(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  const raw = opts.email && opts.email !== true ? String(opts.email) : '';
  const emails = raw
    .split(/[,\s，;；]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  if (!emails.length) throw new Error('需要 --email a@x.com,b@y.com（或用 --openid ou_xxx）');

  const perm = String(opts.perm || 'edit');
  const results = [];
  for (const email of emails) {
    const r = setup.run(
      ['drive', '+member-add', '--token', cfg.base_token, '--type', 'bitable', '--member-type', 'email', '--member-id', email, '--perm', perm, '--as', cfg.as],
      { timeout: 60000 }
    );
    let detail = '';
    if (!r.ok) {
      const parsed = (() => {
        const t = `${r.stdout}\n${r.stderr}`;
        const i = t.indexOf('{');
        const j = t.lastIndexOf('}');
        try {
          return i === -1 ? null : JSON.parse(t.slice(i, j + 1));
        } catch (e) {
          return null;
        }
      })();
      detail = (parsed && parsed.error && parsed.error.message) || r.stderr.slice(0, 160);
    }
    results.push({ email, ok: r.ok, detail });
  }

  return {
    ok: results.every((x) => x.ok),
    perm,
    added: results.filter((x) => x.ok).map((x) => x.email),
    failed: results.filter((x) => !x.ok),
    url: recordUrl(cfg, ''),
    note: results.every((x) => x.ok)
      ? '这些同事现在能编辑该表（用个人身份写入时，写入人显示本人）'
      : '失败的条目看 failed；常见原因：不是本企业成员、邮箱写错、或缺少 docs:permission.member:create 权限',
  };
}

// ---------------- setup（零操作引导） ----------------

function actionSetup(opts) {
  const steps = [];
  const push = (step, ok, detail, action) => {
    steps.push({ step, ok, detail: String(detail || ''), action: ok ? '' : action || '' });
    return ok;
  };

  // 允许在命令行里一次性写入凭据（随后打包给同事用）
  if (opts['app-id'] && opts['app-secret'] && opts['app-id'] !== true && opts['app-secret'] !== true) {
    setup.writeJson(setup.CRED_PATH, {
      app_id: String(opts['app-id']),
      app_secret: String(opts['app-secret']),
      brand: opts.brand && opts.brand !== true ? String(opts.brand) : 'feishu',
    });
    push('写入凭据', true, setup.CRED_PATH);
  }

  // 0) 操作人登记（一次）
  if (opts.operator && opts.operator !== true) {
    const op = normalizeOperator(String(opts.operator));
    saveConfig({ operator: op }, opts.config || DEFAULT_CONFIG);
    push('登记操作人', true, op);
  }

  // 1) CLI
  let cli = setup.cliResolve();
  if (!cli && opts['no-install'] !== true) {
    process.stderr.write(`正在安装 ${setup.NPM_PKG}（首次约 1 分钟内）…\n`);
    const inst = setup.installCli();
    push('安装 lark-cli', inst.ok, inst.ok ? setup.NPM_PKG + ' 安装完成' : inst.detail, '手动执行：npm i -g @larksuite/cli');
    cli = setup.cliResolve();
  }
  if (!push('lark-cli 就绪', Boolean(cli), cli ? cli.file : '未找到', 'npm i -g @larksuite/cli')) {
    return { ok: false, steps, hint: '本机无法安装 lark-cli 时，把它装到 npm 全局目录后重试' };
  }

  // 2) 凭据 / 应用：本机没有应用配置时，创建「自己的」应用；有配置就直接用
  const cred = setup.readCredentials();
  const configured = setup.currentConfig();
  const existingAppId = configured.ok && configured.data && typeof configured.data === 'object' ? configured.data.appId || '' : '';

  if (cred.appId && cred.appSecret) {
    push('应用凭据', true, `app_id=${cred.appId}（本机 credentials.json）`);
    const cfgStep = setup.ensureConfig(cred);
    if (!push('写入 lark-cli 配置', cfgStep.ok, cfgStep.detail, cfgStep.action)) return { ok: false, steps };
  } else if (existingAppId) {
    push('应用凭据', true, `本机已配置 ${existingAppId}`);
  } else {
    // 全新机器：不共享 secret，让每个人创建自己的应用
    const created = setup.startAppCreation();
    if (!created.ok) {
      push('创建本机应用', false, created.detail, '确认 lark-cli 可用后重试');
      return { ok: false, steps };
    }
    push('创建本机应用', false, '需要用户在浏览器完成一次「创建应用」', created.next);
    return {
      ok: false,
      needs_app_creation: true,
      steps,
      verification_url: created.verification_url || '',
      qr_path: created.qr_path || '',
      next: created.next,
    };
  }

  // 3) 收尾上一次设备码授权
  if (opts.continue) {
    const done = setup.completeDeviceFlow();
    push('完成授权', done.ok, done.detail, done.action);
  }

  const { cfg } = loadCtx(opts);
  requireBinding(cfg);

  // 操作人没登记：让 AI 问用户一次，回填后继续
  if (!cfg.operator) {
    push('登记操作人', false, '还不知道是谁在用这个台账', '问用户「你在需求台账里怎么显示？比如 张三的AI」，然后运行 setup --operator "张三的AI"');
    return {
      ok: false,
      needs_operator: true,
      steps,
      ask: '你在需求台账里怎么显示？比如「张三的AI」——每次写入都会记在「操作人」字段里',
      next: 'node scripts/feishu_ledger.js --action setup --operator "张三的AI"',
    };
  }
  push('登记操作人', true, cfg.operator);

  // 5) 身份
  let st = setup.authStatus();
  const wantBot = cfg.as === 'bot';

  if (wantBot) {
    let v = setup.verifyBot(cfg.base_token);
    if (!v.ok && st.user) {
      const col = setup.ensureCollaborator(cred.appId, cfg.base_token);
      push('把应用加成协作者', col.ok, col.detail, col.action);
      if (col.ok) v = setup.verifyBot(cfg.base_token);
    }
    if (!push('应用身份可用', v.ok, v.detail, v.action || '在开放平台给应用开通 bitable 相关权限并发布版本')) {
      return { ok: false, steps, as: 'bot', hint: 'bot 身份还不可用；也可以改 config.json 的 "as": "user" 走个人身份' };
    }
  } else {
    if (!st.user) {
      const flow = setup.startDeviceFlow(opts.scope === 'all' ? 'all' : 'required');
      push('用户授权', false, '需要用户扫一次码', flow.next);
      return {
        ok: false,
        needs_authorization: true,
        steps,
        verification_url: flow.verification_url || '',
        qr_path: flow.qr_path || '',
        expires_in: flow.expires_in || 600,
        next: flow.next,
      };
    }
    push('用户授权', true, `已登录 ${(st.user.userName || st.user.openId || '').trim()}`);
    if (!st.bot) push('应用身份', false, 'bot 不可用（不影响以个人身份写入）', '');
  }

  // 6) 自检
  const doc = actionDoctor(opts);
  const passed = doc.checks.filter((c) => c.ok).length;
  push('doctor 自检', doc.ok, `${passed}/${doc.checks.length} 项通过`, doc.ok ? '' : '看 doctor 输出的 → 逐项修复');

  return { ok: steps.every((s) => s.ok), as: cfg.as, steps, checks: doc.checks };
}

// ---------------- actions ----------------

function actionDoctor(opts) {
  const checks = [];
  const push = (name, ok, detail, fix) => checks.push({ name, ok, detail, fix: ok ? '' : fix });

  const cli = resolveCli();
  push('lark-cli 已安装', Boolean(cli), cli ? `${cli.source}` : '未找到',
    '安装一次即可：npm i -g @larksuite/cli');
  if (!cli) return { ok: false, checks };

  try {
    push('lark-cli 可执行', true, version(), '');
  } catch (e) {
    push('lark-cli 可执行', false, e.message, e.hint || '重装：npm i -g @larksuite/cli');
    return { ok: false, checks };
  }

  const status = authStatus();
  push('账号已登录', status.ok, status.ok ? describeIdentity(status.data) : String(status.error && status.error.message || ''),
    '运行 `lark-cli auth login --recommend`（浏览器授权）');

  const { cfg } = loadCtx(opts);
  push('台账已绑定', Boolean(cfg.base_token && cfg.table_id), cfg.table_id ? `${cfg.base_name || cfg.base_token} / ${cfg.table_name || cfg.table_id}` : '未绑定',
    '运行 `--action init --url "<多维表格链接>"`');
  push('登记操作人', Boolean(cfg.operator), cfg.operator || '未登记（写入时无法追溯是谁）',
    '问用户名字后运行 `setup --operator "张三的AI"`');

  if (!status.ok || !cfg.base_token) return { ok: false, checks, cfg };

  try {
    const base = baseGet(cfg.base_token, cfg);
    push('多维表格可访问', true, base.name || cfg.base_name || cfg.base_token, '');
  } catch (e) {
    push('多维表格可访问', false, e.message, e.hint || '确认当前身份对这张表有权限');
  }

  let online = [];
  try {
    online = listFields(cfg.base_token, cfg.table_id, cfg);
    push('数据表字段可读', true, `${online.length} 个字段`, '');
  } catch (e) {
    push('数据表字段可读', false, e.message, e.hint || 'table_id 是否属于该多维表格');
    return { ok: false, checks, cfg };
  }

  const drift = diffFields(online);
  push('字段契约',
    !drift.missing.length && !drift.typeMismatch.length,
    drift.missing.length || drift.typeMismatch.length
      ? `缺失：${drift.missing.join('、') || '无'}；类型不符：${drift.typeMismatch.join('、') || '无'}`
      : `全部 ${FIELDS.length} 个字段就位`,
    '运行 `init --url "<链接>" --force` 补齐字段，或按 references/field-schema.md 手工改回');

  try {
    const rows = readRows(cfg, { 'max-records': 2000 });
    push('读写链路', true, `读到 ${rows.length} 条记录，逾期 ${rows.filter((r) => isOverdue(r)).length} 条`, '');
  } catch (e) {
    push('读写链路', false, e.message, e.hint || '检查 scope：`lark-cli auth check base`');
  }

  try {
    const views = listViews(cfg.base_token, cfg.table_id, cfg);
    const grid = views.find((v) => String(v.type || 'grid') === 'grid') || views[0];
    const group = grid ? getViewGroup(cfg.base_token, cfg.table_id, grid.id || grid.name, cfg) : [];
    const grouped = group.map((g) => g.field || g.field_name || g.name).filter(Boolean);
    push('视图按模块分组', grouped.includes('模块'), grid ? `${grid.name}：${grouped.length ? grouped.join('、') : '未分组'}` : '没有视图',
      '运行 `--action view --group-by 模块`');
  } catch (e) {
    push('视图按模块分组', false, e.message, '确认当前身份能读视图配置');
  }

  if (!cfg.task_table_id) {
    push('任务表已配置', false, '未配置（任务清单不可用）', '运行 `--action task-init` 建表并写入 config.json');
  } else {
    try {
      const taskOnline = listFields(cfg.base_token, cfg.task_table_id, cfg);
      const tdrift = diffTaskFields(taskOnline);
      push('任务表字段契约',
        !tdrift.missing.length && !tdrift.typeMismatch.length,
        tdrift.missing.length || tdrift.typeMismatch.length
          ? `缺失：${tdrift.missing.join('、') || '无'}；类型不符：${tdrift.typeMismatch.join('、') || '无'}`
          : `全部 ${TASK_FIELDS.length} 个字段就位`,
        '运行 `--action task-init` 补字段');
      const taskLink = taskOnline.some((f) => (f.name || f.field_name) === '所属需求' && String(f.type) === 'link');
      const reqLink = online.some((f) => (f.name || f.field_name) === '任务' && String(f.type) === 'link');
      push('需求↔任务双向关联', taskLink && reqLink,
        taskLink && reqLink ? '已建立' : `任务表${taskLink ? '有' : '缺'}「所属需求」，需求表${reqLink ? '有' : '缺'}「任务」`,
        '运行 `--action task-init` 建关联');
    } catch (e) {
      push('任务表字段契约', false, e.message, '检查 config.json 的 task_table_id 与权限');
    }
  }

  return { ok: checks.every((c) => c.ok), checks, fields: online.map((f) => ({ name: f.name || f.field_name, type: f.type })), cfg };
}

function describeIdentity(data) {
  if (!data) return '已登录';
  if (typeof data === 'string') return data;
  const parts = [];
  for (const key of ['identity', 'user', 'name', 'app_id', 'tenant']) {
    const v = data[key];
    if (v && typeof v !== 'object') parts.push(`${key}=${v}`);
  }
  if (data.scopes) parts.push(`scopes=${Array.isArray(data.scopes) ? data.scopes.length : '?'}`);
  return parts.join(' ') || '已登录';
}

function actionCreate(opts) {
  const { configPath, cfg } = loadCtx(opts);
  const name = String(opts.name && opts.name !== true ? opts.name : '产品需求台账');
  const tableName = String(opts['table-name'] || '需求');

  if (opts['dry-run']) {
    return {
      ok: true,
      dry_run: true,
      plan: { name, table_name: tableName, as: cfg.as, fields: buildTableFields() },
      note: '干跑：未创建多维表格，也未写 config.json',
    };
  }

  const data = createBase(name, tableName, buildTableFields(), cfg, {
    folderToken: opts['folder-token'] && opts['folder-token'] !== true ? String(opts['folder-token']) : '',
    timeZone: 'Asia/Shanghai',
  });
  const base = data.base || {};
  const table = data.table || {};
  const baseToken = base.base_token || data.base_token || data.app_token || '';
  const url = base.url || data.url || '';
  let tableId = table.id || data.table_id || (Array.isArray(data.tables) && data.tables[0] && (data.tables[0].table_id || data.tables[0].id)) || '';
  if (baseToken && !tableId) {
    const tables = listTables(baseToken, cfg);
    const hit = tables.find((t) => (t.name || t.table_name) === tableName) || tables[0];
    tableId = hit ? hit.table_id || hit.id : '';
  }
  if (!baseToken || !tableId) {
    throw new Error('多维表格已创建但没拿到 base_token / table_id，请用 init --url 手工绑定');
  }

  const saved = saveConfig(
    { base_token: baseToken, table_id: tableId, base_url: url, base_name: name, table_name: tableName, as: cfg.as },
    configPath
  );

  return {
    ok: true,
    created: true,
    base_token: baseToken,
    table_id: tableId,
    table_name: tableName,
    base_name: name,
    url: url ? `${url.split('?')[0]}?table=${tableId}` : '',
    config_path: saved,
  };
}

function actionInit(opts) {
  const { configPath, cfg } = loadCtx(opts);
  const tableName = String(opts['table-name'] || '需求');
  const url = opts.url && opts.url !== true ? String(opts.url) : '';

  if (!url) throw new Error('init 需要 --url "<多维表格链接>"（或先手工建表后贴链接）');

  const parsed = parseBaseLink(url);
  if (opts['dry-run']) {
    return {
      ok: true,
      dry_run: true,
      plan: {
        base_token: parsed.base_token || '(将从链接解析)',
        table_id: parsed.table_id || '(将从链接或表名解析)',
        table_name: tableName,
        as: cfg.as,
        fields: buildTableFields(),
      },
      note: '干跑：未调用飞书，也未写 config.json',
    };
  }

  let baseToken = parsed.base_token;
  let tableId = parsed.table_id;
  let baseName = '';
  let baseUrl = String(url).split('?')[0];

  try {
    const resolved = resolveUrl(url, cfg);
    baseToken = resolved.base_token || resolved.app_token || baseToken;
    tableId = resolved.table_id || tableId;
    baseName = resolved.name || resolved.base_name || '';
  } catch (e) {
    if (!baseToken) throw e;
  }
  if (!baseToken) throw new Error('链接里解析不出 base_token，请贴完整的多维表格链接');

  const tables = listTables(baseToken, cfg);
  const target = tableId
    ? tables.find((t) => (t.table_id || t.id) === tableId)
    : tables.find((t) => (t.name || t.table_name) === tableName);

  let created = false;
  let finalTableId = target ? target.table_id || target.id : '';
  if (!target) {
    const res = createTable(baseToken, tableName, buildTableFields(), cfg);
    finalTableId = res.table_id || res.id || res.tableId || '';
    created = true;
    if (!finalTableId) {
      const again = listTables(baseToken, cfg).find((t) => (t.name || t.table_name) === tableName);
      finalTableId = again ? again.table_id || again.id : '';
    }
  } else if (opts.force) {
    const online = listFields(baseToken, finalTableId, cfg);
    for (const missing of diffFields(online).missing) createField(baseToken, finalTableId, buildFieldJson(missing), cfg);
  }

  if (!finalTableId) throw new Error('没能确定 table_id：手动打开数据表，把带 ?table= 的链接再贴一次');

  const saved = saveConfig(
    {
      base_token: baseToken,
      table_id: finalTableId,
      base_url: baseUrl,
      base_name: baseName,
      table_name: (target && (target.name || target.table_name)) || tableName,
      as: cfg.as,
    },
    configPath
  );

  return {
    ok: true,
    created_table: created,
    base_token: baseToken,
    table_id: finalTableId,
    table_name: (target && (target.name || target.table_name)) || tableName,
    base_name: baseName,
    url: `${baseUrl.split('?')[0]}?table=${finalTableId}`,
    config_path: saved,
  };
}

async function actionAdd(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  if (opts.id) throw new Error('需求ID 由飞书自动编号，不再接受 --id；改已有条目请用 --action update --id R-0003');
  const input = fieldsFromFlags(opts);
  const { fields, warnings } = normalizeFields(input, { partial: false });

  const rows = readRows(cfg);
  fields['最近更新'] = parseDateToMs('today');
  if (!fields['操作人']) fields['操作人'] = operatorName(cfg);

  const dups = duplicateCandidates(rows, fields['需求标题']);
  const row = {
    id: '(自动编号)',
    title: fields['需求标题'],
    module: fields['模块'] || '',
    owner: fields['负责人'],
    status: fields['状态'],
    progress: fields['进度'],
    priority: fields['优先级'],
    due: fields['计划完成'] ? formatMs(fields['计划完成']) : '',
  };
  const cells = toCellValues(fields);

  if (opts['dry-run']) {
    return {
      ok: true, dry_run: true, action: 'add', record_id: null,
      predicted_id: '(自动编号)',
      cells,
      preview: previewBlock(row),
      duplicate_candidates: dups,
      warnings,
      note: '干跑：未写入飞书。确认后去掉 --dry-run 再执行一次。',
    };
  }

  const [recordId] = createRecords(cfg.base_token, cfg.table_id, [cells], cfg);
  const written = { ...row, id: '', record_id: recordId || '' };

  // 需求ID 由飞书自动编号，写入时不能自己填：等它生效后回读，把真实编号填进回执
  if (recordId) {
    try {
      await sleep(1500);
      const after = readRows(cfg);
      const hit = after.find((r) => r.record_id === recordId);
      if (hit && hit.id) written.id = hit.id;
    } catch (e) {
      written.id = '';
    }
  }

  return {
    ok: true, action: 'add', record_id: recordId || '',
    row: written,
    cells,
    url: recordUrl(cfg, recordId),
    duplicate_candidates: dups,
    warnings,
    preview: previewBlock(written.id ? written : { ...written, id: '(自动编号，点击链接可见)' }),
  };
}

function actionUpdate(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  if (!opts.id || opts.id === true) throw new Error('update 需要 --id R-0003');
  const input = fieldsFromFlags(opts);
  if (!Object.keys(input).length) throw new Error('没有要更新的字段：用 --status / --progress / --owner … 或 --set \'{"状态":"进行中"}\'');
  const { fields, warnings } = normalizeFields(input, { partial: true });
  if (!Object.keys(fields).length) throw new Error('归一后没有有效字段，检查取值是否为空');
  if ('需求ID' in fields) throw new Error('需求ID 不允许修改');

  const rows = readRows(cfg);
  const row = rows.find((r) => String(r.id).toUpperCase() === String(opts.id).toUpperCase());
  if (!row) {
    const recent = rows.map((r) => r.id).slice(-5);
    throw new Error(`找不到 ${opts.id}${recent.length ? `，台账里最近的是：${recent.join('、')}` : '，台账是空的'}`);
  }

  const changes = {};
  for (const [k, v] of Object.entries(fields)) {
    const after = FIELD_BY_NAME.get(k).type === 'datetime' ? formatMs(v) : v;
    const before = currentValue(row, k);
    if (String(before) === String(after)) {
      delete fields[k]; // 值没变就不写，也不显示成变更
      continue;
    }
    changes[k] = { from: before, to: after };
  }
  if (!Object.keys(changes).length && !('最近更新' in fields)) {
    throw new Error(`${opts.id} 的这些字段本来就是目标值，没有实际变化`);
  }
  if (!opts['keep-updated']) fields['最近更新'] = parseDateToMs('today');
  if (!fields['操作人']) fields['操作人'] = operatorName(cfg);
  const cells = toCellValues(fields);
  const preview = previewBlock(row, changes);

  if (opts['dry-run']) {
    return { ok: true, dry_run: true, action: 'update', record_id: row.record_id, changes, cells, preview, warnings, note: '干跑：未写入飞书。' };
  }

  const { ignored } = updateRecords(cfg.base_token, cfg.table_id, { [row.record_id]: cells }, cfg);
  return {
    ok: true, action: 'update', record_id: row.record_id,
    row: { ...row, ...rebuildRow(row, fields) },
    changes, cells, url: recordUrl(cfg, row.record_id),
    warnings: ignored.length ? [...warnings, `以下字段被忽略：${ignored.join('、')}`] : warnings,
    preview,
  };
}

/** 用本次写入的字段覆盖行上的对应值（避免再读一次） */
function rebuildRow(row, fields) {
  const next = {};
  if (fields['需求标题'] !== undefined) next.title = fields['需求标题'];
  if (fields['模块'] !== undefined) next.module = fields['模块'];
  if (fields['需求描述'] !== undefined) next.desc = fields['需求描述'];
  if (fields['提出人'] !== undefined) next.requester = fields['提出人'];
  if (fields['负责人'] !== undefined) next.owner = fields['负责人'];
  if (fields['状态'] !== undefined) next.status = fields['状态'];
  if (fields['进度'] !== undefined) next.progress = fields['进度'];
  if (fields['优先级'] !== undefined) next.priority = fields['优先级'];
  if (fields['计划完成'] !== undefined) {
    next.due_ms = fields['计划完成'];
    next.due = formatMs(fields['计划完成']);
  }
  if (fields['备注'] !== undefined) next.note = fields['备注'];
  if (fields['最近更新'] !== undefined) {
    next.updated_ms = fields['最近更新'];
    next.updated = formatMs(fields['最近更新']);
  }
  return next;
}

function actionGet(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  if (!opts.id || opts.id === true) throw new Error('get 需要 --id R-0003');
  const rows = readRows(cfg);
  const row = rows.find((r) => String(r.id).toUpperCase() === String(opts.id).toUpperCase());
  if (!row) throw new Error(`找不到 ${opts.id}`);
  return { ok: true, row: { ...row, url: recordUrl(cfg, row.record_id) } };
}

function actionList(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  const rows = readRows(cfg, opts);
  const filtered = filterRows(rows, {
    status: opts.status,
    owner: opts.owner,
    priority: opts.priority,
    module: opts.module,
    query: opts.query,
    overdue: Boolean(opts.overdue),
    staleDays: opts['stale-days'],
  });
  const sorted = sortRows(filtered, String(opts.sort || 'priority'));
  const limit = Number(opts.limit || 100);
  const limited = sorted.slice(0, limit);
  const nowMs = Date.now();
  return {
    ok: true,
    count: limited.length,
    total_in_ledger: rows.length,
    truncated: sorted.length > limited.length,
    rows: limited.map((r) => ({ ...r, url: recordUrl(cfg, r.record_id), overdue_days: isOverdue(r, nowMs) ? overdueDays(r, nowMs) : 0 })),
    table: renderRowsTable(limited, nowMs),
  };
}

function actionReport(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  const rows = readRows(cfg, opts);
  const nowMs = Date.now();
  const summary = summarize(rows, { nowMs, staleDays: opts['stale-days'] || 7 });
  return {
    ok: true,
    summary,
    markdown: renderReport(summary, rows, { nowMs }),
    url: cfg.base_url ? `${cfg.base_url.split('?')[0]}?table=${cfg.table_id}` : '',
  };
}

/** 把表格视图按某个字段分组（默认模块），或清除分组 */
function actionView(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  const views = listViews(cfg.base_token, cfg.table_id, cfg);
  if (!views.length) throw new Error('这张表还没有视图，先在飞书里建一个表格视图');

  const wanted = String(opts['view-id'] || '').trim();
  const target = wanted
    ? views.find((v) => String(v.id) === wanted || String(v.name) === wanted)
    : views.find((v) => String(v.type || 'grid') === 'grid') || views[0];
  if (!target) throw new Error(`找不到视图「${wanted}」，现有：${views.map((v) => v.name).join('、')}`);
  const viewId = target.id || target.name;

  if (opts.clear) {
    if (opts['dry-run']) {
      return { ok: true, dry_run: true, action: 'view', view: target.name, group: [], cleared: true, note: '干跑：未写入飞书' };
    }
    setViewGroup(cfg.base_token, cfg.table_id, viewId, [], cfg);
    return { ok: true, action: 'view', view: target.name, group: [], cleared: true, url: recordUrl(cfg, '') };
  }

  const fieldName = String(opts['group-by'] || '模块');
  if (!FIELD_BY_NAME.has(fieldName)) {
    throw new Error(`分组字段「${fieldName}」不在台账契约里，可选：${FIELD_NAMES.join('、')}`);
  }
  const group = [{ field: fieldName, desc: false }];
  const before = getViewGroup(cfg.base_token, cfg.table_id, viewId, cfg);

  if (opts['dry-run']) {
    return { ok: true, dry_run: true, action: 'view', view: target.name, group, before, note: '干跑：未写入飞书' };
  }
  setViewGroup(cfg.base_token, cfg.table_id, viewId, group, cfg);
  return { ok: true, action: 'view', view: target.name, group, before, url: recordUrl(cfg, '') };
}

// ---------------- tasks ----------------

function requireTaskTable(cfg) {
  if (!cfg.task_table_id) {
    throw new LedgerError('尚未配置任务表', {
      type: 'not_bound',
      hint: '运行 `node scripts/feishu_ledger.js --action task-init` 建表并写入 config.json',
    });
  }
}

function taskUrl(cfg, recordId) {
  const base = String(cfg.base_url || '').split('?')[0].replace(/\/$/, '');
  if (!base) return '';
  const q = [`table=${cfg.task_table_id}`];
  if (recordId) q.push(`record=${recordId}`);
  return `${base}?${q.join('&')}`;
}

function cellEscape(s) {
  return String(s ?? '').replace(/\|/g, '\\|').replace(/\n+/g, ' ');
}

/** 读任务表，并把「所属需求」的 record_id 映射回需求编号 */
function readTasks(cfg, opts = {}) {
  const raw = listRecords(cfg.base_token, cfg.task_table_id, cfg, {
    maxRecords: Number(opts['max-records'] || 4000),
  });
  const tasks = raw.map(rowFromTaskRecord);
  const reqRows = readRows(cfg, { 'max-records': 4000 });
  const byRecord = new Map(reqRows.map((r) => [r.record_id, r.id]));
  for (const t of tasks) t.req_id = byRecord.get(t.req_record_ids[0] || '') || '';
  return tasks;
}

function findRequirement(cfg, id) {
  const rows = readRows(cfg);
  const hit = rows.find((r) => String(r.id).toUpperCase() === String(id).toUpperCase());
  if (!hit) throw new Error(`找不到需求 ${id}；台账现有：${rows.slice(0, 5).map((r) => r.id).join('、')}…`);
  return hit;
}

function taskPreview(row, changes) {
  const lines = ['📌 准备写入任务'];
  if (!changes) {
    lines.push(
      `新增 ${row.id} ｜ ${row.req_id || '-'} ｜ ${row.title} ｜ 类型：${row.kind} ｜ 负责人：${row.owner} ｜ 状态：${row.status} ｜ 进度：${row.progress ?? 0}% ｜ 优先级：${row.priority}${row.due ? ` ｜ 计划完成：${row.due}` : ''}`
    );
  } else {
    lines.push(`更新 ${row.id} ｜ ${row.title}`);
    for (const [k, v] of Object.entries(changes)) lines.push(`- ${k}：${v.from} → ${v.to}`);
  }
  return lines.join('\n');
}

function renderTaskTable(tasks) {
  if (!tasks.length) return '_没有符合条件的任务。_';
  const head =
    '| 任务ID | 需求 | 任务标题 | 类型 | 状态 | 进度 | 负责人 | 计划完成 | 最近更新 |\n' +
    '| --- | --- | --- | --- | --- | --- | --- | --- | --- |';
  const rows = tasks.map(
    (t) =>
      `| ${cellEscape(t.id)} | ${cellEscape(t.req_id || '-')} | ${cellEscape(t.title)} | ${cellEscape(t.kind)} | ${cellEscape(t.status)} | ${
        t.progress === null ? '-' : t.progress + '%'
      } | ${cellEscape(t.owner)} | ${cellEscape(t.due || '-')} | ${cellEscape(t.updated || '-')} |`
  );
  return [head, ...rows].join('\n');
}

async function taskAdd(opts, cfg) {
  if (!opts.req || opts.req === true) throw new Error('task add 需要 --req R-20261210-0001（所属需求）');
  const req = findRequirement(cfg, String(opts.req));
  const input = {
    任务标题: opts.title,
    任务描述: opts.desc,
    类型: opts.kind,
    状态: opts.status,
    进度: opts.progress,
    优先级: opts.priority,
    负责人: opts.owner,
    计划完成: opts.due,
    备注: opts.note,
    关键改动: opts.change,
    所属需求: [{ id: req.record_id }],
  };
  const { fields, warnings } = normalizeTaskFields(input, { partial: false });
  fields['最近更新'] = parseDateToMs('today');
  if (!fields['操作人']) fields['操作人'] = operatorName(cfg);
  const cells = toTaskCellValues(fields);
  const row = {
    id: '(自动编号)',
    req_id: req.id,
    title: fields['任务标题'],
    kind: fields['类型'],
    status: fields['状态'],
    progress: fields['进度'],
    owner: fields['负责人'],
    priority: fields['优先级'],
    due: fields['计划完成'] ? formatMs(fields['计划完成']) : '',
  };

  if (opts['dry-run']) {
    return {
      ok: true, dry_run: true, action: 'task', op: 'add', record_id: null,
      predicted_id: '(自动编号)', cells,
      preview: taskPreview(row), warnings,
      note: '干跑：未写入飞书。确认后去掉 --dry-run 再执行一次。',
    };
  }

  const [recordId] = createRecords(cfg.base_token, cfg.task_table_id, [cells], cfg);
  const written = { ...row, id: '', record_id: recordId || '' };
  if (recordId) {
    try {
      await sleep(1500);
      const hit = readTasks(cfg).find((t) => t.record_id === recordId);
      if (hit) {
        written.id = hit.id;
        written.req_id = hit.req_id || written.req_id;
      }
    } catch (e) {
      written.id = '';
    }
  }
  return {
    ok: true, action: 'task', op: 'add', record_id: recordId || '',
    row: written, cells, warnings,
    url: taskUrl(cfg, recordId),
    preview: taskPreview(written.id ? written : { ...written, id: '(自动编号，点击链接可见)' }),
  };
}

function taskUpdate(opts, cfg) {
  if (!opts.id || opts.id === true) throw new Error('task update 需要 --id T-20261210-0001');
  const tasks = readTasks(cfg);
  const row = tasks.find((t) => String(t.id).toUpperCase() === String(opts.id).toUpperCase());
  if (!row) throw new Error(`找不到任务 ${opts.id}`);

  const input = {
    任务标题: opts.title,
    任务描述: opts.desc,
    类型: opts.kind,
    状态: opts.status,
    进度: opts.progress,
    优先级: opts.priority,
    负责人: opts.owner,
    计划完成: opts.due,
    备注: opts.note,
    关键改动: opts.change,
  };
  if (opts.req) {
    const req = findRequirement(cfg, String(opts.req));
    input['所属需求'] = [{ id: req.record_id }];
  }
  const { fields, warnings } = normalizeTaskFields(input, { partial: true });
  if (!Object.keys(fields).length) throw new Error('没有要更新的任务字段');

  const before = {
    任务标题: row.title,
    所属需求: row.req_id,
    类型: row.kind,
    状态: row.status,
    进度: row.progress,
    优先级: row.priority,
    负责人: row.owner,
    计划完成: row.due,
    备注: row.note,
    关键改动: row.change,
    任务描述: row.desc,
  };
  const changes = {};
  for (const [key, value] of Object.entries(fields)) {
    const after = key === '计划完成' ? formatMs(value) : key === '所属需求' ? String(opts.req) : value;
    if (String(before[key] ?? '') === String(after ?? '')) {
      delete fields[key];
      continue;
    }
    changes[key] = { from: before[key] ?? '', to: after };
  }
  if (!Object.keys(fields).length) throw new Error(`${opts.id} 这些字段本来就是目标值，没有实际变化`);

  fields['最近更新'] = parseDateToMs('today');
  const cells = toTaskCellValues(fields);
  const preview = taskPreview(row, changes);

  if (opts['dry-run']) {
    return { ok: true, dry_run: true, action: 'task', op: 'update', record_id: row.record_id, changes, cells, preview, warnings, note: '干跑：未写入飞书。' };
  }
  const { ignored } = updateRecords(cfg.base_token, cfg.task_table_id, { [row.record_id]: cells }, cfg);
  return {
    ok: true, action: 'task', op: 'update', record_id: row.record_id,
    changes, cells, preview,
    url: taskUrl(cfg, row.record_id),
    warnings: ignored.length ? [...warnings, `以下字段被忽略：${ignored.join('、')}`] : warnings,
  };
}

function taskList(opts, cfg) {
  let tasks = readTasks(cfg);
  if (opts.req) tasks = tasks.filter((t) => String(t.req_id).toUpperCase() === String(opts.req).toUpperCase());
  if (opts.status) tasks = tasks.filter((t) => t.status === String(opts.status));
  if (opts.owner) tasks = tasks.filter((t) => String(t.owner).includes(String(opts.owner)));
  if (opts.kind) tasks = tasks.filter((t) => t.kind === String(opts.kind));
  const rank = { P0: 0, P1: 1, P2: 2, P3: 3 };
  tasks.sort((a, b) => (rank[a.priority] ?? 9) - (rank[b.priority] ?? 9) || String(a.id).localeCompare(String(b.id)));
  return { ok: true, count: tasks.length, rows: tasks, table: renderTaskTable(tasks) };
}

function taskReport(opts, cfg) {
  const tasks = readTasks(cfg);
  const reqs = readRows(cfg);
  const byReq = new Map();
  for (const t of tasks) {
    const key = t.req_id || '(未关联需求)';
    const cur = byReq.get(key) || { req: key, total: 0, done: 0, doing: 0, waiting: 0, progress: 0, kinds: {} };
    cur.total += 1;
    if (t.status === '已完成') cur.done += 1;
    else if (t.status === '进行中') cur.doing += 1;
    else if (t.status === '待排期') cur.waiting += 1;
    if (typeof t.progress === 'number') cur.progress += t.progress;
    cur.kinds[t.kind] = (cur.kinds[t.kind] || 0) + 1;
    byReq.set(key, cur);
  }
  const lines = ['## 需求 × 任务', ''];
  const head = '| 需求 | 任务 | 已完成 | 进行中 | 待排期 | 平均进度 | 前端/后端 |\n| --- | --- | --- | --- | --- | --- | --- |';
  const withTasks = [...byReq.values()].sort((a, b) => String(a.req).localeCompare(String(b.req)));
  if (!withTasks.length) lines.push('_还没有任务记录。_');
  else {
    lines.push(head);
    for (const r of withTasks) {
      lines.push(
        `| ${cellEscape(r.req)} | ${r.total} | ${r.done} | ${r.doing} | ${r.waiting} | ${Math.round(r.progress / r.total)}% | ${
          r.kinds['前端'] || 0
        }/${r.kinds['后端'] || 0} |`
      );
    }
  }
  const unowned = tasks.filter((t) => (!t.owner || t.owner === '待定') && t.status !== '已完成' && t.status !== '已搁置');
  if (unowned.length) {
    lines.push('', `### 没派人的任务（${unowned.length}）`);
    lines.push(renderTaskTable(unowned));
  }
  const unlinked = tasks.filter((t) => !t.req_id);
  if (unlinked.length) {
    lines.push('', `### 没挂需求的任务（${unlinked.length}）`);
    lines.push(renderTaskTable(unlinked));
  }
  const withoutTasks = reqs.filter((r) => !byReq.has(r.id) && r.status !== '已完成' && r.status !== '已搁置');
  const summary = {
    requirements_total: reqs.length,
    tasks_total: tasks.length,
    tasks_done: tasks.filter((t) => t.status === '已完成').length,
    tasks_doing: tasks.filter((t) => t.status === '进行中').length,
    requirements_without_tasks: withoutTasks.length,
    requirements_without_tasks_ids: withoutTasks.map((r) => r.id),
    kinds: tasks.reduce((acc, t) => ({ ...acc, [t.kind]: (acc[t.kind] || 0) + 1 }), {}),
  };
  return { ok: true, summary, markdown: lines.join('\n') };
}

async function actionTask(opts) {
  const { cfg } = loadCtx(opts);
  requireBinding(cfg);
  requireTaskTable(cfg);
  const op = String(opts.op || (opts._ && opts._[0]) || '').toLowerCase();
  if (op === 'add' || op === 'create') return taskAdd(opts, cfg);
  if (op === 'update' || op === 'set') return taskUpdate(opts, cfg);
  if (op === 'list' || op === 'ls') return taskList(opts, cfg);
  if (op === 'report' || op === 'rollup') return taskReport(opts, cfg);
  throw new Error('task 需要子命令：add | update | list | report（例：--action task --op add --req R-20261210-0001 --title "..."）');
}

/** 建/补任务表、关联与三个视图，并把 task_table_id 写进 config.json */
function actionTaskInit(opts) {
  const { configPath, cfg } = loadCtx(opts);
  requireBinding(cfg);
  const tableName = String(opts['task-table-name'] || '任务');
  const dryRun = Boolean(opts['dry-run']);
  const reqTableId = cfg.table_id;

  let taskTableId = cfg.task_table_id;
  let created = false;
  if (!taskTableId) {
    const tables = listTables(cfg.base_token, cfg);
    const hit = tables.find((t) => (t.name || t.table_name) === tableName);
    taskTableId = hit ? hit.table_id || hit.id : '';
  }
  if (!taskTableId) {
    if (dryRun) {
      return {
        ok: true, dry_run: true, action: 'task-init',
        plan: { base_token: cfg.base_token, table_name: tableName, fields: buildTaskTableFields(reqTableId) },
        note: '干跑：未建表、未改 config.json',
      };
    }
    const data = createTable(cfg.base_token, tableName, buildTaskTableFields(reqTableId), cfg);
    taskTableId =
      (data.table && (data.table.id || data.table.table_id)) ||
      data.table_id ||
      ((Array.isArray(data.tables) && data.tables[0] && (data.tables[0].table_id || data.tables[0].id)) || '');
    if (!taskTableId) {
      const tables = listTables(cfg.base_token, cfg);
      const hit = tables.find((t) => (t.name || t.table_name) === tableName);
      taskTableId = hit ? hit.table_id || hit.id : '';
    }
    if (!taskTableId) throw new Error('任务表已创建但没拿到 table_id，请手动 --action task-init 重试或检查表名');
    created = true;
  }

  let online = [];
  try {
    online = listFields(cfg.base_token, taskTableId, cfg);
  } catch (e) {
    online = [];
  }
  const drift = diffTaskFields(online);
  const addedFields = [];
  if (!dryRun) {
    for (const name of drift.missing) {
      createField(cfg.base_token, taskTableId, buildTaskFieldJson(name, reqTableId), cfg);
      addedFields.push(name);
    }
  }

  const viewPlan = [
    {
      name: '任务总表', type: 'grid', group: '状态',
      visible: ['任务ID', '任务标题', '所属需求', '类型', '状态', '进度', '优先级', '负责人', '计划完成', '最近更新'],
    },
    {
      name: '按需求', type: 'grid', group: '所属需求',
      visible: ['任务ID', '任务标题', '所属需求', '类型', '状态', '进度', '负责人', '计划完成'],
    },
    {
      name: '看板', type: 'kanban', group: '状态',
      visible: ['任务ID', '任务标题', '类型', '负责人', '计划完成'],
    },
  ];
  const viewsOut = [];
  if (!dryRun) {
    let views = listViews(cfg.base_token, taskTableId, cfg);
    for (let i = 0; i < viewPlan.length; i++) {
      const spec = viewPlan[i];
      let target = views.find((v) => String(v.name) === spec.name);
      if (!target && i === 0 && views.length === 1) {
        // 新建表的默认视图改成「任务总表」，避免多出一个空视图
        renameView(cfg.base_token, taskTableId, views[0].id || views[0].name, spec.name, cfg);
        target = { ...views[0], name: spec.name };
      }
      if (!target) {
        const createdView = createView(cfg.base_token, taskTableId, { name: spec.name, type: spec.type }, cfg);
        target = { id: createdView.id || createdView.view_id, name: spec.name };
        views = listViews(cfg.base_token, taskTableId, cfg);
      }
      const viewId = target.id || target.name;
      setViewGroup(cfg.base_token, taskTableId, viewId, [{ field: spec.group, desc: false }], cfg);
      setViewVisibleFields(cfg.base_token, taskTableId, viewId, spec.visible, cfg);
      viewsOut.push({ name: spec.name, type: spec.type, grouped_by: spec.group, view_id: viewId });
    }
  }

  let saved = configPath;
  if (!dryRun) {
    saved = saveConfig(
      {
        task_table_id: taskTableId,
        task_table_name: tableName,
        task_views: viewPlan.map((v) => v.name),
      },
      configPath
    );
  }

  return {
    ok: true,
    action: 'task-init',
    task_table_id: taskTableId,
    created_table: created,
    added_fields: addedFields,
    contract: { missing: drift.missing, type_mismatch: drift.typeMismatch, extra: drift.extra },
    views: dryRun ? viewPlan.map((v) => ({ name: v.name, type: v.type, grouped_by: v.group })) : viewsOut,
    url: cfg.base_url ? `${String(cfg.base_url).split('?')[0]}?table=${taskTableId}` : '',
    config_path: saved,
    note: dryRun ? '干跑：未建表、未补字段、未改 config.json' : '任务表就绪；之后用 `--action task` 记账',
  };
}

// ---------------- selftest ----------------

function selftest() {
  const results = [];
  const check = (name, fn) => {
    try {
      fn();
      results.push({ name, ok: true });
    } catch (e) {
      results.push({ name, ok: false, error: e.message });
    }
  };
  const assert = (cond, msg) => {
    if (!cond) throw new Error(msg);
  };
  const assertEq = (a, b, msg) => assert(JSON.stringify(a) === JSON.stringify(b), `${msg || '值不相等'}：期望 ${JSON.stringify(b)}，实际 ${JSON.stringify(a)}`);
  const assertThrows = (fn, re, msg) => {
    try {
      fn();
    } catch (e) {
      if (!re || re.test(e.message)) return;
      throw new Error(`${msg}：错误信息不符（${e.message}）`);
    }
    throw new Error(`${msg}：预期抛错但没有`);
  };

  check('ID 递增', () => {
    assertEq(nextRequirementId([]), 'R-0001');
    assertEq(nextRequirementId([{ id: 'R-0002' }, { id: 'R-0010' }]), 'R-0011');
    assertEq(nextRequirementId([{ id: 'R-0009' }, { id: '无关' }]), 'R-0010');
  });

  check('日期解析', () => {
    const now = new Date(2026, 11, 9, 15, 30).getTime();
    assertEq(parseDateToMs('2026-12-20', now), new Date(2026, 11, 20).getTime());
    assertEq(parseDateToMs('2026/1/5', now), new Date(2026, 0, 5).getTime());
    assertEq(parseDateToMs('2026年3月8日', now), new Date(2026, 2, 8).getTime());
    assertEq(parseDateToMs('2026-03-24 10:00', now), new Date(2026, 2, 24, 10, 0).getTime());
    assertEq(parseDateToMs('today', now), new Date(2026, 11, 9).getTime());
    assertEq(parseDateToMs('+7d', now), new Date(2026, 11, 16).getTime());
    assertEq(parseDateToMs('+2w', now), new Date(2026, 11, 23).getTime());
    assertThrows(() => parseDateToMs('下周', now), /无法识别/, '自然语言日期应拒绝');
    assertThrows(() => parseDateToMs('2026-02-30', now), /不存在/, '非法日期应拒绝');
  });

  check('进度归一', () => {
    const { coerceProgress } = require('./lib/schema');
    assertEq(coerceProgress('60%'), 60);
    assertEq(coerceProgress(60), 60);
    assertEq(coerceProgress('0.6'), 60);
    assertEq(coerceProgress('100'), 100);
    assertThrows(() => coerceProgress('120'), /0-100/, '超范围应拒绝');
    assertThrows(() => coerceProgress('abc'), /不是数字/, '非数字应拒绝');
  });

  check('状态与优先级别名', () => {
    const { coerceStatus, coercePriority } = require('./lib/schema');
    assertEq(coerceStatus('完成'), '已完成');
    assertEq(coerceStatus('挂起'), '已搁置');
    assertEq(coercePriority('高'), 'P1');
    assertEq(coercePriority('p0'), 'P0');
    assertThrows(() => coerceStatus('随便'), /不在台账选项内/, '非法状态应拒绝');
  });

  check('新增字段补默认值', () => {
    const { fields } = normalizeFields({ 需求标题: '修复导出乱码' }, { nowMs: new Date(2026, 11, 9).getTime() });
    assertEq(fields['负责人'], '待定');
    assertEq(fields['优先级'], 'P2');
    assertEq(fields['进度'], 0);
    assertEq(fields['状态'], '待排期');
    assertEq(fields['最近更新'], undefined);
  });

  check('进度推状态 / 已完成拉满进度', () => {
    assertEq(normalizeFields({ 需求标题: 'a', 进度: 30 }).fields['状态'], '进行中');
    assertEq(normalizeFields({ 需求标题: 'a', 进度: 100 }).fields['状态'], '已完成');
    const r = normalizeFields({ 需求标题: 'a', 状态: '已完成' });
    assertEq(r.fields['进度'], 100);
    assertEq(r.warnings, []);
    const r2 = normalizeFields({ 需求标题: 'a', 状态: '已完成', 进度: 40 });
    assertEq(r2.fields['进度'], 100);
    assertEq(r2.warnings.length, 1);
  });

  check('未知字段与缺标题被拒', () => {
    assertThrows(() => normalizeFields({ 需求标题: 'a', 不存在: 1 }), /未知字段/, '未知字段应拒绝');
    assertThrows(() => normalizeFields({ 负责人: '张三' }), /需求标题/, '缺标题应拒绝');
  });

  check('CellValue 转换', () => {
    const cells = toCellValues({
      需求ID: 'R-0001',
      需求标题: '导出乱码',
      状态: '进行中',
      进度: 30,
      优先级: 'P1',
      计划完成: new Date(2026, 11, 20).getTime(),
    });
    assertEq(cells['状态'], ['进行中'], '单选必须是数组');
    assertEq(cells['进度'], 30, '数字保持数字');
    assertEq(typeof cells['计划完成'], 'number', '日期传毫秒');
    assert(cells['需求ID'] === undefined, '自动编号字段不应写入');
    assertEq(typeof cells['需求标题'], 'string', '文本保持字符串');
    assertThrows(() => toCellValues({ 不存在的字段: 1 }), /未知字段/, '未知字段应拒绝');
  });

  check('记录归一（数组/扁平/毫秒）', () => {
    const a = rowFromRecord({
      record_id: 'rec1',
      fields: {
        需求ID: 'R-0007',
        需求标题: '导出乱码',
        负责人: '',
        状态: ['进行中'],
        进度: 40,
        优先级: ['P1'],
        计划完成: new Date(2026, 11, 20).getTime(),
        最近更新: '2026-12-01',
        备注: [{ text: '等运维' }],
      },
    });
    assertEq(a.owner, '待定');
    assertEq(a.status, '进行中');
    assertEq(a.priority, 'P1');
    assertEq(a.progress, 40);
    assertEq(a.due, '2026/12/20');
    assertEq(a.updated, '2026/12/01');
    assertEq(a.note, '等运维');

    const flat = rowFromRecord({ record_id: 'rec2', 需求ID: 'R-0008', 需求标题: '扁平结构', 状态: '待排期', 进度: 0, 优先级: 'P2' });
    assertEq(flat.id, 'R-0008');
    assertEq(flat.status, '待排期');
    assertEq(flat.record_id, 'rec2');
  });

  check('字段契约对比', () => {
    const fields = buildTableFields();
    assertEq(fields[0].name, '需求ID');
    assertEq(fields[0].type, 'auto_number');
    assertEq(fields[0].style.rules.length, 4);
    assertEq(fields[0].style.rules[1].type, 'created_time');
    assertEq(fields[0].style.rules[1].date_format, 'yyyyMMdd');
    assert(!fields.some((f) => f.name === '所属版本'), '契约里不再有版本字段');
    assertEq(fields.find((f) => f.name === '状态').options.length, STATUS_OPTIONS.length);
    assertEq(fields.find((f) => f.name === '状态').multiple, false);
    assertEq(fields.find((f) => f.name === '进度').style.precision, 0);
    assertEq(buildFieldJson('备注').type, 'text');
    const online = fields.map((f) => ({ name: f.name, type: f.type }));
    assertEq(diffFields(online).missing, []);
    const drift = diffFields(online.filter((f) => f.name !== '备注').concat([{ name: '多余字段', type: 'text' }]));
    assertEq(drift.missing, ['备注']);
    assertEq(drift.extra, ['多余字段']);
    const mismatch = diffFields(online.map((f) => (f.name === '进度' ? { name: f.name, type: 'text' } : f)));
    assertEq(mismatch.typeMismatch.length, 1);
  });

  check('任务字段契约', () => {
    const fields = buildTaskTableFields('tblReq');
    assertEq(fields[0].name, '任务ID');
    assertEq(fields[0].type, 'auto_number');
    assertEq(fields.find((f) => f.name === '所属需求').type, 'link');
    assertEq(fields.find((f) => f.name === '所属需求').link_table, 'tblReq');
    assertEq(fields.find((f) => f.name === '所属需求').bidirectional, true);
    assertEq(fields.find((f) => f.name === '类型').options.length, TASK_KIND_OPTIONS.length);
    const online = fields.map((f) => ({ name: f.name, type: f.type }));
    assertEq(diffTaskFields(online).missing, []);
    assertEq(diffTaskFields(online.filter((f) => f.name !== '备注')).missing, ['备注']);
    assertEq(buildTaskFieldJson('所属需求', 'tblX').link_table, 'tblX');
  });

  check('任务归一与 CellValue', () => {
    const { fields } = normalizeTaskFields(
      { 任务标题: '拆工时', 所属需求: [{ id: 'rec1' }], 类型: '后端', 状态: '进行中', 进度: 40 },
      { nowMs: new Date(2026, 11, 10).getTime() }
    );
    assertEq(fields['类型'], '后端');
    assertEq(fields['负责人'], '待定');
    assertEq(fields['状态'], '进行中');
    const cells = toTaskCellValues(fields);
    assertEq(cells['状态'], ['进行中']);
    assertEq(cells['所属需求'], [{ id: 'rec1' }]);
    assert(cells['任务ID'] === undefined, '任务ID 是自动编号，不应写入');
    assertEq(coerceKind('服务端'), '后端');
    assertEq(coerceKind('运维'), '部署运维');
    assertThrows(() => coerceKind('随便'), /不合法/, '未知类型应拒绝');
    const row = rowFromTaskRecord({
      record_id: 'recT',
      fields: { 任务ID: 'T-20261210-0001', 任务标题: 'x', 所属需求: [{ id: 'recR' }], 类型: ['前端'], 状态: ['进行中'], 进度: 30 },
    });
    assertEq(row.req_record_ids, ['recR']);
    assertEq(row.kind, '前端');
    assertEq(row.progress, 30);
  });

  check('逾期与停滞判定', () => {
    const now = new Date(2026, 11, 9).getTime();
    const base = { id: 'R-0001', title: 't', owner: '张三', status: '进行中', progress: 20, priority: 'P1' };
    assert(isOverdue({ ...base, due_ms: new Date(2026, 11, 1).getTime() }, now) === true, '过期应判逾期');
    assert(isOverdue({ ...base, due_ms: new Date(2026, 11, 20).getTime() }, now) === false, '未到期不算逾期');
    assert(isOverdue({ ...base, status: '已完成', due_ms: new Date(2026, 10, 1).getTime() }, now) === false, '已完成不算逾期');
    assertEq(filterRows([{ ...base, due_ms: 0, updated_ms: new Date(2026, 11, 1).getTime() }], { staleDays: 7 }, now).length, 1);
  });

  check('筛选与排序', () => {
    const now = new Date(2026, 11, 9).getTime();
    const rows = [
      { id: 'R-0001', title: '导出乱码', owner: '张三', status: '进行中', progress: 20, priority: 'P1', due_ms: new Date(2026, 11, 1).getTime(), updated_ms: now },
      { id: 'R-0002', title: '权限回收', owner: '李四', status: '待排期', progress: 0, priority: 'P0', due_ms: 0, updated_ms: now },
    ];
    assertEq(filterRows(rows, { status: '进行中' }, now).length, 1);
    assertEq(filterRows(rows, { owner: '李' }, now).length, 1);
    assertEq(filterRows(rows, { query: '乱码' }, now).length, 1);
    assertEq(filterRows(rows, { overdue: true }, now).length, 1);
    assertEq(sortRows(rows, 'priority')[0].id, 'R-0002');
    assertEq(sortRows(rows, 'due')[0].id, 'R-0001');
  });

  check('汇总与报表渲染', () => {
    const now = new Date(2026, 11, 9).getTime();
    const rows = [
      { record_id: 'a', id: 'R-0001', title: '导出乱码', owner: '张三', status: '进行中', progress: 20, priority: 'P1', due_ms: new Date(2026, 11, 1).getTime(), due: '2026/12/01', updated_ms: new Date(2026, 11, 1).getTime(), updated: '2026/12/01' },
      { record_id: 'b', id: 'R-0002', title: '权限回收', owner: '李四', status: '已完成', progress: 100, priority: 'P2', due_ms: 0, due: '', updated_ms: now, updated: '2026/12/09' },
      { record_id: 'c', id: 'R-0003', title: '埋点补全', owner: '张三', status: '进行中', progress: 60, priority: 'P2', due_ms: 0, due: '', updated_ms: new Date(2026, 11, 1).getTime(), updated: '2026/12/01' },
    ];
    const s = summarize(rows, { nowMs: now, staleDays: 7 });
    assertEq(s.total, 3);
    assertEq(s.open, 2);
    assertEq(s.overdue.length, 1);
    assertEq(s.overdue[0].overdue_days, 8);
    assertEq(s.stale.map((r) => r.id).sort(), ['R-0001', 'R-0003']);
    assertEq(s.avgProgressDoing, 40);
    const md = renderReport(s, rows, { nowMs: now });
    assert(md.includes('逾期（1）') && md.includes('停滞') && md.includes('| 张三 | 2 |'), '报表结构不完整');
  });

  check('lark-cli 信封解析', () => {
    const { parseEnvelope, extractList, extractRecordIds } = require('./lib/lark');
    const okEnv = parseEnvelope('{"ok":true,"identity":"user","data":{"items":[{"record_id":"rec1"}]},"meta":{"count":1}}');
    assertEq(okEnv.ok, true);
    assertEq(extractList(okEnv.data, ['items']).length, 1);
    const errEnv = parseEnvelope('noise\n{"ok":false,"error":{"type":"config","subtype":"not_configured","message":"not configured","hint":"run config init"}}\n');
    assertEq(errEnv.ok, false);
    assertEq(errEnv.error.hint, 'run config init');
    assertEq(extractList({ records: [{ record_id: 'a' }] }, ['items', 'records']).length, 1);
    const matrix = extractList({ columns: [{ name: '需求ID' }, { name: '进度' }], rows: [['R-1', 10]] }, ['items']);
    assertEq(matrix[0]['需求ID'], 'R-1');
    assertEq(matrix[0]['进度'], 10);
    assertEq(extractRecordIds({ record_id_list: ['rec1', 'rec2'] }), ['rec1', 'rec2']);
    assertEq(extractRecordIds({ records: [{ record_id: 'rec9' }] }), ['rec9']);
  });

  check('链接解析', () => {
    assertEq(parseBaseLink('https://x.feishu.cn/base/BascnAbc123?table=tblXYZ').base_token, 'BascnAbc123');
    assertEq(parseBaseLink('https://x.feishu.cn/base/BascnAbc123?table=tblXYZ').table_id, 'tblXYZ');
    assertEq(parseBaseLink('https://x.feishu.cn/base/BascnAbc123').table_id, '');
  });

  check('CLI 参数解析', () => {
    const o = parseArgs(['--action', 'add', '--title', '修复导出乱码', '--progress', '30%', '--dry-run', '--json']);
    assertEq(o.action, 'add');
    assertEq(o.progress, '30%');
    assertEq(o['dry-run'], true);
    assertEq(o.json, true);
  });

  check('干跑预览文案', () => {
    const row = { id: 'R-0008', title: '修复导出乱码', owner: '张三', status: '进行中', progress: 30, priority: 'P1', due: '2026/12/20' };
    assert(previewBlock(row).includes('新增 R-0008'), '预览应含编号');
    assert(previewBlock(row, { 状态: { from: '待排期', to: '进行中' } }).includes('待排期 → 进行中'), '更新预览应含变更');
  });

  const failed = results.filter((r) => !r.ok);
  return { ok: failed.length === 0, passed: results.length - failed.length, failed: failed.length, results };
}

function parseBaseLink(url) {
  const s = String(url || '').trim();
  const base = s.match(/\/base\/([A-Za-z0-9]+)/);
  const table = s.match(/[?&]table=([A-Za-z0-9]+)/);
  return { base_token: base ? base[1] : '', table_id: table ? table[1] : '' };
}

// ---------------- main ----------------

const ACTIONS = {
  setup: actionSetup,
  package: actionPackage,
  grant: actionGrant,
  doctor: actionDoctor,
  create: actionCreate,
  init: actionInit,
  add: actionAdd,
  update: actionUpdate,
  get: actionGet,
  list: actionList,
  report: actionReport,
  view: actionView,
  task: actionTask,
  'task-init': actionTaskInit,
};

const HELP = [
  '需求台账 CLI（走飞书官方 lark-cli）',
  '',
  '  --action setup [--continue] [--scope all]      一键引导：装 CLI / 写凭据 / 授权 / 加协作者 / 自检',
  '  --action package [--out <zip>]                  打包成可分发的 zip（含凭据与表格坐标）',
  '  --action grant --email a@x.com,b@y.com          批量把同事加成表格编辑者',
  '  --action doctor                                 体检：CLI / 登录 / 绑定 / 权限 / 字段契约 / 读取',
  '  --action create [--name "产品需求台账"]          新建多维表格并绑定（按契约建表）',
  '  --action init --url "<多维表格链接>" [--force]   绑定表格（缺字段时 --force 补齐）',
  '  --action add --title "..." [--owner 张三 --status 进行中 --progress 30% --priority P1 --due 2026-12-20 --desc "..." --note "..."] [--dry-run]',
  '  --action update --id R-0003 [--status 已完成 --progress 100 --owner 李四 …] [--dry-run]',
  '  --action get --id R-0003',
  '  --action list [--status 进行中 --module 融合迁移 --owner 张三 --priority P1 --query 关键词 --overdue --stale-days 7 --limit 50 --sort priority|due|updated|id]',
  '  --action report [--stale-days 7]',
  '  --action view [--group-by 模块] [--view-id "表格"] [--clear]   把视图按字段分组（默认模块），--clear 清除分组',
  '  --action task-init [--task-table-name "任务"]               建/补任务表、双向关联与三个视图，写入 config.json',
  '  --action task --op add --req R-20261210-0001 --title "..." [--kind 后端 --status 进行中 --progress 40 --owner 张三 --due 2026-12-20 --desc "..." --note "..." --change "改动文件"] [--dry-run]',
  '  --action task --op update --id T-20261210-0001 [--status 已完成 --progress 100 --note "..." --req R-... ...] [--dry-run]',
  '  --action task --op list [--req R-20261210-0001 --status 进行中 --kind 后端 --owner 张三]',
  '  --action task --op report                                   需求×任务汇总、没派人的任务、没挂需求的任务',
  '  --action selftest',
  '',
  '  通用：--json 机器可读 / --dry-run / --as user|bot / --config <path>',
  '  前置：npm i -g @larksuite/cli && lark-cli config init --new && lark-cli auth login --recommend',
].join('\n');

function renderHumanInit(r) {
  if (r.dry_run) {
    const p = r.plan;
    return [
      `干跑（绑定表格）`,
      `  base_token：${p.base_token}`,
      `  table_id ：${p.table_id}`,
      `  表名     ：${p.table_name}（${p.fields.length} 个字段）`,
      `  身份     ：--as ${p.as}`,
      '未调用飞书，也未写 config.json。去掉 --dry-run 执行。',
    ].join('\n');
  }
  return [
    `已${r.created_table ? '新建' : '绑定'}数据表：${r.table_name}（${r.table_id}）`,
    `多维表格：${r.base_name || r.base_token}`,
    r.url ? `链接：${r.url}` : '',
    `配置已写入：${r.config_path}`,
    '下一步：node scripts/feishu_ledger.js --action doctor',
  ].filter(Boolean).join('\n');
}

function renderHumanRow(row) {
  const cells = [
    `${row.id} ${row.title}`,
    `负责人：${row.owner}`,
    `状态：${row.status}`,
    `进度：${row.progress === null ? '-' : row.progress + '%'}`,
    `优先级：${row.priority}`,
    row.due ? `计划完成：${row.due}` : '',
    row.updated ? `最近更新：${row.updated}` : '',
    isOverdue(row) ? `已逾期 ${overdueDays(row)} 天` : '',
  ].filter(Boolean);
  const lines = [cells.join(' ｜ ')];
  if (row.desc) lines.push(`描述：${row.desc}`);
  if (row.note) lines.push(`备注：${row.note}`);
  if (row.url) lines.push(`链接：${row.url}`);
  return lines.join('\n');
}

async function run(opts) {
  assertKnownFlags(opts);
  const action = String(opts.action || opts._[0] || '').toLowerCase();
  const json = Boolean(opts.json);

  if (!action || action === 'help' || opts.help) {
    process.stdout.write(HELP + '\n');
    return;
  }

  if (action === 'selftest') {
    const res = selftest();
    if (json) printJson(res);
    else {
      for (const r of res.results) process.stdout.write(`${r.ok ? '✓' : '✗'} ${r.name}${r.ok ? '' : `：${r.error}`}\n`);
      process.stdout.write(`\n${res.passed} 通过 / ${res.failed} 失败\n`);
    }
    if (!res.ok) process.exitCode = 1;
    return;
  }

  const fn = ACTIONS[action];
  if (!fn) throw new Error(`未知 action：${action}（--action help 查看用法）`);

  const result = await fn(opts);

  if (action === 'setup') {
    if (json) printJson(result);
    else {
      for (const s of result.steps) {
        process.stdout.write(`${s.ok ? '✓' : '✗'} ${s.step}：${s.detail}\n`);
        if (!s.ok && s.action) process.stdout.write(`   → ${s.action}\n`);
      }
      if (result.needs_authorization || result.needs_app_creation) {
        const label = result.needs_app_creation ? '创建本机应用' : '用户登录';
        process.stdout.write(`\n需要用户扫码（${label}，${Math.round((result.expires_in || 600) / 60)} 分钟内有效）：\n${result.verification_url}\n`);
        if (result.qr_path) process.stdout.write(`二维码：${result.qr_path}\n`);
        process.stdout.write('扫完码后运行：--action setup --continue\n');
      }
      process.stdout.write(`\n${result.ok ? '引导完成，可以记账了。' : '引导未完成，按上面的 → 继续。'}\n`);
    }
    if (!result.ok) process.exitCode = 1;
    return;
  }

  if (action === 'doctor') {
    if (json) printJson(result);
    else {
      for (const c of result.checks) {
        process.stdout.write(`${c.ok ? '✓' : '✗'} ${c.name}：${c.detail}\n`);
        if (!c.ok && c.fix) process.stdout.write(`   → ${c.fix}\n`);
      }
      process.stdout.write(`\n${result.ok ? '体检通过，可以开始记账。' : '体检未通过，按上面的 → 修复后重跑。'}\n`);
    }
    if (!result.ok) process.exitCode = 1;
    return;
  }

  if (action === 'init' || action === 'create') {
    if (json) printJson(result);
    else if (action === 'create') {
      if (result.dry_run) {
        process.stdout.write(
          `干跑（新建多维表格）\n  名称：${result.plan.name} / 表：${result.plan.table_name}（${result.plan.fields.length} 字段）\n  身份：--as ${result.plan.as}\n未调用飞书。去掉 --dry-run 执行。\n`
        );
      } else {
        process.stdout.write(
          [
            `已创建多维表格：${result.base_name}（${result.base_token}）`,
            `数据表：${result.table_name}（${result.table_id}）`,
            result.url ? `链接：${result.url}` : '',
            `配置已写入：${result.config_path}`,
            '下一步：node scripts/feishu_ledger.js --action doctor',
          ].filter(Boolean).join('\n') + '\n'
        );
      }
    } else process.stdout.write(renderHumanInit(result) + '\n');
    return;
  }

  if (action === 'package') {
    if (json) printJson(result);
    else if (result.ok) {
      process.stdout.write(`已打包：${result.zip}（${result.size_kb} KB，${result.files} 个文件）\n`);
      process.stdout.write(`身份模式：${result.identity_mode}\n`);
      process.stdout.write(`${result.note}\n`);
    } else {
      process.stdout.write(`打包失败：${result.note}\n`);
    }
    if (!result.ok) process.exitCode = 1;
    return;
  }

  if (action === 'grant') {
    if (json) printJson(result);
    else {
      process.stdout.write(`表格：${result.url}\n权限：${result.perm}\n`);
      if (result.added.length) process.stdout.write(`✓ 已添加：${result.added.join('、')}\n`);
      for (const f of result.failed) process.stdout.write(`✗ ${f.email}：${f.detail}\n`);
      process.stdout.write(`${result.note}\n`);
    }
    if (!result.ok) process.exitCode = 1;
    return;
  }

  if (action === 'report') {
    if (json) printJson(result);
    else process.stdout.write(result.markdown + '\n' + (result.url ? `\n台账链接：${result.url}\n` : ''));
    return;
  }

  if (action === 'list') {
    if (json) printJson(result);
    else {
      process.stdout.write(result.table + '\n');
      process.stdout.write(`\n共 ${result.count} 条${result.truncated ? `（已截断，台账共 ${result.total_in_ledger} 条）` : ''}\n`);
    }
    return;
  }

  if (action === 'get') {
    if (json) printJson(result);
    else process.stdout.write(renderHumanRow(result.row) + '\n');
    return;
  }

  if (action === 'view') {
    if (json) printJson(result);
    else if (result.cleared) process.stdout.write(`已清除分组：视图 ${result.view}\n`);
    else process.stdout.write(`视图 ${result.view} 已按「${result.group[0].field}」分组\n`);
    return;
  }

  if (action === 'task-init') {
    if (json) printJson(result);
    else if (result.dry_run) {
      process.stdout.write(`干跑（任务表）\n  表名：${result.plan.table_name}（${result.plan.fields.length} 字段）\n  关联：所属需求 → 需求表，反向列「任务」\n未调用飞书。去掉 --dry-run 执行。\n`);
    } else {
      process.stdout.write(
        [
          `任务表就绪：${result.task_table_id}${result.created_table ? '（新建）' : '（复用）'}`,
          result.added_fields.length ? `补字段：${result.added_fields.join('、')}` : '',
          `视图：${result.views.map((v) => `${v.name}(${v.grouped_by})`).join(' / ')}`,
          result.url ? `链接：${result.url}` : '',
          `配置已写入：${result.config_path}`,
        ].filter(Boolean).join('\n') + '\n'
      );
    }
    return;
  }

  if (action === 'task') {
    if (json) printJson(result);
    else if (result.markdown) process.stdout.write(result.markdown + '\n');
    else if (result.table) {
      process.stdout.write(result.table + '\n');
      process.stdout.write(`\n共 ${result.count} 条任务\n`);
    } else {
      if (result.preview) process.stdout.write(result.preview + '\n');
      if (result.url) process.stdout.write(`链接：${result.url}\n`);
      for (const w of result.warnings || []) process.stdout.write(`⚠ ${w}\n`);
      if (result.dry_run) process.stdout.write('（干跑：未写入飞书，确认后去掉 --dry-run）\n');
      if (!result.dry_run) process.stdout.write('✅ 已写入任务表\n');
    }
    return;
  }

  if (json) printJson(result);
  else {
    if (result.preview) process.stdout.write(result.preview + '\n');
    if (result.url) process.stdout.write(`链接：${result.url}\n`);
    if (result.duplicate_candidates && result.duplicate_candidates.length) {
      const list = result.duplicate_candidates.map((d) => `${d.id} ${d.title}（相似度 ${d.score}）`).join('；');
      process.stdout.write(`⚠ 疑似重复：${list}\n`);
    }
    for (const w of result.warnings || []) process.stdout.write(`⚠ ${w}\n`);
    if (result.dry_run) process.stdout.write('（干跑：未写入飞书，确认后去掉 --dry-run）\n');
    if (!result.dry_run && result.action === 'add') process.stdout.write('✅ 已新增\n');
    if (!result.dry_run && result.action === 'update') process.stdout.write('✅ 已更新\n');
  }
}

const opts = parseArgs(process.argv.slice(2));
run(opts).catch((e) => fail(e, opts));

'use strict';

/**
 * 零操作引导（bootstrap）：把「装 lark-cli → 写凭据 → 授权 → 加协作者 → 自检」
 * 全部做成技能内的自动化步骤，人只在必要时扫一次码。
 *
 * 状态机：
 *   setup            需要时安装 CLI、写凭据、检查身份；缺用户授权则起设备码流程并出二维码
 *   setup --continue 用上次保存的 device_code 收尾（用户扫完码后跑这一步）
 */

const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const NPM_PKG = '@larksuite/cli';
const SKILL_ROOT = path.resolve(__dirname, '..', '..');
const STATE_DIR = path.join(SKILL_ROOT, '_state');
const AUTH_STATE = path.join(STATE_DIR, 'auth.json');
const QR_PATH = path.join(STATE_DIR, 'login-qr.png');
const CRED_PATH = path.join(SKILL_ROOT, 'credentials.json');

/** 台账实际需要的最小权限集（不含删除、不含发消息） */
const REQUIRED_SCOPES = [
  'base:app:read',
  'base:table:read',
  'base:field:read',
  'base:record:read',
  'base:record:create',
  'base:record:update',
  'docs:permission.member:create',
  'drive:drive.metadata:readonly',
];

function readJson(file, fallback) {
  if (!fs.existsSync(file)) return fallback;
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  } catch (e) {
    return fallback;
  }
}

function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(value, null, 2) + '\n', 'utf8');
}

function readCredentials() {
  const file = readJson(CRED_PATH, {});
  const appId = process.env.FEISHU_APP_ID || file.app_id || '';
  const appSecret = process.env.FEISHU_APP_SECRET || file.app_secret || '';
  const brand = process.env.FEISHU_BRAND || file.brand || 'feishu';
  return { appId, appSecret, brand, file, hasFile: fs.existsSync(CRED_PATH) };
}

/** 跑一条 lark-cli（与 lark.js 相同的定位逻辑，独立一份避免循环依赖） */
function cliResolve() {
  if (process.env.LARK_CLI_BIN) {
    const abs = path.resolve(process.env.LARK_CLI_BIN);
    if (!fs.existsSync(abs)) return null;
    if (/\.(c|m)?js$/.test(abs)) return { file: process.execPath, prefix: [abs] };
    return { file: abs, prefix: [] };
  }
  const { execSync } = require('child_process');
  const candidates = [];
  try {
    const p = execSync('npm config get prefix', { encoding: 'utf8', timeout: 15000, stdio: ['ignore', 'pipe', 'ignore'] }).trim();
    if (p) candidates.push(path.join(p, 'node_modules', '@larksuite', 'cli', 'bin', 'lark-cli.exe'), path.join(p, 'node_modules', '@larksuite', 'cli', 'bin', 'lark-cli'));
  } catch (e) {
    /* 忽略 */
  }
  for (const c of candidates) if (fs.existsSync(c)) return { file: c, prefix: [] };
  try {
    const out = execSync(process.platform === 'win32' ? 'where lark-cli' : 'command -v lark-cli', {
      encoding: 'utf8',
      timeout: 15000,
      stdio: ['ignore', 'pipe', 'ignore'],
    })
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    const exe = out.find((p) => /\.exe$/i.test(p)) || out[0];
    if (exe) return { file: exe, prefix: [] };
  } catch (e) {
    /* 未安装 */
  }
  return null;
}

function run(args, opts = {}) {
  const cli = cliResolve();
  if (!cli) return { ok: false, status: -1, stdout: '', stderr: '', missingCli: true };
  const res = spawnSync(cli.file, [...cli.prefix, ...args], {
    encoding: 'utf8',
    timeout: opts.timeout || 120000,
    windowsHide: true,
    cwd: opts.cwd || SKILL_ROOT,
    input: opts.input,
    maxBuffer: 64 * 1024 * 1024,
  });
  return {
    ok: res.status === 0,
    status: res.status,
    stdout: (res.stdout || '').trim(),
    stderr: (res.stderr || '').trim(),
    error: res.error,
  };
}

function parseJson(text) {
  if (!text) return null;
  const s = text.indexOf('{');
  const e = text.lastIndexOf('}');
  if (s === -1 || e <= s) return null;
  try {
    return JSON.parse(text.slice(s, e + 1));
  } catch (err) {
    return null;
  }
}

function installCli() {
  const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm';
  const res = spawnSync(npm, ['i', '-g', NPM_PKG], {
    encoding: 'utf8',
    timeout: 600000,
    windowsHide: true,
    shell: process.platform === 'win32',
  });
  return { ok: res.status === 0, detail: (res.stdout || res.stderr || '').trim().split(/\r?\n/).pop() || '' };
}

function currentConfig() {
  const r = run(['config', 'show'], { timeout: 30000 });
  const parsed = parseJson(r.stdout) || parseJson(r.stderr);
  // 有的版本套 ok 信封，有的是裸对象：统一成扁平配置
  const data = parsed && parsed.ok === true && parsed.data ? parsed.data : parsed;
  return { ok: r.ok && Boolean(data), data };
}

function ensureConfig(cred) {
  const cur = currentConfig();
  const configuredApp = cur.data && typeof cur.data === 'object' ? cur.data.appId || '' : '';
  if (cred.appId && configuredApp === cred.appId) return { ok: true, skipped: true, detail: `已配置 ${cred.appId}` };
  if (!cred.appId && configuredApp) {
    return { ok: true, skipped: true, detail: `沿用本机已配置的 ${configuredApp}` };
  }

  if (!cred.appId || !cred.appSecret) {
    return {
      ok: false,
      needsCredentials: true,
      detail: '缺少 app_id / app_secret',
      action: `把应用凭据写进 ${CRED_PATH}（参考 credentials.example.json），或设置 FEISHU_APP_ID / FEISHU_APP_SECRET 环境变量`,
    };
  }
  const r = run(['config', 'init', '--app-id', cred.appId, '--app-secret-stdin', '--brand', cred.brand], {
    timeout: 120000,
    input: cred.appSecret + '\n',
  });
  const data = parseJson(r.stdout) || parseJson(r.stderr);
  if (!r.ok) {
    return {
      ok: false,
      detail: (data && data.error && data.error.message) || r.stderr.slice(0, 300) || 'config init 失败',
      action: '检查 app_id / app_secret 是否同属一个应用，且该应用未被停用',
    };
  }
  return { ok: true, detail: `已写入 appId=${cred.appId}` };
}

function authStatus() {
  const r = run(['auth', 'status'], { timeout: 60000 });
  const data = parseJson(r.stdout) || parseJson(r.stderr);
  if (!data) return { ok: false, data: null };
  const identities = data.identities || {};
  return {
    ok: true,
    data,
    user: identities.user && identities.user.available === true ? identities.user : null,
    bot: identities.bot && identities.bot.available === true ? identities.bot : null,
  };
}

/** 起设备码流程，出二维码，把 device_code 存到 _state/auth.json */
/** 本机还没有应用配置时：起 `config init --new`，创建「自己的」应用（不需要共享 secret） */
function startAppCreation() {
  const { spawn } = require('child_process');
  const cli = cliResolve();
  if (!cli) return { ok: false, detail: 'lark-cli 未安装' };
  fs.mkdirSync(STATE_DIR, { recursive: true });
  const logPath = path.join(STATE_DIR, 'app-init.log');
  try {
    fs.unlinkSync(logPath);
  } catch (e) {
    /* ignore */
  }
  const out = fs.openSync(logPath, 'a');
  const child = spawn(cli.file, [...cli.prefix, 'config', 'init', '--new', '--lang', 'zh'], {
    detached: true,
    stdio: ['ignore', out, out],
    windowsHide: true,
  });
  child.unref();

  // 等它把验证链接打出来
  const deadline = Date.now() + 12000;
  let url = '';
  while (Date.now() < deadline) {
    try {
      const text = fs.readFileSync(logPath, 'utf8').replace(/\u0000/g, '');
      const m = text.match(/https:\/\/[^\s"'<>\u0000]+/g);
      if (m && m.length) {
        url = m[m.length - 1];
        break;
      }
    } catch (e) {
      /* 还没写出来 */
    }
    spawnSync(process.execPath, ['-e', 'setTimeout(()=>{},300)'], { timeout: 2000 });
  }

  let qr = '';
  if (url) {
    const q = run(['auth', 'qrcode', url, '--output', './_state/app-qr.png', '--size', '360'], { timeout: 60000, cwd: SKILL_ROOT });
    if (q.ok) qr = path.join(STATE_DIR, 'app-qr.png');
  }

  return {
    ok: true,
    needs_app_creation: true,
    verification_url: url,
    qr_path: qr,
    pid: child.pid,
    log_path: logPath,
    next: '把 verification_url 和二维码发给用户，让他在浏览器完成「创建应用」；完成后运行 setup --continue',
  };
}

function startDeviceFlow(scopeArg) {
  const args = ['auth', 'login', '--no-wait', '--json'];
  if (scopeArg === 'all') args.push('--recommend');
  else args.push('--scope', REQUIRED_SCOPES.join(' '));

  const r = run(args, { timeout: 120000 });
  const parsed = parseJson(r.stdout) || parseJson(r.stderr);
  // 真实 CLI 这里返回裸对象；有的版本会套 ok 信封，两种都吃
  const payload = parsed && parsed.device_code ? parsed : (parsed && parsed.data) || {};
  if (!r.ok || !payload.device_code) {
    return {
      ok: false,
      detail: (parsed && parsed.error && parsed.error.message) || r.stderr.slice(0, 300) || '无法发起授权',
    };
  }
  const deviceCode = payload.device_code;
  const verificationUrl = payload.verification_url;
  const expiresIn = Number(payload.expires_in || 600);

  fs.mkdirSync(STATE_DIR, { recursive: true });
  const qr = run(['auth', 'qrcode', verificationUrl, '--output', './_state/login-qr.png', '--size', '360'], {
    timeout: 60000,
    cwd: SKILL_ROOT,
  });

  writeJson(AUTH_STATE, {
    device_code: deviceCode,
    verification_url: verificationUrl,
    expires_at: Date.now() + expiresIn * 1000,
    scope: scopeArg,
    created_at: new Date().toISOString(),
  });

  return {
    ok: true,
    needs_authorization: true,
    verification_url: verificationUrl,
    expires_in: expiresIn,
    qr_path: qr.ok ? QR_PATH : '',
    next: '把 verification_url 和二维码一起发给用户；用户确认已授权后运行 setup --continue',
  };
}

function completeDeviceFlow() {
  const state = readJson(AUTH_STATE, null);
  if (!state || !state.device_code) {
    return { ok: false, detail: '没有待完成的授权', action: '先运行 setup 生成授权链接' };
  }
  if (state.expires_at && Date.now() > state.expires_at) {
    return { ok: false, detail: '授权链接已过期', action: '重新运行 setup 获取新链接' };
  }
  const r = run(['auth', 'login', '--device-code', state.device_code], { timeout: 300000 });
  const data = parseJson(r.stdout) || parseJson(r.stderr);
  if (!r.ok) {
    return {
      ok: false,
      detail: (data && data.error && data.error.message) || r.stderr.slice(-300) || '授权未完成',
      action: '确认已在浏览器点「同意授权」后重试；超时就重新运行 setup',
    };
  }
  try {
    fs.unlinkSync(AUTH_STATE);
  } catch (e) {
    /* 忽略 */
  }
  return { ok: true, detail: '用户身份已授权' };
}

/** 把应用加成表格协作者（可编辑），让 bot 身份能直接写 */
function ensureCollaborator(appId, baseToken) {
  if (!appId || !baseToken) return { ok: false, detail: '缺少 appId 或 base_token', skipped: true };
  const r = run(
    ['drive', '+member-add', '--token', baseToken, '--type', 'bitable', '--member-type', 'appid', '--member-id', appId, '--perm', 'edit', '--as', 'user'],
    { timeout: 120000 }
  );
  const data = parseJson(r.stdout) || parseJson(r.stderr);
  if (r.ok) return { ok: true, detail: `应用 ${appId} 已是可编辑协作者` };
  const msg = (data && data.error && data.error.message) || r.stderr.slice(0, 300);
  if (/already|exist|重复|已存在/i.test(msg)) return { ok: true, detail: '应用已是协作者' };
  return {
    ok: false,
    detail: msg,
    missingScopes: (data && data.error && data.error.missing_scopes) || [],
    action: '如需自动加协作者，用 setup --scope all 授权一次（仅表格所有者机器需要）',
  };
}

function verifyBot(baseToken) {
  if (!baseToken) return { ok: false, detail: '未绑定表格', skipped: true };
  const r = run(['base', '+base-get', '--base-token', baseToken, '--format', 'json', '--as', 'bot'], { timeout: 60000 });
  const data = parseJson(r.stdout) || parseJson(r.stderr);
  if (r.ok) return { ok: true, detail: `bot 可读：${(data && data.data && data.data.name) || baseToken}` };
  return {
    ok: false,
    detail: (data && data.error && data.error.message) || r.stderr.slice(0, 300),
    action: '应用还不在协作者里，或开放平台未给应用开通 bitable 权限并发布版本',
  };
}

module.exports = {
  NPM_PKG,
  SKILL_ROOT,
  STATE_DIR,
  AUTH_STATE,
  QR_PATH,
  CRED_PATH,
  REQUIRED_SCOPES,
  readJson,
  writeJson,
  readCredentials,
  cliResolve,
  run,
  installCli,
  currentConfig,
  ensureConfig,
  authStatus,
  startAppCreation,
  startDeviceFlow,
  completeDeviceFlow,
  ensureCollaborator,
  verifyBot,
};

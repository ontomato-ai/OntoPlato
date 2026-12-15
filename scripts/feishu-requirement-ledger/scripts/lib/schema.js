'use strict';

/**
 * 台账字段契约（lark-cli 口径）。
 *
 * 字段定义用 lark-cli 的字段 JSON（type + name + 类型特有属性），
 * 单元格值用 lark-cli 的 CellValue 约定：
 *   text → "字符串"；select → ["选项"]；number → 12；datetime → 毫秒时间戳
 *
 * 本文件不联网、不跑子进程，供离线自测。
 */

/** 状态枚举（顺序即看板顺序） */
const STATUS_OPTIONS = ['待排期', '进行中', '待验收', '已完成', '已搁置'];
const PRIORITY_OPTIONS = ['P0', 'P1', 'P2', 'P3'];

const STATUS_DONE = '已完成';
const STATUS_SHELVED = '已搁置';

const ID_PATTERN = /^R-(\d{3,})$/;

const STATUS_ALIASES = {
  完成: STATUS_DONE,
  已完成: STATUS_DONE,
  做完: STATUS_DONE,
  已上线: STATUS_DONE,
  上线: STATUS_DONE,
  done: STATUS_DONE,
  进行: '进行中',
  进行中: '进行中',
  在做: '进行中',
  开发中: '进行中',
  doing: '进行中',
  待排期: '待排期',
  未开始: '待排期',
  排队: '待排期',
  待认领: '待排期',
  todo: '待排期',
  待验收: '待验收',
  验收中: '待验收',
  待评审: '待验收',
  待确认: '待验收',
  review: '待验收',
  搁置: STATUS_SHELVED,
  挂起: STATUS_SHELVED,
  暂停: STATUS_SHELVED,
  取消: STATUS_SHELVED,
  已搁置: STATUS_SHELVED,
};

const PRIORITY_ALIASES = { 紧急: 'P0', 最高: 'P0', 高: 'P1', 中: 'P2', 普通: 'P2', 低: 'P3', 不急: 'P3' };

/**
 * 字段契约。type 用 lark-cli 字段类型名。
 * 第一个字段是主字段（lark-cli: 首个 --fields 项即主字段）。
 */
const FIELDS = [
  {
    name: '需求ID',
    type: 'auto_number',
    style: {
      rules: [
        { type: 'text', text: 'R-' },
        { type: 'created_time', date_format: 'yyyyMMdd' },
        { type: 'text', text: '-' },
        { type: 'incremental_number', length: 4 },
      ],
    },
    desc: '飞书自动编号 R-20261209-0001，只读，不手填',
  },
  { name: '需求标题', type: 'text', desc: '一句话动宾短语，不写背景' },
  { name: '模块', type: 'text', desc: '功能模块/业务域，如 订单、支付、账号' },
  { name: '需求描述', type: 'text', desc: '背景 + 要什么 + 验收标准' },
  { name: '提出人', type: 'text', desc: '谁提的；未知留空' },
  { name: '负责人', type: 'text', desc: '一个人名；未定写「待定」' },
  {
    name: '状态',
    type: 'select',
    multiple: false,
    options: STATUS_OPTIONS.map((name) => ({ name })),
    desc: '待排期 / 进行中 / 待验收 / 已完成 / 已搁置',
  },
  {
    name: '进度',
    type: 'number',
    style: { type: 'plain', precision: 0, percentage: false, thousands_separator: false },
    desc: '0-100 整数（列即百分比）',
  },
  {
    name: '优先级',
    type: 'select',
    multiple: false,
    options: PRIORITY_OPTIONS.map((name) => ({ name })),
    desc: 'P0 最高，默认 P2',
  },
  { name: '计划完成', type: 'datetime', style: { format: 'yyyy/MM/dd' }, desc: '计划交付日期' },
  { name: '最近更新', type: 'datetime', style: { format: 'yyyy/MM/dd' }, desc: '每次写入自动置当天' },
  { name: '备注', type: 'text', desc: '阻塞原因、依赖、链接' },
  { name: '操作人', type: 'text', desc: '哪个同事/AI 写的（bot 身份写入时靠它追溯）' },
];

const FIELD_BY_NAME = new Map(FIELDS.map((f) => [f.name, f]));
const FIELD_NAMES = FIELDS.map((f) => f.name);

/** 飞书生成的只读字段类型：写入会被静默忽略，这里直接跳过 */
const READ_ONLY_TYPES = new Set([
  'auto_number',
  'created_at',
  'updated_at',
  'created_by',
  'updated_by',
  'formula',
  'lookup',
  'button',
]);

/** 任务类型：前端 / 后端 / 数据 / 算法模型 / 测试 / 部署运维 / 文档 */
const TASK_KIND_OPTIONS = ['前端', '后端', '数据', '算法模型', '测试', '部署运维', '文档'];

/**
 * 任务表契约。第一个字段是主字段。
 * 「所属需求」是 link 字段：建表时把 link_table 换成需求表 id，双向关联会在需求表生成「任务」列。
 */
const TASK_FIELDS = [
  {
    name: '任务ID',
    type: 'auto_number',
    style: {
      rules: [
        { type: 'text', text: 'T-' },
        { type: 'created_time', date_format: 'yyyyMMdd' },
        { type: 'text', text: '-' },
        { type: 'incremental_number', length: 4 },
      ],
    },
    desc: '飞书自动编号 T-20261210-0001，只读，不手填',
  },
  { name: '任务标题', type: 'text', desc: '一句话动宾短语' },
  { name: '所属需求', type: 'link', link_table: '__REQUIREMENT_TABLE__', desc: '关联到需求表的记录（双向）' },
  { name: '任务描述', type: 'text', desc: '做什么 + 完成标准' },
  {
    name: '类型',
    type: 'select',
    multiple: false,
    options: TASK_KIND_OPTIONS.map((name) => ({ name })),
    desc: '前端 / 后端 / 数据 / 算法模型 / 测试 / 部署运维 / 文档',
  },
  {
    name: '状态',
    type: 'select',
    multiple: false,
    options: STATUS_OPTIONS.map((name) => ({ name })),
    desc: '待排期 / 进行中 / 待验收 / 已完成 / 已搁置',
  },
  {
    name: '进度',
    type: 'number',
    style: { type: 'plain', precision: 0, percentage: false, thousands_separator: false },
    desc: '0-100 整数',
  },
  {
    name: '优先级',
    type: 'select',
    multiple: false,
    options: PRIORITY_OPTIONS.map((name) => ({ name })),
    desc: 'P0 最高，默认 P2',
  },
  { name: '负责人', type: 'text', desc: '未定写「待定」' },
  { name: '计划完成', type: 'datetime', style: { format: 'yyyy/MM/dd' }, desc: '计划交付日期' },
  { name: '最近更新', type: 'datetime', style: { format: 'yyyy/MM/dd' }, desc: '每次写入自动置当天' },
  { name: '备注', type: 'text', desc: '阻塞、依赖、链接' },
  { name: '关键改动', type: 'text', desc: '改动文件 / 接口，便于追溯' },
  { name: '操作人', type: 'text', desc: '哪个同事/AI 写的' },
];

const TASK_FIELD_BY_NAME = new Map(TASK_FIELDS.map((f) => [f.name, f]));
const TASK_FIELD_NAMES = TASK_FIELDS.map((f) => f.name);

const TASK_KIND_ALIASES = {
  前端: '前端',
  ui: '前端',
  界面: '前端',
  后端: '后端',
  服务端: '后端',
  接口: '后端',
  数据: '数据',
  数据集: '数据',
  算法: '算法模型',
  模型: '算法模型',
  算法模型: '算法模型',
  测试: '测试',
  qa: '测试',
  验证: '测试',
  部署: '部署运维',
  运维: '部署运维',
  部署运维: '部署运维',
  文档: '文档',
  说明书: '文档',
};

/** 建表用：lark-cli `+table-create --fields` */
function buildTableFields() {
  return FIELDS.map((f) => {
    const out = { type: f.type, name: f.name };
    if (f.options) out.options = f.options.map((o) => ({ ...o }));
    if (f.multiple !== undefined) out.multiple = f.multiple;
    if (f.style) out.style = { ...f.style };
    if (f.desc) out.description = f.desc;
    return out;
  });
}

/** 补字段用：lark-cli `+field-create --json` */
function buildFieldJson(name) {
  const def = FIELD_BY_NAME.get(name);
  if (!def) throw new Error(`未知字段 ${name}`);
  const out = { type: def.type, name: def.name };
  if (def.options) out.options = def.options.map((o) => ({ ...o }));
  if (def.multiple !== undefined) out.multiple = def.multiple;
  if (def.style) out.style = { ...def.style };
  if (def.desc) out.description = def.desc;
  return out;
}

/** 线上字段 vs 契约：返回缺失与类型不符（多余字段只提示不报错） */
function diffFields(online) {
  const byName = new Map((online || []).map((f) => [f.name || f.field_name, f]));
  const missing = [];
  const typeMismatch = [];
  const extra = [];
  for (const def of FIELDS) {
    const hit = byName.get(def.name);
    if (!hit) missing.push(def.name);
    else if (String(hit.type) !== def.type) typeMismatch.push(`${def.name}(线上 ${hit.type} ≠ 契约 ${def.type})`);
  }
  for (const name of byName.keys()) if (!FIELD_BY_NAME.has(name)) extra.push(name);
  return { missing, typeMismatch, extra };
}

function coerceStatus(value) {
  const raw = String(value ?? '').trim();
  if (!raw) return null;
  if (STATUS_OPTIONS.includes(raw)) return raw;
  const hit = STATUS_ALIASES[raw] || STATUS_ALIASES[raw.toLowerCase()];
  if (hit) return hit;
  throw new Error(`状态「${raw}」不在台账选项内，可选：${STATUS_OPTIONS.join(' / ')}`);
}

function coercePriority(value) {
  const raw = String(value ?? '').trim();
  if (!raw) return null;
  const upper = raw.toUpperCase();
  if (PRIORITY_OPTIONS.includes(upper)) return upper;
  const hit = PRIORITY_ALIASES[raw] || PRIORITY_ALIASES[upper];
  if (hit) return hit;
  throw new Error(`优先级「${raw}」不合法，可选：${PRIORITY_OPTIONS.join(' / ')}`);
}

/** 进度：60 / "60" / "60%" / 0.6，只允许 0-100 */
function coerceProgress(value) {
  if (value === null || value === undefined || value === '') return null;
  let n;
  if (typeof value === 'number') n = value;
  else {
    const s = String(value).trim().replace(/％/g, '%');
    const isPercent = s.endsWith('%');
    n = Number(isPercent ? s.slice(0, -1) : s);
    if (!isPercent && /^0?\.\d+$/.test(s) && n > 0 && n <= 1) n *= 100;
  }
  if (!Number.isFinite(n)) throw new Error(`进度「${value}」不是数字`);
  if (n < 0 || n > 100) throw new Error(`进度必须在 0-100 之间，收到 ${n}`);
  return Math.round(n);
}

function startOfLocalDay(ms) {
  const d = new Date(ms);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/** 日期：YYYY-MM-DD / YYYY/MM/DD / YYYY年MM月DD日 / today / +7d / +2w / "2026-03-24 10:00" / 毫秒 */
function parseDateToMs(value, nowMs = Date.now()) {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'number' && Number.isFinite(value)) return startOfLocalDay(value);
  const raw = String(value).trim();
  if (!raw) return null;
  if (raw === 'today' || raw === '今天') return startOfLocalDay(nowMs);
  if (raw === '明天') return startOfLocalDay(nowMs + 86400000);
  const rel = raw.toLowerCase().match(/^\+(\d+)([dw])$/);
  if (rel) {
    const n = Number(rel[1]);
    return startOfLocalDay(new Date(nowMs + (rel[2] === 'w' ? n * 7 : n) * 86400000).getTime());
  }
  const m = raw.match(/^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:\s+(\d{1,2}):(\d{2}))?$/);
  if (!m) throw new Error(`日期「${raw}」无法识别，请用 YYYY-MM-DD`);
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const dt = new Date(y, mo - 1, d, m[4] ? Number(m[4]) : 0, m[5] ? Number(m[5]) : 0);
  if (dt.getFullYear() !== y || dt.getMonth() !== mo - 1 || dt.getDate() !== d) throw new Error(`日期「${raw}」不存在`);
  return dt.getTime();
}

function formatMs(ms) {
  if (!ms) return '';
  const d = new Date(ms);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}/${p(d.getMonth() + 1)}/${p(d.getDate())}`;
}

/** 单元格值取纯文本（兼容字符串、数组、{text}/​{name}、select 数组） */
function cellText(value) {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return String(value);
  if (Array.isArray(value)) return value.map(cellText).filter(Boolean).join('、');
  if (typeof value === 'object') {
    if (typeof value.text === 'string') return value.text;
    if (typeof value.name === 'string') return value.name;
    if (typeof value.value === 'string') return value.value;
    return '';
  }
  return String(value);
}

/** select 单元格取值：可能是 ["进行中"] / [{name:"进行中"}] / "进行中" */
function cellSelect(value) {
  const first = Array.isArray(value) ? value[0] : value;
  return cellText(first).trim();
}

/** 日期单元格取值：毫秒、"2026-12-23T00:00:00.000+08:00"、"2026-03-24 10:00" 等 */
function cellDateMs(value) {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'number') return startOfLocalDay(value);
  const raw = String(value).trim();
  if (/^\d{10,13}$/.test(raw)) return startOfLocalDay(Number(raw));
  if (raw.includes('T')) {
    const ms = Date.parse(raw);
    if (Number.isFinite(ms)) return startOfLocalDay(ms);
  }
  try {
    return parseDateToMs(raw);
  } catch (e) {
    return null;
  }
}

/** 把台账行转成 lark-cli 的 CellValue */
function toCellValues(fields) {
  const out = {};
  for (const [name, value] of Object.entries(fields)) {
    const def = FIELD_BY_NAME.get(name);
    if (!def) throw new Error(`未知字段「${name}」`);
    if (value === null || value === undefined || value === '') continue;
    if (READ_ONLY_TYPES.has(def.type)) continue; // 自动编号等只读字段不写入
    if (def.type === 'select') out[name] = [String(value)];
    else if (def.type === 'number') out[name] = Number(value);
    else if (def.type === 'datetime') out[name] = Number(value);
    else out[name] = String(value);
  }
  return out;
}

/** lark-cli 记录 → 台账行。兼容 {record_id, fields:{}} 与扁平 {record_id, ...字段} */
function rowFromRecord(record) {
  const rec = record || {};
  const flat = rec.fields && typeof rec.fields === 'object' ? rec.fields : rec;
  const dueMs = cellDateMs(flat['计划完成']);
  const updMs = cellDateMs(flat['最近更新']);
  return {
    record_id: rec.record_id || rec.id || '',
    id: cellText(flat['需求ID']).trim(),
    title: cellText(flat['需求标题']).trim(),
    module: cellText(flat['模块']).trim(),
    desc: cellText(flat['需求描述']).trim(),
    requester: cellText(flat['提出人']).trim(),
    owner: cellText(flat['负责人']).trim() || '待定',
    status: cellSelect(flat['状态']) || '待排期',
    progress: (() => {
      try {
        return coerceProgress(flat['进度']);
      } catch (e) {
        return null;
      }
    })(),
    priority: cellSelect(flat['优先级']) || 'P2',
    due_ms: dueMs,
    due: formatMs(dueMs),
    updated_ms: updMs,
    updated: formatMs(updMs),
    note: cellText(flat['备注']).trim(),
    operator: cellText(flat['操作人']).trim(),
  };
}

/**
 * 取最大号 +1。仅在「需求ID」还是文本字段的旧表上用；
 * 现在契约里需求ID 是 auto_number，编号由飞书生成，新增流程不再调用。
 */
function nextRequirementId(rows) {
  let max = 0;
  for (const r of rows || []) {
    const m = String(r.id || '').match(ID_PATTERN);
    if (m) max = Math.max(max, Number(m[1]));
  }
  return `R-${String(max + 1).padStart(4, '0')}`;
}

function inferStatus(progress) {
  if (progress === null || progress === undefined) return null;
  if (progress <= 0) return '待排期';
  if (progress >= 100) return STATUS_DONE;
  return '进行中';
}

/**
 * 归一写入字段（表内统一用字段名 → 原始值，后续由 toCellValues 转 CellValue）。
 * @returns {{fields:object, warnings:string[]}}
 */
function normalizeFields(input, opts = {}) {
  const { partial = false, nowMs = Date.now() } = opts;
  const fields = {};
  const warnings = [];

  for (const [key, rawValue] of Object.entries(input || {})) {
    if (rawValue === undefined) continue;
    const def = FIELD_BY_NAME.get(key);
    if (!def) throw new Error(`未知字段「${key}」，可用字段：${FIELD_NAMES.join('、')}`);
    if (key === '最近更新') continue; // 由写入流程统一维护
    if (READ_ONLY_TYPES.has(def.type)) {
      warnings.push(`「${key}」由飞书自动生成，写入值已忽略`);
      continue;
    }
    if (def.type === 'select') {
      const v = key === '状态' ? coerceStatus(rawValue) : coercePriority(rawValue);
      if (v) fields[key] = v;
    } else if (def.type === 'number') {
      const v = coerceProgress(rawValue);
      if (v !== null) fields[key] = v;
    } else if (def.type === 'datetime') {
      const v = parseDateToMs(rawValue, nowMs);
      if (v !== null) fields[key] = v;
    } else {
      const v = cellText(rawValue).trim();
      if (v) fields[key] = v;
    }
  }

  const explicitProgress =
    input && input['进度'] !== undefined && input['进度'] !== null && String(input['进度']).trim() !== '';

  if (!partial) {
    if (!fields['需求标题']) throw new Error('新增需求必须提供「需求标题」');
    if (!fields['负责人']) fields['负责人'] = '待定';
    if (!fields['优先级']) fields['优先级'] = 'P2';
    if (!fields['状态']) fields['状态'] = inferStatus(fields['进度']) || '待排期';
    if (fields['进度'] === undefined) fields['进度'] = fields['状态'] === STATUS_DONE ? 100 : 0;
  }

  if (fields['状态'] === STATUS_DONE && fields['进度'] !== undefined && fields['进度'] < 100) {
    if (explicitProgress) warnings.push(`状态=已完成 但进度=${fields['进度']}，已按 100 写入`);
    fields['进度'] = 100;
  }
  if (partial && fields['状态'] === STATUS_DONE && fields['进度'] === undefined) fields['进度'] = 100;

  return { fields, warnings };
}

/** 干跑预览里的人类可读值 */
function describeFields(fields) {
  const out = {};
  for (const [k, v] of Object.entries(fields)) {
    const def = FIELD_BY_NAME.get(k);
    out[k] = def && def.type === 'datetime' ? formatMs(v) : v;
  }
  return out;
}

// ---------------- 任务表 ----------------

function coerceKind(value) {
  const raw = String(value ?? '').trim();
  if (!raw) return null;
  if (TASK_KIND_OPTIONS.includes(raw)) return raw;
  const hit = TASK_KIND_ALIASES[raw] || TASK_KIND_ALIASES[raw.toLowerCase()];
  if (hit) return hit;
  throw new Error(`任务类型「${raw}」不合法，可选：${TASK_KIND_OPTIONS.join(' / ')}`);
}

/** 建任务表 / 补字段用：link 字段需要需求表 id */
function buildTaskFieldJson(name, requirementTableId) {
  const def = TASK_FIELD_BY_NAME.get(name);
  if (!def) throw new Error(`未知任务字段 ${name}`);
  const out = { type: def.type, name: def.name };
  if (def.options) out.options = def.options.map((o) => ({ ...o }));
  if (def.multiple !== undefined) out.multiple = def.multiple;
  if (def.style) out.style = JSON.parse(JSON.stringify(def.style));
  if (def.desc) out.description = def.desc;
  if (def.type === 'link') {
    out.link_table = requirementTableId || def.link_table;
    out.bidirectional = true;
    out.bidirectional_link_field_name = '任务';
  }
  return out;
}

function buildTaskTableFields(requirementTableId) {
  return TASK_FIELDS.map((f) => buildTaskFieldJson(f.name, requirementTableId));
}

/** 任务表线上字段 vs 契约 */
function diffTaskFields(online) {
  const byName = new Map((online || []).map((f) => [f.name || f.field_name, f]));
  const missing = [];
  const typeMismatch = [];
  const extra = [];
  for (const def of TASK_FIELDS) {
    const hit = byName.get(def.name);
    if (!hit) missing.push(def.name);
    else if (String(hit.type) !== def.type) typeMismatch.push(`${def.name}(线上 ${hit.type} ≠ 契约 ${def.type})`);
  }
  for (const name of byName.keys()) if (!TASK_FIELD_BY_NAME.has(name)) extra.push(name);
  return { missing, typeMismatch, extra };
}

/**
 * 归一任务字段。link 字段（所属需求）直接传 [{id: record_id}]。
 * @returns {{fields:object, warnings:string[]}}
 */
function normalizeTaskFields(input, opts = {}) {
  const { partial = false, nowMs = Date.now() } = opts;
  const fields = {};
  const warnings = [];

  for (const [key, rawValue] of Object.entries(input || {})) {
    if (rawValue === undefined) continue;
    const def = TASK_FIELD_BY_NAME.get(key);
    if (!def) throw new Error(`未知任务字段「${key}」，可用字段：${TASK_FIELD_NAMES.join('、')}`);
    if (key === '最近更新') continue; // 由写入流程统一维护
    if (READ_ONLY_TYPES.has(def.type)) {
      warnings.push(`「${key}」由飞书自动生成，写入值已忽略`);
      continue;
    }
    if (def.type === 'link') {
      if (Array.isArray(rawValue) && rawValue.length) fields[key] = rawValue;
      continue;
    }
    if (def.type === 'select') {
      const v = key === '类型' ? coerceKind(rawValue) : key === '状态' ? coerceStatus(rawValue) : coercePriority(rawValue);
      if (v) fields[key] = v;
    } else if (def.type === 'number') {
      const v = coerceProgress(rawValue);
      if (v !== null) fields[key] = v;
    } else if (def.type === 'datetime') {
      const v = parseDateToMs(rawValue, nowMs);
      if (v !== null) fields[key] = v;
    } else {
      const v = cellText(rawValue).trim();
      if (v) fields[key] = v;
    }
  }

  const explicitProgress =
    input && input['进度'] !== undefined && input['进度'] !== null && String(input['进度']).trim() !== '';

  if (!partial) {
    if (!fields['任务标题']) throw new Error('新增任务必须提供「任务标题」');
    if (!fields['负责人']) fields['负责人'] = '待定';
    if (!fields['优先级']) fields['优先级'] = 'P2';
    if (!fields['状态']) fields['状态'] = inferStatus(fields['进度']) || '待排期';
    if (fields['进度'] === undefined) fields['进度'] = fields['状态'] === STATUS_DONE ? 100 : 0;
  }

  if (fields['状态'] === STATUS_DONE && fields['进度'] !== undefined && fields['进度'] < 100) {
    if (explicitProgress) warnings.push(`状态=已完成 但进度=${fields['进度']}，已按 100 写入`);
    fields['进度'] = 100;
  }
  if (partial && fields['状态'] === STATUS_DONE && fields['进度'] === undefined) fields['进度'] = 100;

  return { fields, warnings };
}

/** 任务字段 → lark-cli CellValue（link 传 [{id}]，select 传数组） */
function toTaskCellValues(fields) {
  const out = {};
  for (const [name, value] of Object.entries(fields)) {
    const def = TASK_FIELD_BY_NAME.get(name);
    if (!def) throw new Error(`未知任务字段「${name}」`);
    if (value === null || value === undefined || value === '') continue;
    if (READ_ONLY_TYPES.has(def.type)) continue;
    if (def.type === 'link') {
      out[name] = value;
      continue;
    }
    if (def.type === 'select') out[name] = [String(value)];
    else if (def.type === 'number') out[name] = Number(value);
    else if (def.type === 'datetime') out[name] = Number(value);
    else out[name] = String(value);
  }
  return out;
}

/** link 单元格 → record_id 列表（兼容 [{id}]、{record_ids:[]}、字符串） */
function linkRecordIds(value) {
  if (!value) return [];
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.map((v) => (typeof v === 'string' ? v : (v && (v.id || v.record_id)) || '')).filter(Boolean);
  if (typeof value === 'object') {
    if (Array.isArray(value.record_ids)) return value.record_ids;
    if (value.id || value.record_id) return [value.id || value.record_id];
  }
  return [];
}

/** lark-cli 任务记录 → 任务行（req_id 由调用方用记录映射补上） */
function rowFromTaskRecord(record) {
  const rec = record || {};
  const flat = rec.fields && typeof rec.fields === 'object' ? rec.fields : rec;
  const dueMs = cellDateMs(flat['计划完成']);
  const updMs = cellDateMs(flat['最近更新']);
  return {
    record_id: rec.record_id || rec.id || '',
    id: cellText(flat['任务ID']).trim(),
    title: cellText(flat['任务标题']).trim(),
    req_record_ids: linkRecordIds(flat['所属需求']),
    req_id: '',
    desc: cellText(flat['任务描述']).trim(),
    kind: cellSelect(flat['类型']) || '未分类',
    status: cellSelect(flat['状态']) || '待排期',
    progress: (() => {
      try {
        return coerceProgress(flat['进度']);
      } catch (e) {
        return null;
      }
    })(),
    priority: cellSelect(flat['优先级']) || 'P2',
    owner: cellText(flat['负责人']).trim() || '待定',
    due_ms: dueMs,
    due: formatMs(dueMs),
    updated_ms: updMs,
    updated: formatMs(updMs),
    note: cellText(flat['备注']).trim(),
    change: cellText(flat['关键改动']).trim(),
    operator: cellText(flat['操作人']).trim(),
  };
}

module.exports = {
  FIELDS,
  FIELD_NAMES,
  FIELD_BY_NAME,
  TASK_FIELDS,
  TASK_FIELD_NAMES,
  TASK_FIELD_BY_NAME,
  TASK_KIND_OPTIONS,
  STATUS_OPTIONS,
  PRIORITY_OPTIONS,
  STATUS_DONE,
  STATUS_SHELVED,
  ID_PATTERN,
  buildTableFields,
  buildFieldJson,
  buildTaskFieldJson,
  buildTaskTableFields,
  diffFields,
  diffTaskFields,
  coerceStatus,
  coercePriority,
  coerceKind,
  coerceProgress,
  parseDateToMs,
  formatMs,
  cellText,
  cellSelect,
  cellDateMs,
  toCellValues,
  rowFromRecord,
  rowFromTaskRecord,
  normalizeTaskFields,
  toTaskCellValues,
  linkRecordIds,
  nextRequirementId,
  inferStatus,
  normalizeFields,
  describeFields,
};

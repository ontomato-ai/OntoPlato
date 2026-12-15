'use strict';

/**
 * 台账的本地计算与渲染：筛选、逾期/停滞判定、汇总与 Markdown 报表。
 * 纯函数，不联网，供 CLI 与自测共用。
 */

const { STATUS_DONE, STATUS_SHELVED, STATUS_OPEN } = require('./schema');

function startOfDay(ms) {
  const d = new Date(ms);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

function daysBetween(aMs, bMs) {
  return Math.round((startOfDay(aMs) - startOfDay(bMs)) / 86400000);
}

const isClosed = (row) => row.status === STATUS_DONE || row.status === STATUS_SHELVED;

function isOverdue(row, nowMs = Date.now()) {
  if (!row.due_ms || isClosed(row)) return false;
  return startOfDay(row.due_ms) < startOfDay(nowMs);
}

function isStale(row, nowMs = Date.now(), staleDays = 7) {
  if (isClosed(row)) return false;
  if (!row.updated_ms) return true;
  return daysBetween(nowMs, row.updated_ms) >= staleDays;
}

function overdueDays(row, nowMs = Date.now()) {
  if (!row.due_ms) return 0;
  return Math.max(0, daysBetween(nowMs, row.due_ms));
}

/** 支持 --status / --owner / --priority / --module / --query / --overdue / --stale-days */
function filterRows(rows, filters = {}, nowMs = Date.now()) {
  const { status, owner, priority, query, overdue, staleDays, module: moduleName } = filters;
  const q = query ? String(query).trim().toLowerCase() : '';
  return rows.filter((row) => {
    if (status && row.status !== status) return false;
    if (owner && !row.owner.includes(owner)) return false;
    if (priority && row.priority !== priority) return false;
    if (moduleName && !String(row.module || '').includes(moduleName)) return false;
    if (q) {
      const hay = `${row.id} ${row.title} ${row.desc} ${row.owner} ${row.note}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (overdue && !isOverdue(row, nowMs)) return false;
    if (staleDays && !isStale(row, nowMs, Number(staleDays))) return false;
    return true;
  });
}

function sortRows(rows, by = 'priority') {
  const priRank = { P0: 0, P1: 1, P2: 2, P3: 3 };
  const stRank = { 进行中: 0, 待验收: 1, 待排期: 2, 已搁置: 3, 已完成: 4 };
  const list = [...rows];
  if (by === 'due') {
    list.sort((a, b) => (a.due_ms || Infinity) - (b.due_ms || Infinity));
  } else if (by === 'updated') {
    list.sort((a, b) => (a.updated_ms || 0) - (b.updated_ms || 0));
  } else if (by === 'id') {
    list.sort((a, b) => String(a.id).localeCompare(String(b.id)));
  } else {
    list.sort(
      (a, b) =>
        (priRank[a.priority] ?? 9) - (priRank[b.priority] ?? 9) ||
        (stRank[a.status] ?? 9) - (stRank[b.status] ?? 9) ||
        String(a.id).localeCompare(String(b.id))
    );
  }
  return list;
}

function summarize(rows, opts = {}) {
  const nowMs = opts.nowMs || Date.now();
  const staleDays = Number(opts.staleDays || 7);
  const byStatus = {};
  for (const s of ['待排期', '进行中', '待验收', '已完成', '已搁置']) byStatus[s] = 0;
  const ownerMap = new Map();
  let progressSum = 0;
  let progressCount = 0;

  for (const row of rows) {
    byStatus[row.status] = (byStatus[row.status] || 0) + 1;
    const key = row.owner || '待定';
    const cur = ownerMap.get(key) || { owner: key, open: 0, total: 0, overdue: 0 };
    cur.total += 1;
    if (!isClosed(row)) cur.open += 1;
    if (isOverdue(row, nowMs)) cur.overdue += 1;
    ownerMap.set(key, cur);
    if (row.status === '进行中' && typeof row.progress === 'number') {
      progressSum += row.progress;
      progressCount += 1;
    }
  }

  const open = rows.filter((r) => !isClosed(r));
  const overdue = sortRows(rows.filter((r) => isOverdue(r, nowMs)), 'due');
  const stale = sortRows(rows.filter((r) => isStale(r, nowMs, staleDays)), 'updated');
  const owners = [...ownerMap.values()].sort((a, b) => b.open - a.open || b.total - a.total);

  return {
    generated_at: new Date(nowMs).toISOString(),
    total: rows.length,
    open: open.length,
    closed: rows.length - open.length,
    byStatus,
    avgProgressDoing: progressCount ? Math.round(progressSum / progressCount) : 0,
    overdue: overdue.map((r) => ({ ...r, overdue_days: overdueDays(r, nowMs) })),
    stale,
    owners,
    staleDays,
  };
}

function esc(s) {
  return String(s ?? '').replace(/\|/g, '\\|').replace(/\n+/g, ' ');
}

function rowLine(r, nowMs) {
  const od = r.due_ms ? overdueDays(r, nowMs) : 0;
  const late = isOverdue(r, nowMs) ? `（逾期 ${od} 天）` : '';
  return `| ${esc(r.id)} | ${esc(r.title)} | ${esc(r.module || '-')} | ${esc(r.owner)} | ${esc(r.status)} | ${
    r.progress === null ? '-' : r.progress + '%'
  } | ${esc(r.priority)} | ${esc(r.due || '-')}${late} | ${esc(r.updated || '-')} | ${esc(r.operator || '-')} |`;
}

function renderRowsTable(rows, nowMs = Date.now()) {
  if (!rows.length) return '_没有符合条件的需求。_';
  const head =
    '| 需求ID | 需求标题 | 模块 | 负责人 | 状态 | 进度 | 优先级 | 计划完成 | 最近更新 | 操作人 |\n' +
    '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |';
  return [head, ...rows.map((r) => rowLine(r, nowMs))].join('\n');
}

function renderReport(summary, rows, opts = {}) {
  const nowMs = opts.nowMs || Date.now();
  const when = new Date(nowMs);
  const p = (n) => String(n).padStart(2, '0');
  const dateStr = `${when.getFullYear()}-${p(when.getMonth() + 1)}-${p(when.getDate())}`;
  const lines = [];
  lines.push(`## 需求台账概览（${dateStr}）`);
  const parts = [`总数 ${summary.total}`, `未完成 ${summary.open}`];
  for (const [k, v] of Object.entries(summary.byStatus)) if (v) parts.push(`${k} ${v}`);
  lines.push(`- ${parts.join(' ｜ ')}`);
  lines.push(`- 进行中平均进度 ${summary.avgProgressDoing}%`);
  if (summary.overdue.length) lines.push(`- 逾期 ${summary.overdue.length} 条`);
  if (summary.stale.length) lines.push(`- 超过 ${summary.staleDays} 天未更新 ${summary.stale.length} 条`);

  if (summary.overdue.length) {
    lines.push('', `### 逾期（${summary.overdue.length}）`);
    lines.push(
      '| 需求ID | 需求标题 | 负责人 | 状态 | 进度 | 计划完成 | 逾期天数 |\n' +
        '| --- | --- | --- | --- | --- | --- | --- |'
    );
    for (const r of summary.overdue) {
      lines.push(
        `| ${esc(r.id)} | ${esc(r.title)} | ${esc(r.owner)} | ${esc(r.status)} | ${
          r.progress === null ? '-' : r.progress + '%'
        } | ${esc(r.due || '-')} | ${r.overdue_days} |`
      );
    }
  }

  if (summary.stale.length) {
    lines.push('', `### 停滞（≥${summary.staleDays} 天未更新）`);
    lines.push(renderRowsTable(summary.stale, nowMs));
  }

  const busy = summary.owners.filter((o) => o.open > 0);
  if (busy.length) {
    lines.push('', '### 负责人负载');
    lines.push('| 负责人 | 未完成 | 逾期 | 全部 |\n| --- | --- | --- | --- |');
    for (const o of busy) lines.push(`| ${esc(o.owner)} | ${o.open} | ${o.overdue} | ${o.total} |`);
  }

  const doing = sortRows(rows.filter((r) => r.status === '进行中'), 'priority');
  if (doing.length) {
    lines.push('', `### 进行中（${doing.length}）`);
    lines.push(renderRowsTable(doing, nowMs));
  }

  return lines.join('\n');
}

module.exports = {
  startOfDay,
  daysBetween,
  isClosed,
  isOverdue,
  isStale,
  overdueDays,
  filterRows,
  sortRows,
  summarize,
  renderRowsTable,
  renderReport,
};

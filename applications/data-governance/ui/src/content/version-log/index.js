// 帮助中心 → 版本日志：各版本升级内容的事实源。
//
// 每次完整打包前都更新帮助中心简版和详细日志，由构建入口严格校验。
//   python scripts/release/version_log.py generate --version <版本> --date <MMDD> --since <上一交付提交或标签> --brief
//   脚本会补齐两份草稿和注册。补充本次真实变更、移除草稿标记后才允许构建。
// 手工维护时仍按以下规则：
//   1. 在 frontend/src/content/version-log/ 下新增 <version>.md（如 v4.4.0.0.md）；
//   2. 在本文件的 versionLogs 数组「最前面」追加一条元数据（version / title / date），
//      content 用 `import xxx from './<version>.md?raw'` 引入；
//   3. 数组顺序即展示顺序，保持新版本在前、旧版本在后。
//
// 注意事项：
//   - 每个 md 文件不含一级标题（H1 由面板头部展示），内容从 `## 一、…` 开始；
//   - content 为原始 Markdown，面板内用 marked 渲染。

import v4000 from './v4.0.0.0.md?raw'
import v4000Brief from './v4.0.0.0-brief.md?raw'
import v3210 from './v3.2.1.0.md?raw'
import v3210Brief from './v3.2.1.0-brief.md?raw'
import v320 from './v3.2.0.0.md?raw'
import v313 from './v3.1.3.md?raw'
import v4400 from './v4.4.0.0.md?raw'
import v4400Brief from './v4.4.0.0-brief.md?raw'
import v4231 from './v4.2.3.1.md?raw'
import v4232 from './v4.2.3.2.md?raw'
import v4300 from './v4.3.0.0.md?raw'
import v4410Brief from './v4.4.1.0-brief.md?raw'
import v4410 from './v4.4.1.0.md?raw'
import v4420Brief from './v4.4.2.0-brief.md?raw'
import v4420 from './v4.4.2.0.md?raw'
import v4430Brief from './v4.4.3.0-brief.md?raw'
import v4430 from './v4.4.3.0.md?raw'
import v4440 from './v4.4.4.0.md?raw'
import v4441 from './v4.4.4.1.md?raw'
import v4442 from './v4.4.4.2.md?raw'
import v4470Brief from './v4.4.7.0-brief.md?raw'
import v4470 from './v4.4.7.0.md?raw'
import v4480Brief from './v4.4.8.0-brief.md?raw'
import v4480 from './v4.4.8.0.md?raw'

export const versionLogs = [
  {
    version: 'v4.4.8.0（简版）',
    title: '数据治理平台 v4.4.8.0 版本亮点（业务简版）',
    date: '2026-12-02',
    content: v4480Brief,
  },
  {
    version: 'v4.4.8.0',
    title: '数据治理平台 v4.4.8.0 版本升级内容',
    date: '2026-12-02',
    content: v4480,
  },
  {
    version: 'v4.4.7.0（简版）',
    title: '数据治理平台 v4.4.7.0 版本亮点（业务简版）',
    date: '2026-12-01',
    content: v4470Brief,
  },
  {
    version: 'v4.4.7.0',
    title: '数据治理平台 v4.4.7.0 版本升级内容',
    date: '2026-12-01',
    content: v4470,
  },
  {
    version: 'v4.4.4.2',
    title: '数据治理平台 v4.4.4.2 版本升级内容',
    date: '2026-11-30',
    content: v4442,
  },
  {
    version: 'v4.4.4.1',
    title: '数据治理平台 v4.4.4.1 版本升级内容',
    date: '2026-11-30',
    content: v4441,
  },
  {
    version: 'v4.4.4.0',
    title: '数据治理平台 v4.4.4.0 版本升级内容',
    date: '2026-11-30',
    content: v4440,
  },
  {
    version: 'v4.4.3.0（简版）',
    title: '数据治理平台 v4.4.3.0 版本亮点（业务简版）',
    date: '2026-11-30',
    content: v4430Brief,
  },
  {
    version: 'v4.4.3.0',
    title: '数据治理平台 v4.4.3.0 版本升级内容',
    date: '2026-12-01',
    content: v4430,
  },
  {
    version: 'v4.4.2.0（简版）',
    title: '数据治理平台 v4.4.2.0 版本亮点（业务简版）',
    date: '2026-11-27',
    content: v4420Brief,
  },
  {
    version: 'v4.4.2.0',
    title: '数据治理平台 v4.4.2.0 版本升级内容',
    date: '2026-11-27',
    content: v4420,
  },
  {
    version: 'v4.4.1.0（简版）',
    title: '数据治理平台 v4.4.1.0 版本亮点（业务简版）',
    date: '2026-11-26',
    content: v4410Brief,
  },
  {
    version: 'v4.4.1.0',
    title: '数据治理平台 v4.4.1.0 版本升级内容',
    date: '2026-11-26',
    content: v4410,
  },
  {
    version: 'v4.4.0.0（简版）',
    title: '数据治理平台 v4.4.0.0 版本亮点（业务简版）',
    date: '2026-11-25',
    content: v4400Brief,
  },
  {
    version: 'v4.4.0.0',
    title: '数据治理平台 v4.4.0.0 版本升级内容',
    date: '2026-11-25',
    content: v4400,
  },
  {
    version: 'v4.3.0.0',
    title: '数据治理平台 v4.3.0.0 版本升级内容',
    date: '2026-11-06',
    content: v4300,
  },
  {
    version: 'v4.2.3.2',
    title: '数据治理平台 v4.2.3.2 版本升级内容',
    date: '2026-10-24',
    content: v4232,
  },
  {
    version: 'v4.2.3.1',
    title: '数据治理平台 v4.2.3.1 版本升级内容',
    date: '2026-10-23',
    content: v4231,
  },
  {
    version: 'v4.0.0.0（简版）',
    title: '数据治理平台 v4.0.0.0 版本亮点（业务简版）',
    date: '2026-10-15',
    content: v4000Brief,
  },
  {
    version: 'v4.0.0.0',
    title: '数据治理平台 v4.0.0.0 版本升级内容',
    date: '2026-10-15',
    content: v4000,
  },
  {
    version: 'v3.2.1.0（简版）',
    title: '数据治理平台 v3.2.1.0 版本亮点（业务简版）',
    date: '2026-09-20',
    content: v3210Brief,
  },
  {
    version: 'v3.2.1.0',
    title: '数据治理平台 v3.2.1.0 版本升级内容',
    date: '2026-09-20',
    content: v3210,
  },
  {
    version: 'v3.2.0.0',
    title: '数据治理平台 v3.2.0.0 版本升级内容',
    date: '2026-09-15',
    content: v320,
  },
  {
    version: 'v3.1.3',
    title: '数据治理平台 v3.1.3 版本升级内容',
    date: '2026-09-04',
    content: v313,
  },
]

export function latestVersionLog() {
  return versionLogs[0] || null
}

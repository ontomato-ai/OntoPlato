import { defineConfig } from '@playwright/test'

// 针对本地 Docker 栈（前端 http://localhost:18182）的端到端配置。
export default defineConfig({
  testDir: './tests/e2e',
  testMatch: [
    'ontology-export.spec.js',
    'ontology-release-flow.spec.js',
    'mention-smoke.spec.js',
    'document-extraction-drilldown.spec.js',
    'document-library-row.spec.js',
    'document-index-policy.spec.js',
    'file-intake-plan-upload.spec.js',
    'file-intake-plan-datasource.spec.js',
    'file-intake-plan-ai.spec.js',
    // 登录后第一次切项目 / 不选择项目必须立刻生效（2026-10-19 回归；无历史会话时用例自动跳过）
    'project-scope-switch.spec.js',
    'deleted-project-link.spec.js',
    'knowledge-flow-delete.spec.js',
    'global-feedback.spec.js',
    'system-log-analysis.spec.js',
    // 登录落点来自服务端记忆、清缓存后仍回同一项目（2026-10-19 回归；无项目环境自动跳过）
    'project-entry.spec.js',
    // 项目导出入口在项目列表每行、本体面板不再挂导出（2026-10-19 回归）
    'project-export.spec.js',
    // 导入本体迁移包成功后自动关弹框并进入新项目（2026-10-19 回归；无可导出本体的环境自动跳过）
    'package-import-navigation.spec.js',
    // 刷新/深链后右侧 TAB 标题与内容必须一致（2026-10-20 回归）
    'workbench-tab-sync.spec.js',
    'workbench-source-preview-pagination.spec.js',
    'manual-canvas-entry.spec.js',
    'manual-canvas-joint-extraction.spec.js',
    'manual-canvas-union-wheel.spec.js',
    'manual-canvas-compose.spec.js',
    'manual-canvas-composition-dataset.spec.js',
    'manual-canvas-enum-editor.spec.js',
    'manual-canvas-live-enum.spec.js',
    'manual-canvas-compound-mapping.spec.js',
    'manual-canvas-table-lookup.spec.js',
    // Skill 目录弹框列表不能为空、分页不能出现 NaN（2026-10-22 回归）
    'skill-catalog-pagination.spec.js',
  ],
  timeout: 90000,
  use: {
    baseURL: process.env.E2E_BASE_URL || 'http://localhost:18182',
    viewport: { width: 1920, height: 1080 },
    headless: true,
  },
  reporter: [['list']],
})

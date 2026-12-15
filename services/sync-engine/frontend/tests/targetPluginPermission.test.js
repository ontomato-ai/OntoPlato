/**
 * 目标插件操作权限判定回归（2026-10-20）。
 *
 * 后端目标插件管理接口仍按 system.setting.manage 授权；目标插件包管理入口已从
 * 「添加目标系统」弹窗移除，避免与统一插件管理入口重复。
 */
import test from 'node:test'
import assert from 'node:assert/strict'

import {
  TARGET_PLUGIN_OPERATE_PERMISSION,
  resolveTargetPluginManagePermission,
} from '../src/utils/targetPluginPermission.js'

test('超级管理员始终可以操作目标插件', () => {
  assert.equal(
    resolveTargetPluginManagePermission({ current_user: { is_superuser: true }, system_permissions: [] }),
    true,
  )
})

test('拥有 system.setting.manage 权限点的非超管可以操作', () => {
  assert.equal(TARGET_PLUGIN_OPERATE_PERMISSION, 'system.setting.manage')
  assert.equal(
    resolveTargetPluginManagePermission({
      current_user: { is_superuser: false },
      system_permissions: ['system.setting.manage', 'system.user.manage'],
    }),
    true,
  )
})

test('没有 system.setting.manage 的项目用户不能操作', () => {
  assert.equal(
    resolveTargetPluginManagePermission({
      current_user: { is_superuser: false },
      system_permissions: ['project.create'],
    }),
    false,
  )
  assert.equal(
    resolveTargetPluginManagePermission({ current_user: { is_superuser: false } }),
    false,
  )
})

test('权限快照缺失时不阻断（后端仍是权威 403）', () => {
  assert.equal(resolveTargetPluginManagePermission(null), true)
  assert.equal(resolveTargetPluginManagePermission(undefined), true)
  assert.equal(resolveTargetPluginManagePermission(''), true)
})

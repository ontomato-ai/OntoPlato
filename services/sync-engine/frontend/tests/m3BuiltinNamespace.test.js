/**
 * 「从 M3 导入命名空间」的系统命名空间过滤回归（2026-10-19）。
 *
 * 真实 M3 服务器根命名空间实测包含 matrix / memory / my_namespace_sys /
 * my_namespace_sys_log——它们是 M3 自身元数据/记忆/日志，导入后用户能对着系统数据
 * 建模与同步，容易把 M3 基础设施写坏。
 */
import test from 'node:test'
import assert from 'node:assert/strict'

import {
  isM3BuiltinNamespace,
  normalizeM3NamespaceName,
  rejectM3BuiltinNamespaceCandidates,
} from '../src/utils/m3BuiltinNamespace.js'

test('M3 自带系统命名空间被识别（含前导斜杠与大小写差异）', () => {
  for (const name of [
    'matrix',
    'memory',
    'my_namespace_sys',
    'my_namespace_sys_log',
    '/matrix',
    '/MEMORY',
    ' my_namespace_sys ',
    'my_namespace_sys_audit',
  ]) {
    assert.equal(isM3BuiltinNamespace(name), true, name)
  }
})

test('名字相近的用户自建命名空间不被误伤', () => {
  for (const name of [
    'my_namespace_system_demo',
    'matrix_demo',
    'memory_center',
    'default',
    'project_29_ontology',
    '',
    null,
    undefined,
  ]) {
    assert.equal(isM3BuiltinNamespace(name), false, String(name))
  }
})

test('归一化去掉斜杠并小写', () => {
  assert.equal(normalizeM3NamespaceName(' /My_NS '), 'my_ns')
  assert.equal(normalizeM3NamespaceName(null), '')
})

test('候选过滤只保留业务命名空间，并回报被剔除的系统命名空间', () => {
  const { kept, filteredNames } = rejectM3BuiltinNamespaceCandidates([
    { name: '/matrix' },
    { name: 'demo_ns' },
    { name: 'MEMORY' },
    { name: 'my_namespace_sys' },
    { name: 'my_namespace_sys_log' },
    { name: 'default' },
  ])

  assert.deepEqual(
    kept.map((item) => item.name),
    ['demo_ns', 'default'],
  )
  assert.deepEqual(filteredNames, [
    'matrix',
    'memory',
    'my_namespace_sys',
    'my_namespace_sys_log',
  ])
})

test('非数组输入不会抛错（接口异常时的兜底）', () => {
  assert.deepEqual(rejectM3BuiltinNamespaceCandidates(null), { kept: [], filteredNames: [] })
})

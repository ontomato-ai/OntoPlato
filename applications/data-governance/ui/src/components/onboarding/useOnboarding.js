import { browserStorage as localStorage } from '@/utils/browserStorage.js'
/**
 * 引导中心状态管理（localStorage）—— **用户级，不跟项目挂钩**。
 *
 * 用户 2026-10-19：原状态按项目存（`datagov_onboarding_projects`），引导只在进入项目后才自动出现；
 * 新账号进来时还没有项目（project-start 外壳不挂载引导组件），于是既看不到引导、点用户菜单
 * 「新手引导」也没有可打开的内容。现在改成**一份用户级状态**：
 *
 *   localStorage['datagov_onboarding_state'] = { status: 'progress'|'skipped'|'completed', chapter, section }
 *   localStorage['datagov_onboarding_all_skipped'] = '1'  → 不再自动出现（手动入口仍可用）
 *   localStorage['datagov_onboarding_tip_seen'] = '1'     → 完成引导后的「可随时重开」提示是否已看过
 *
 * 兼容：旧的项目级数据只在**首次读取**时用于迁移——已有项目上完成过 / 跳过过的账号
 * 迁移成 completed / skipped，不会被重新弹一遍；旧 key 不删除（回退版本仍可读）。
 */
import { ref } from 'vue'
import {
  ONBOARDING_ALL_SKIP_KEY,
  ONBOARDING_PROJECTS_KEY,
  ONBOARDING_STATE_KEY,
} from './guideCatalog'

const TIP_SEEN_KEY = 'datagov_onboarding_tip_seen'

function loadAllSkipped() {
  try { return localStorage.getItem(ONBOARDING_ALL_SKIP_KEY) === '1' } catch { return false }
}
function saveAllSkipped(value) {
  try {
    if (value) localStorage.setItem(ONBOARDING_ALL_SKIP_KEY, '1')
    else localStorage.removeItem(ONBOARDING_ALL_SKIP_KEY)
  } catch { /* noop */ }
}
function saveState(state) {
  try { localStorage.setItem(ONBOARDING_STATE_KEY, JSON.stringify(state)) } catch { /* noop */ }
}

/** 旧版按项目存的状态 → 用户级状态（只用于迁移）。 */
function loadLegacyState() {
  try {
    const raw = localStorage.getItem(ONBOARDING_PROJECTS_KEY)
    if (!raw) return null
    const map = JSON.parse(raw)
    if (!map || typeof map !== 'object') return null
    const entries = Object.values(map).filter(item => item && typeof item === 'object')
    if (!entries.length) return null
    // 任一项目已完成/跳过过 → 视为该用户已经看过引导，不再自动出现
    const settled = entries.find(item => item.status === 'completed' || item.status === 'skipped')
    if (settled) {
      return {
        status: settled.status,
        chapter: settled.chapter || 'overview',
        section: Number.isInteger(settled.section) ? settled.section : 0,
      }
    }
    // 只有进度：迁移断点继续
    const progress = entries.find(item => item.chapter || Number.isInteger(item.section))
    if (progress) {
      return {
        status: 'progress',
        chapter: progress.chapter || 'overview',
        section: Number.isInteger(progress.section) ? progress.section : 0,
      }
    }
    return null
  } catch { return null }
}

function loadState() {
  try {
    const raw = localStorage.getItem(ONBOARDING_STATE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object') return parsed
    }
  } catch { /* noop */ }
  const migrated = loadLegacyState()
  if (migrated) saveState(migrated)
  return migrated
}

export function useOnboarding() {
  const allSkipped = ref(loadAllSkipped())
  const state = ref(loadState())
  const visible = ref(false)
  const tipSeen = ref(localStorage.getItem(TIP_SEEN_KEY) === '1')

  /** 是否需要自动展示引导（未全局跳过、也未跳过/完成过）。 */
  function shouldShow() {
    if (allSkipped.value) return false
    const status = state.value?.status
    return status !== 'skipped' && status !== 'completed'
  }

  /** 自动打开：仅当 shouldShow 通过。 */
  function open() {
    if (!shouldShow()) return false
    visible.value = true
    return true
  }

  /** 显式重开（用户菜单 / 帮助中心「打开引导」）：忽略跳过与完成状态。 */
  function reopen() {
    visible.value = true
  }

  function close() {
    visible.value = false
  }

  function getProgress() {
    return {
      chapter: state.value?.chapter || 'overview',
      section: Number.isInteger(state.value?.section) ? state.value.section : 0,
    }
  }

  function saveProgress({ chapter, section }) {
    const status = ['completed', 'skipped'].includes(state.value?.status)
      ? state.value.status
      : 'progress'
    const next = { status, chapter, section }
    state.value = next
    saveState(next)
  }

  /** 跳过自动引导（不完成；用户仍可从用户菜单重开）。 */
  function skipGuide() {
    state.value = { ...(state.value || {}), status: 'skipped' }
    saveState(state.value)
    close()
  }

  function complete() {
    state.value = { ...(state.value || {}), status: 'completed' }
    saveState(state.value)
    close()
  }

  /** 不再自动出现（历史命名与 localStorage key 保持不变，语义已是用户级）。 */
  function skipAutoShow() {
    saveAllSkipped(true)
    allSkipped.value = true
    close()
  }

  function markTipSeen() {
    tipSeen.value = true
    try { localStorage.setItem(TIP_SEEN_KEY, '1') } catch { /* noop */ }
  }

  return {
    allSkipped,
    visible,
    tipSeen,
    shouldShow,
    open,
    reopen,
    close,
    getProgress,
    saveProgress,
    skipGuide,
    skipAutoShow,
    complete,
    markTipSeen,
  }
}

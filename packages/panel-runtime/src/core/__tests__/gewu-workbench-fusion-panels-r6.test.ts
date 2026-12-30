import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive } from 'vue'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

vi.mock('@/i18n', () => ({ t: (key: string) => key }))

// Production Vue component mounted directly by this fusion test.
import WorkbenchWindowHost from '@/components/workbench/WorkbenchWindowHost.vue'
// @ts-expect-error -- production ESM module without generated declarations
import { getPanelMeta, isClosablePanel, isKnownPanel, resolvePanelTitle } from '@/components/workbench/panelRegistry.js'
// @ts-expect-error -- production ESM module without generated declarations
import { adaptWorkbenchPanelRegistrySource } from '../../../../../applications/data-governance/component-package/modeling/adapters/fusion-panels.mjs'
// @ts-expect-error -- production ESM module without generated declarations
import { closeAllWorkbenchPanels, closeOtherWorkbenchPanels, closeWorkbenchPanel, fusionWorkbenchPanelMenu, selectWorkbenchPanel, workbenchSelectedMenuKey } from '../../../../../applications/data-governance/component-package/modeling/adapters/workbench-panel-tabs.mjs'


const ADropdown = defineComponent({
  name: 'ADropdown',
  setup(_props, { slots }) {
    return () => h('div', { class: 'dropdown-stub' }, [slots.default?.(), slots.overlay?.()])
  },
})
const AMenu = defineComponent({
  name: 'AMenu',
  emits: ['click'],
  setup(_props, { slots, emit }) {
    const keys: Record<string, string> = {
      '刷新': 'refresh',
      '关闭当前': 'close',
      '关闭其他': 'close-others',
      '关闭所有': 'close-all',
    }
    return () => h('div', {
      class: 'menu-stub',
      onClick(event: MouseEvent) {
        const target = (event.target as HTMLElement | null)?.closest('.menu-item')
        const key = target?.textContent ? keys[target.textContent.trim()] : undefined
        if (key) emit('click', { key })
      },
    }, slots.default?.())
  },
})
const stubs = { ADropdown, AMenu, 'a-menu-item': { template: '<button type="button" class="menu-item"><slot /></button>' } }

function tab(wrapper: ReturnType<typeof mount>, title: string) {
  return wrapper.findAll('.window-tab').find(button => button.find('.window-tab-title').text() === title)!
}
function dropdownFor(wrapper: ReturnType<typeof mount>, title: string) {
  return wrapper.findAll('.dropdown-stub').find(node => node.find('.window-tab-title').text() === title)!
}
async function clickMenu(wrapper: ReturnType<typeof mount>, title: string, label: string) {
  const menu = dropdownFor(wrapper, title).findAll('.menu-item').find(item => item.text() === label)!
  await menu.trigger('click')
}

function mountHost() {
  const state = reactive({
    openPanels: ['ontology.model', 'ontology.questions', 'sync.plugin', 'ontology.data'],
    activePanel: 'ontology.questions',
    rightVisible: true,
    rightMaximized: false,
    sourceVisited: true,
    syncRefreshKey: 9,
    conversation: { id: 'session-keep', draft: 'keep-middle-conversation' },
    scrollTop: 420,
  })
  const connected = new Set(['ontology.model', 'ontology.questions', 'sync.plugin', 'ontology.data'])
  const select = (key: string) => selectWorkbenchPanel(state, key, (item: string) => connected.has(item))
  const close = (key: string) => closeWorkbenchPanel(state, key)
  const closeOthers = (key: string) => closeOtherWorkbenchPanels(state, key, (item: string) => connected.has(item))
  const closeAll = () => closeAllWorkbenchPanels(state)
  const Harness = defineComponent({
    setup(_, { expose }) {
      expose({ state, select, close, closeOthers, closeAll })
      return () => state.rightVisible
        ? h('section', { class: 'right-pane' }, [
            h(WorkbenchWindowHost, {
              panels: state.openPanels,
              active: state.activePanel,
              onSelect: select,
              onClose: close,
              onCloseOthers: closeOthers,
              onCloseAll: closeAll,
            }, { default: () => h('div', { class: 'middle-stub' }, state.conversation.draft) }),
          ])
        : h('div', { class: 'right-closed' })
    },
  })
  return { wrapper: mount(Harness, { global: { stubs, mocks: { $t: (key: string) => key } } }), state }
}

describe('GEWU-R6 fused workbench panel registration', () => {
  it('registers business questions with the original close metadata and leaves the generic fallback alone', () => {
    expect(isKnownPanel('ontology.questions')).toBe(true)
    expect(getPanelMeta('ontology.questions')).toMatchObject({
      key: 'ontology.questions', title: '业务问题', layout: 'workbench', routeBacked: true, closable: true,
    })
    expect(resolvePanelTitle('ontology.questions')).toBe('业务问题')
    expect(isClosablePanel('ontology.questions')).toBe(true)
    expect(resolvePanelTitle('unknown.panel')).toBe('工作台')

    const here = dirname(fileURLToPath(import.meta.url))
    const sourcePaths = [
      resolve(here, '../../../../../applications/data-governance/ui/src/layouts/ProjectLayout.vue'),
      resolve(here, '../../../../../applications/data-governance/component-package/modeling/build.mjs'),
    ]
    const menuKeys = new Set<string>()
    for (const path of sourcePaths) {
      const source = readFileSync(path, 'utf8')
      for (const match of source.matchAll(/panelKey\s*[:=]\s*['"]([^'"]+)['"]/g)) menuKeys.add(match[1]!)
    }
    expect([...menuKeys].filter(key => !isKnownPanel(key))).toEqual([])
  })

  it('adapts the untouched original registry and drives the fused left-menu highlight', () => {
    const original = readFileSync(
      resolve(dirname(fileURLToPath(import.meta.url)), '../../../../../applications/data-governance/ui/src/components/workbench/panelRegistry.js'),
      'utf8',
    )
    expect(original).not.toContain('FUSION_PANEL_BY_KEY')
    expect(original).not.toContain('registerFusionPanelMetadata')
    const adapted = adaptWorkbenchPanelRegistrySource(original, '../../component-package/modeling/adapters/fusion-panels.mjs')
    expect(adapted).toContain('FUSION_PANEL_BY_KEY')
    expect(adapted).toContain('fusionWorkbenchPanelMetadata(t)')

    const questionMenu = fusionWorkbenchPanelMenu((key: string) => key)
    expect(questionMenu).toMatchObject({
      key: 'workbench-questions', label: '业务问题', tab: 'questions', panelKey: 'ontology.questions',
    })
    expect(isKnownPanel(questionMenu.panelKey)).toBe(true)
    const shellMenus = [
      questionMenu,
      { key: 'workbench-data', panelKey: 'ontology.data' },
      { key: 'project-remote-plugin', panelKey: 'sync.plugin' },
    ]
    expect(workbenchSelectedMenuKey(shellMenus, 'ontology.questions')).toBe('workbench-questions')
    expect(workbenchSelectedMenuKey(shellMenus, 'sync.plugin')).toBe('project-remote-plugin')
    expect(workbenchSelectedMenuKey(shellMenus, 'ontology.model')).toBeNull()
  })
  it('keeps the original tab component behavior across select, dedupe, close and reopen', async () => {
    const { wrapper, state } = mountHost()
    expect(tab(wrapper, '业务问题').classes()).toContain('active')
    expect(tab(wrapper, '业务问题').find('.window-tab-close').exists()).toBe(true)
    expect(wrapper.findAll('.window-tab')).toHaveLength(4)

    await tab(wrapper, '业务问题').trigger('click')
    expect(state.openPanels).toEqual(['ontology.model', 'ontology.questions', 'sync.plugin', 'ontology.data'])
    expect(state.activePanel).toBe('ontology.questions')

    await tab(wrapper, '发布与同步').trigger('click')
    expect(state.activePanel).toBe('sync.plugin')
    expect(tab(wrapper, '发布与同步').classes()).toContain('active')
    expect(tab(wrapper, '业务问题').classes()).not.toContain('active')
    expect(state.conversation.draft).toBe('keep-middle-conversation')
    expect(state.syncRefreshKey).toBe(9)

    await tab(wrapper, '本体模型').find('.window-tab-close').trigger('click')
    expect(state.openPanels).toEqual(['ontology.questions', 'sync.plugin', 'ontology.data'])
    expect(state.activePanel).toBe('sync.plugin')

    await tab(wrapper, '业务问题').trigger('click')
    await tab(wrapper, '业务问题').find('.window-tab-close').trigger('click')
    expect(state.openPanels).toEqual(['sync.plugin', 'ontology.data'])
    expect(state.activePanel).toBe('sync.plugin')
    expect(state.conversation).toEqual({ id: 'session-keep', draft: 'keep-middle-conversation' })
    expect(state.scrollTop).toBe(420)

    await tab(wrapper, '发布与同步').trigger('click')
    await clickMenu(wrapper, '发布与同步', '关闭其他')
    expect(state.openPanels).toEqual(['sync.plugin'])
    expect(state.activePanel).toBe('sync.plugin')
    expect(state.conversation.draft).toBe('keep-middle-conversation')

    await clickMenu(wrapper, '发布与同步', '关闭所有')
    expect(state.openPanels).toEqual(['ontology.model'])
    expect(state.activePanel).toBe('ontology.model')
    expect(state.rightVisible).toBe(false)
    expect(state.conversation.draft).toBe('keep-middle-conversation')

    expect((wrapper.vm as unknown as { select: (key: string) => boolean }).select('ontology.questions')).toBe(true)
    await wrapper.vm.$nextTick()
    expect(state.rightVisible).toBe(true)
    expect(state.openPanels).toEqual(['ontology.model', 'ontology.questions'])
    expect(state.activePanel).toBe('ontology.questions')
    expect(tab(wrapper, '业务问题').classes()).toContain('active')

    await tab(wrapper, '本体模型').find('.window-tab-close').trigger('click')
    expect(state.openPanels).toEqual(['ontology.questions'])
    await tab(wrapper, '业务问题').find('.window-tab-close').trigger('click')
    expect(state.openPanels).toEqual(['ontology.model'])
    expect(state.rightVisible).toBe(false)
    expect(state.conversation.draft).toBe('keep-middle-conversation')
    expect(state.sourceVisited).toBe(true)

    expect((wrapper.vm as unknown as { select: (key: string) => boolean }).select('ontology.questions')).toBe(true)
    await wrapper.vm.$nextTick()
    expect(state.openPanels).toEqual(['ontology.model', 'ontology.questions'])
    expect(state.activePanel).toBe('ontology.questions')
    wrapper.unmount()
  })
})

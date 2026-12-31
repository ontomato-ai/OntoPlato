// Shared tab-state transitions for the fused GeWu workbench and its real component tests.
function available(key, isAvailable) {
  return typeof isAvailable !== 'function' || isAvailable(key)
}

export function fusionWorkbenchPanelMenu(t) {
  return {
    key: 'workbench-questions',
    label: t('业务问题'),
    tab: 'questions',
    panelKey: 'ontology.questions',
    trailing: [],
  }
}

export function workbenchSelectedMenuKey(items, activePanel) {
  if (!Array.isArray(items) || !activePanel) return null
  return items.find(item => item && item.panelKey === activePanel)?.key || null
}

export function selectWorkbenchPanel(layout, key, isAvailable) {
  if (typeof key !== 'string' || !key || !available(key, isAvailable)) return false
  if (!Array.isArray(layout.openPanels)) layout.openPanels = []
  if (!layout.openPanels.includes(key)) layout.openPanels.push(key)
  layout.activePanel = key
  layout.rightVisible = true
  return true
}

export function closeWorkbenchPanel(layout, key) {
  if (!Array.isArray(layout.openPanels) || !layout.openPanels.includes(key)) return false
  const wasActive = layout.activePanel === key
  const index = layout.openPanels.indexOf(key)
  if (layout.openPanels.length === 1) {
    layout.openPanels = ['ontology.model']
    layout.activePanel = 'ontology.model'
    layout.rightVisible = false
    layout.rightMaximized = false
    return true
  }
  layout.openPanels = layout.openPanels.filter(item => item !== key)
  if (wasActive) {
    layout.activePanel = layout.openPanels[Math.min(index, layout.openPanels.length - 1)] || 'ontology.model'
  }
  return true
}

export function closeOtherWorkbenchPanels(layout, key, isAvailable) {
  if (typeof key !== 'string' || !key || !available(key, isAvailable)) return false
  if (!Array.isArray(layout.openPanels)) layout.openPanels = []
  layout.openPanels = [key]
  layout.activePanel = key
  layout.rightVisible = true
  return true
}

export function closeAllWorkbenchPanels(layout) {
  layout.openPanels = ['ontology.model']
  layout.activePanel = 'ontology.model'
  layout.rightVisible = false
  layout.rightMaximized = false
  return true
}

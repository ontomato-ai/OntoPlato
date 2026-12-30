// Fusion-only panel metadata and build-time adapter. The original DataGov
// panelRegistry source remains untouched on disk; the build applies this
// narrowly scoped transform while registering the fused provider panels.
export function fusionWorkbenchPanelMetadata(t) {
  return [
    {
      key: 'ontology.questions',
      title: t('业务问题'),
      layout: 'workbench',
      routeBacked: true,
      closable: true,
    },
    {
      key: 'sync.plugin',
      title: t('发布与同步'),
      layout: 'full',
      routeBacked: true,
      closable: true,
    },
  ]
}

export function adaptWorkbenchPanelRegistrySource(code, metadataImport) {
  let source = String(code).replaceAll('\r\n', '\n')
  const replace = (from, to) => {
    if (!source.includes(from)) throw new Error('Original panel registry contract changed: ' + from)
    source = source.replace(from, to)
  }
  replace(
    "import { DATA_QUALITY_ASSESSMENT_ENABLED } from '@/utils/dataQualityAssessment.js'",
    "import { DATA_QUALITY_ASSESSMENT_ENABLED } from '@/utils/dataQualityAssessment.js'\nimport { fusionWorkbenchPanelMetadata } from " + JSON.stringify(metadataImport),
  )
  replace(
    'const PANEL_BY_KEY = new Map(WORKBENCH_PANELS.map(panel => [panel.key, panel]))',
    'const PANEL_BY_KEY = new Map(WORKBENCH_PANELS.map(panel => [panel.key, panel]))\nconst FUSION_PANEL_BY_KEY = new Map(fusionWorkbenchPanelMetadata(t).map(panel => [panel.key, panel]))',
  )
  replace(
    "export function isKnownPanel(key) {\n  return PANEL_BY_KEY.has(String(key || ''))\n}",
    "export function isKnownPanel(key) {\n  const normalized = String(key || '')\n  return FUSION_PANEL_BY_KEY.has(normalized) || PANEL_BY_KEY.has(normalized)\n}",
  )
  replace(
    "export function getPanelMeta(key) {\n  return PANEL_BY_KEY.get(String(key || '')) || null\n}",
    "export function getPanelMeta(key) {\n  const normalized = String(key || '')\n  return FUSION_PANEL_BY_KEY.get(normalized) || PANEL_BY_KEY.get(normalized) || null\n}",
  )
  return source
}

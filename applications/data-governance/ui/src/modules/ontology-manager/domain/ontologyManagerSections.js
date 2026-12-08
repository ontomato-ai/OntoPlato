import { t } from '@/i18n'
export const ONTOLOGY_MANAGER_SECTION_GROUPS = [
  {
    key: 'assets',
    label: t('资产'),
    items: [
      { key: 'overview', label: t('资产总览') },
      { key: 'objects', label: t('对象与关系') },
      { key: 'structure', label: t('结构治理') },
    ],
  },
  {
    key: 'lifecycle',
    label: t('生命周期'),
    items: [
      { key: 'versions', label: t('版本与变更') },
      { key: 'services', label: t('服务目录') },
      { key: 'applications', label: t('应用与消费') },
    ],
  },
  {
    key: 'help',
    label: t('帮助'),
    items: [
      { key: 'guide', label: t('使用说明') },
      { key: 'api', label: t('接口文档') },
    ],
  },
]

const VALID_SECTION_KEYS = new Set(
  ONTOLOGY_MANAGER_SECTION_GROUPS.flatMap(group => group.items.map(item => item.key)),
)

export function normalizeOntologyManagerRoute(tab) {
  const value = String(tab || 'overview')
  if (value === 'data' || value === 'objects') return { section: 'objects' }
  return { section: VALID_SECTION_KEYS.has(value) ? value : 'overview' }
}

import { t } from '@/i18n'
export const KNOWLEDGE_MODULE_LABEL = t('知识资产')

export const KNOWLEDGE_ROUTE_TITLES = {
  'knowledge-library': t('知识库'),
}

export function getKnowledgeRouteTitle(routeName) {
  return KNOWLEDGE_ROUTE_TITLES[routeName] || KNOWLEDGE_MODULE_LABEL
}

export function getKnowledgeSidebarItems() {
  return [
    { key: 'er', label: t('知识概览') },
    { key: 'objects', label: t('业务对象') },
    { key: 'terms', label: t('业务术语') },
    { key: 'rules', label: t('业务规则') },
    { key: 'questions', label: t('业务问题') },
    { key: 'flows', label: t('业务流程') },
  ]
}

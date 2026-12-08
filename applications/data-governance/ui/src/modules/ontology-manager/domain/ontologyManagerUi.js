import { t } from '@/i18n'
export function createOntologyTablePagination(unit = t('条')) {
  return {
    pageSize: 10,
    showSizeChanger: true,
    pageSizeOptions: ['10', '20', '50'],
    showTotal: total => t('共 {0} {1}', [total, unit]),
    locale: {
      items_per_page: t('条/页'),
      jump_to: t('跳至'),
      jump_to_confirm: t('确定'),
      page: t('页'),
      prev_page: t('上一页'),
      next_page: t('下一页'),
      prev_5: t('向前 5 页'),
      next_5: t('向后 5 页'),
      prev_3: t('向前 3 页'),
      next_3: t('向后 3 页'),
    },
  }
}

/** Convert the native semantics publish count into the alert shown on the sync overview. */
export function semanticPublishNotice(publishedCount) {
  const published = Number(publishedCount ?? 0)
  if (Number.isFinite(published) && published > 0) {
    return { type: 'success', message: `已发布 ${published} 项问数语义到 OntoPlato` }
  }
  return { type: 'info', message: '当前项目没有已确认的业务术语或规则可发布' }
}

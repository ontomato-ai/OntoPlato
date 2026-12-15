export async function searchProjectMemberCandidates(projectsApi, projectId, keyword = '') {
  if (!projectId) return []
  return projectsApi.listMemberCandidates(projectId, {
    keyword: String(keyword || '').trim() || undefined,
    page: 1,
    page_size: 50,
  })
}

import { governanceTodoFindingTargets } from './governanceTodoIdentity.js'

export async function applyGovernanceTodoDisposition({ item, locator, status, saveIssue, saveFindings, isCurrent, recheck }) {
  let saved = false
  if (locator.type === 'ontology_issue') {
    saved = await saveIssue(locator.issue_key, status)
  } else if (locator.type === 'quality_finding') {
    saved = await saveFindings(governanceTodoFindingTargets(item, locator), status)
  }
  if (saved && isCurrent()) await recheck()
}

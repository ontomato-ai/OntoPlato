/** Keep the visible message fixed while older history is prepended. */
export function preserveEarlierHistoryAnchor({
  previousScrollHeight = 0,
  scrollHeight = 0,
  scrollTop = 0,
} = {}) {
  const normalize = (value) => {
    const numeric = Number(value)
    return Number.isFinite(numeric) ? Math.max(0, numeric) : 0
  }
  const grown = Math.max(0, normalize(scrollHeight) - normalize(previousScrollHeight))
  return normalize(scrollTop) + grown
}

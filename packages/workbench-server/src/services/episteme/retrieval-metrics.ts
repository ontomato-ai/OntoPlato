/** Expected evidence is curated; these metrics do not claim to grade entailment. */
export function retrievalMetrics(expected: string[], retrieved: string[], cited: string[], status: string) {
  const target = new Set(expected), ranked = [...new Set(retrieved)], citations = [...new Set(cited)];
  const hits = ranked.filter(id => target.has(id));
  const dcg = ranked.reduce((sum, id, index) => sum + (target.has(id) ? 1 / Math.log2(index + 2) : 0), 0);
  const ideal = [...target].slice(0, ranked.length).reduce((sum, _, index) => sum + 1 / Math.log2(index + 2), 0);
  return { recallAtK: target.size ? hits.length / target.size : null,
    precisionAtK: ranked.length ? hits.length / ranked.length : 0,
    reciprocalRank: hits.length ? 1 / (ranked.indexOf(hits[0]) + 1) : 0,
    ndcg: ideal ? dcg / ideal : null,
    citationPrecision: citations.length ? citations.filter(id => target.has(id)).length / citations.length : null,
    noAnswerCorrect: target.size === 0 ? status === "insufficient" : null };
}

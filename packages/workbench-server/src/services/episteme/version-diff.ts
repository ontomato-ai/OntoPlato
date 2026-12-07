export interface DiffPassage { id: string; text: string; content_hash?: string; ordinal: number }
export interface PassageChange {
  kind: "unchanged" | "modified" | "added" | "deleted";
  before?: DiffPassage;
  after?: DiffPassage;
}

/** Match exact content first, consuming duplicate occurrences only once, then pair changed positions. */
export function compareKnowledgeVersions(before: DiffPassage[], after: DiffPassage[]): PassageChange[] {
  const originals = [...before].sort((a, b) => a.ordinal - b.ordinal);
  const updated = [...after].sort((a, b) => a.ordinal - b.ordinal);
  const buckets = new Map<string, { values: DiffPassage[]; used: number }>();
  for (const passage of originals) {
    const key = passage.text;
    const bucket = buckets.get(key) ?? { values: [], used: 0 };
    bucket.values.push(passage); buckets.set(key, bucket);
  }
  const used = new Set<string>();
  const changes: PassageChange[] = updated.map(passage => {
    const bucket = buckets.get(passage.text);
    const match = bucket?.values[bucket.used++];
    if (match) { used.add(match.id); return { kind: "unchanged", before: match, after: passage }; }
    return { kind: "added", after: passage };
  });
  const removed = originals.filter(passage => !used.has(passage.id));
  for (const change of changes) {
    if (change.kind !== "added") continue;
    const index = removed.findIndex(passage => passage.ordinal === change.after!.ordinal);
    if (index !== -1) { change.kind = "modified"; change.before = removed.splice(index, 1)[0]; }
  }
  return [...changes, ...removed.map(passage => ({ kind: "deleted" as const, before: passage }))];
}

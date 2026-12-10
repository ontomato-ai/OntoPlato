import {
  knowledgeMentionProposalSchema,
  type KnowledgeMentionProposal,
  type KnowledgeObjectRef,
  type KnowledgePassage,
} from "@ontomato/contracts/episteme";

export function knowledgeObjectKey(ref: KnowledgeObjectRef): string {
  return JSON.stringify([ref.domainId, ref.className, ref.objectId]);
}

/** Candidates must come from the ontology's authorized object lookup, not model output. */
export function validateKnowledgeMentions(
  passage: KnowledgePassage,
  candidates: readonly KnowledgeObjectRef[],
  proposals: readonly unknown[],
): { accepted: KnowledgeMentionProposal[]; rejected: number } {
  const allowed = new Set(candidates.filter(ref => ref.domainId === passage.domainId).map(knowledgeObjectKey));
  const seen = new Set<string>();
  const accepted: KnowledgeMentionProposal[] = [];
  let rejected = 0;
  for (const proposal of proposals) {
    const parsed = knowledgeMentionProposalSchema.safeParse(proposal);
    if (!parsed.success) { rejected++; continue; }
    const mention = parsed.data;
    const key = JSON.stringify([mention.start, mention.end, knowledgeObjectKey(mention.target)]);
    if (mention.passageId !== passage.id || mention.target.domainId !== passage.domainId
      || !allowed.has(knowledgeObjectKey(mention.target))
      || passage.text.slice(mention.start, mention.end) !== mention.quote
      || mention.end > passage.text.length || seen.has(key)) {
      rejected++;
      continue;
    }
    seen.add(key);
    accepted.push(mention);
  }
  return { accepted, rejected };
}

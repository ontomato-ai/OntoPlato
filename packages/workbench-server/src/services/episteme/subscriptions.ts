import { resolveKnowledgeDefinitionScope } from "./definition-scope";
import { epistemePost, queryKnowledge, type EpistemeCaller } from "./service";

type Row = Record<string, any>;
export async function listKnowledgeNotifications(caller: EpistemeCaller, space: string) {
  const condition = { field: "space_id", operator: "=", value: space };
  const [subscriptions, changes, receipts] = await Promise.all([
    queryKnowledge(caller, "subscription", condition), queryKnowledge(caller, "change", condition), queryKnowledge(caller, "notice", condition),
  ]);
  const result: Row[] = [];
  for (const subscription of subscriptions.filter(row => row.state === "active" && row.created_by === caller.userId)) {
    let scope: Row;
    try { scope = JSON.parse(String(subscription.scope_json)); } catch { continue; }
    let objects: Set<string> | undefined;
    if (scope.kind === "object") {
      try { await epistemePost(caller, "check-object", scope); } catch { continue; }
      objects = new Set([JSON.stringify([scope.class_name, scope.object_id])]);
    } else if (scope.kind === "definition") {
      try {
        const resolved = await resolveKnowledgeDefinitionScope(caller, caller.credentials, scope.definition_id, scope.parameters ?? {});
        objects = new Set(resolved.objects.map(object => JSON.stringify([object.className, object.objectId])));
      } catch { continue; }
    } else if (scope.kind !== "space") continue;
    for (const change of changes) {
      if (String(change.created_at) < String(subscription.created_at)) continue;
      let refs: Row[];
      try { refs = JSON.parse(String(change.object_refs_json ?? "[]")); } catch { continue; }
      if (objects && !refs.some(ref => objects!.has(JSON.stringify([ref.class_name, ref.object_id])))) continue;
      result.push({ subscription_id: subscription.id, subscription_title: subscription.title, change_id: change.id,
        document_id: change.document_id, version_id: change.version_id, kind: change.kind, created_at: change.created_at,
        read: receipts.some(row => row.subscription_id === subscription.id && row.change_id === change.id) });
    }
  }
  return result.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
}

package io.ontomato.dataengine.service;

import java.util.Map;

import com.alibaba.fastjson2.JSONObject;

/**
 * A mutable copy-on-write ontology rule. When copied from a cached snapshot, the
 * original revision travels with the draft so the repository can reject stale writes.
 */
public final class OntologyRuleDraft extends JSONObject {
	private final Long expectedRevision;

	private OntologyRuleDraft(Long expectedRevision) {
		this.expectedRevision = expectedRevision;
	}

	public static OntologyRuleDraft copyForUpdate(Map<String, Object> source) {
		if (source == null) return null;
		OntologyRuleDraft draft = new OntologyRuleDraft(expectedRevision(source));
		OntologyRuleSnapshot.copyInto(source, draft);
		return draft;
	}

	public Long expectedRevision() {
		return expectedRevision;
	}

	private static Long expectedRevision(Map<String, Object> source) {
		if (source instanceof OntologyRuleSnapshot snapshot) return snapshot.revision();
		if (source instanceof OntologyRuleDraft draft) return draft.expectedRevision();
		return null;
	}
}

package io.ontomato.dataengine.service;

import java.lang.reflect.Array;
import java.util.List;
import java.util.Map;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * One revision of a domain's ontology rule, kept as the canonical in-process read view.
 *
 * <p>Callers must treat the returned map as read-only. Mutable operations take a
 * {@link OntologyRuleDraft} through {@link OntologyRuleDraft#copyForUpdate(Map)},
 * which preserves the revision that the write must still match.</p>
 */
public final class OntologyRuleSnapshot extends JSONObject {
	private final long revision;

	private OntologyRuleSnapshot(long revision) {
		this.revision = revision;
	}

	public static OntologyRuleSnapshot of(long revision, Map<String, ?> content) {
		if (revision < 1) throw new IllegalArgumentException("Ontology rule revision must be positive");
		OntologyRuleSnapshot snapshot = new OntologyRuleSnapshot(revision);
		copyInto(content, snapshot);
		return snapshot;
	}

	public long revision() {
		return revision;
	}

	static void copyInto(Map<?, ?> source, Map<String, Object> target) {
		source.forEach((key, value) -> target.put(String.valueOf(key), copyValue(value)));
	}

	private static Object copyValue(Object value) {
		if (value instanceof Map<?, ?> map) {
			JSONObject copy = new JSONObject();
			copyInto(map, copy);
			return copy;
		}
		if (value instanceof List<?> list) {
			JSONArray copy = new JSONArray(list.size());
			for (Object item : list) copy.add(copyValue(item));
			return copy;
		}
		if (value != null && value.getClass().isArray()) {
			int length = Array.getLength(value);
			JSONArray copy = new JSONArray(length);
			for (int index = 0; index < length; index++) copy.add(copyValue(Array.get(value, index)));
			return copy;
		}
		return value;
	}
}

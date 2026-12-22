package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONObject;

class OntologyRuleSnapshotTest {
	@Test
	void mutableCopyCarriesRevisionAndDoesNotShareNestedJsonWithTheSnapshot() {
		JSONObject source = JSONObject.parseObject("""
				{"datasetdesc":"before","classDef":[{"className":"Device","attrs":[
				  {"name":"id","type":"varchar"}
				]}]}
				""");
		OntologyRuleSnapshot snapshot = OntologyRuleSnapshot.of(7, source);

		OntologyRuleDraft draft = OntologyRuleDraft.copyForUpdate(snapshot);
		draft.put("datasetdesc", "after");
		draft.getJSONArray("classDef").getJSONObject(0).getJSONArray("attrs")
				.getJSONObject(0).put("type", "text");

		assertEquals(7L, draft.expectedRevision());
		assertEquals("before", snapshot.getString("datasetdesc"));
		assertEquals("varchar", snapshot.getJSONArray("classDef").getJSONObject(0).getJSONArray("attrs")
				.getJSONObject(0).getString("type"));
		assertFalse(draft.toJSONString().contains("expectedRevision"));
		assertFalse(snapshot.toJSONString().contains("\"revision\""));
	}

	@Test
	void plainMapsDoNotInventAnExpectedRevision() {
		Map<String, Object> plain = Map.of("classDef", List.of());

		OntologyRuleDraft draft = OntologyRuleDraft.copyForUpdate(plain);

		assertNull(draft.expectedRevision());
		assertEquals(List.of(), draft.get("classDef"));
	}
}

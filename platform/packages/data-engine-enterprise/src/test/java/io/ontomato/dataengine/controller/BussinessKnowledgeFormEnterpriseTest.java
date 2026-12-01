package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.dao.KnowledgeEntity;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.KnowledgeTagConfig;
import io.ontomato.dataengine.service.impl.LangServiceImpl;

/** The enterprise edition's tag values are its data; its language packs only name them. */
class BussinessKnowledgeFormEnterpriseTest {

	private static JSONObject field(JSONObject form, String path) {
		for (Object item : form.getJSONArray("fields"))
			if (path.equals(((JSONObject) item).getString("path")))
				return (JSONObject) item;
		throw new AssertionError("No field " + path);
	}

	private static KnowledgeTagConfig editionTags() throws Exception {
		return new KnowledgeTagConfig(
				JSON.parseObject(Files.readString(Path.of("conf-defaults/business-knowledge.json"))));
	}

	private static LangServiceImpl languagePack(String locale, Path path) throws Exception {
		var lang = new LangServiceImpl();
		ReflectionTestUtils.setField(lang, "langMap", Map.of(locale, JSON.parseArray(Files.readString(path))));
		return lang;
	}

	@Test
	void theChineseRequestUsesTheEditionsValuesAndChineseNames() throws Exception {
		var lang = languagePack("zh-CN", Path.of("conf-defaults/lang/zh-CN.json"));
		var entity = new KnowledgeEntity();
		entity.setKnowledgeID("k1");
		entity.setKnowledgeTitle("退款规则");
		entity.setKnowledgeText("七天内");
		entity.setKnowledgeTags(List.of("业务"));
		entity.setStatus(0);
		var knowledge = mock(KnowledgeService.class);
		when(knowledge.getBussinessKnowledge("domain-a")).thenReturn(Map.of("k1", entity));

		var request = new HashMap<String, Object>();
		request.put("target", Map.of("kind", "object", "objectType", "platform:BusinessKnowledge", "primaryKey", "k1"));
		request.put("changedField", null);
		JSONObject form = BussinessKnowledgeForm.describe("zh-CN", "domain-a", request, knowledge, lang, editionTags());

		var tags = field(form, "/knowledgeTags").getJSONObject("control").getJSONArray("options");
		assertEquals(List.of("通用", "业务", "技术"), List.of(
				tags.getJSONObject(0).getString("value"),
				tags.getJSONObject(1).getString("value"),
				tags.getJSONObject(2).getString("value")));
		assertEquals(List.of("通用", "业务", "技术"), List.of(
				tags.getJSONObject(0).getString("label"),
				tags.getJSONObject(1).getString("label"),
				tags.getJSONObject(2).getString("label")));

		var status = field(form, "/status").getJSONObject("control").getJSONArray("options");
		assertEquals("待审核", status.getJSONObject(0).getString("label"));
		assertEquals("已通过", status.getJSONObject(1).getString("label"));
		assertEquals("知识标题", field(form, "/knowledgeTitle").getString("label"));
		assertEquals("业务", form.getJSONObject("values").getJSONArray("knowledgeTags").getString(0));
	}

	@Test
	void theEnglishRequestKeepsTheEditionsChineseValuesAndUsesEnglishNames() throws Exception {
		var lang = languagePack("en", Path.of("../../../ontomato/packages/data-engine-core/conf-defaults/lang/en.json"));

		var request = new HashMap<String, Object>();
		request.put("target", Map.of("kind", "draft"));
		request.put("changedField", null);
		JSONObject form = BussinessKnowledgeForm.describe("en", "domain-a", request, null, lang, editionTags());

		var tags = field(form, "/knowledgeTags").getJSONObject("control").getJSONArray("options");
		assertEquals(List.of("通用", "业务", "技术"), List.of(
				tags.getJSONObject(0).getString("value"),
				tags.getJSONObject(1).getString("value"),
				tags.getJSONObject(2).getString("value")));
		assertEquals(List.of("General", "Business", "Tech"), List.of(
				tags.getJSONObject(0).getString("label"),
				tags.getJSONObject(1).getString("label"),
				tags.getJSONObject(2).getString("label")));
	}
}

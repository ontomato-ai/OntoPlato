package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.dao.KnowledgeEntity;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.KnowledgeTagConfig;
import io.ontomato.dataengine.service.impl.LangServiceImpl;
import io.ontomato.dataengine.util.SpringBeanUtil;

/**
 * The form request carries nested objects and arrays; this boundary test passes the body through the real Jackson
 * converter so a change that binds them as another type is caught before a request reaches the owner.
 */
class BussinessKnowledgeFormBoundaryTest {

	private final AdminController controller = new AdminController();
	private final KnowledgeService knowledge = mock(KnowledgeService.class);
	private final User user = mock(User.class);
	private final LangServiceImpl lang = new LangServiceImpl();

	@BeforeEach
	void setup() throws Exception {
		when(user.getDomainId()).thenReturn("domain-a");
		var identity = mock(SaTokenIdentityService.class);
		when(identity.getCurrentUser()).thenReturn(user);
		var context = new GenericApplicationContext();
		context.registerBean(SaTokenIdentityService.class, () -> identity);
		context.refresh();
		new SpringBeanUtil().setApplicationContext(context);

		var english = JSON.parseArray(Files.readString(Path.of("conf-defaults/lang/en.json")));
		ReflectionTestUtils.setField(lang, "langMap", Map.of("en", english));
		var tags = new KnowledgeTagConfig(JSON.parseObject(Files.readString(Path.of("conf-defaults/business-knowledge.json"))));
		ReflectionTestUtils.setField(controller, "knowledgeService", knowledge);
		ReflectionTestUtils.setField(controller, "langService", lang);
		ReflectionTestUtils.setField(controller, "knowledgeTagConfig", tags);
	}

	@Test
	void jacksonHandsTheNestedTargetAndValuesToTheFormAsMaps() throws Exception {
		var entity = new KnowledgeEntity();
		entity.setKnowledgeID("k1");
		entity.setKnowledgeTitle("Refund rule");
		entity.setKnowledgeText("Within 7 days");
		entity.setKnowledgeTags(List.of("Business"));
		entity.setStatus(1);
		when(knowledge.getBussinessKnowledge("domain-a")).thenReturn(Map.of("k1", entity));

		var mvc = MockMvcBuilders.standaloneSetup(controller)
				.setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
		var response = mvc.perform(post("/admin/bussinessKnowledge/form")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("{\"target\":{\"kind\":\"object\",\"objectType\":\"platform:BusinessKnowledge\","
						+ "\"primaryKey\":\"k1\"},"
						+ "\"values\":{\"knowledgeTitle\":\"Refund rule v2\",\"knowledgeText\":\"Within 14 days\","
						+ "\"knowledgeTags\":[\"Business\"],\"status\":0},"
						+ "\"changedField\":null}"))
				.andExpect(status().isOk()).andReturn().getResponse();

		JSONObject body = JSON.parseObject(response.getContentAsString());
		assertTrue(body.getBooleanValue("success"));
		JSONObject form = body.getJSONObject("data");
		JSONObject values = form.getJSONObject("values");
		assertEquals("k1", values.getString("knowledgeID"));
		assertEquals("Refund rule v2", values.getString("knowledgeTitle"));
		assertEquals("Within 14 days", values.getString("knowledgeText"));
		assertEquals(0, values.getIntValue("status"));
		assertEquals("/admin/editBussinessKnowledge", form.getJSONObject("save").getString("path"));
		verify(knowledge).getBussinessKnowledge("domain-a");
	}

	/**
	 * An agent's draft reaches the save with only the fields it changed. Over the real JSON binding, the edit keeps the
	 * entry's other values and the create takes a new entry's defaults, instead of failing on the missing tags and status.
	 */
	@Test
	void savesOverHttpWithOnlyTheChangedFieldsKeepTheRest() throws Exception {
		var entity = new KnowledgeEntity();
		entity.setKnowledgeID("k1");
		entity.setKnowledgeTitle("Refund rule");
		entity.setKnowledgeText("Within 7 days");
		entity.setKnowledgeTags(List.of("Business"));
		entity.setStatus(0);
		when(knowledge.getBussinessKnowledge("domain-a")).thenReturn(Map.of("k1", entity));
		when(knowledge.addBussinessKnowledge("", "Cutoff", "Before 18:00", 1, List.of(), user)).thenReturn("knowledge_1");
		var mvc = MockMvcBuilders.standaloneSetup(controller)
				.setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

		var edit = mvc.perform(post("/admin/editBussinessKnowledge")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("{\"knowledgeID\":\"k1\",\"knowledgeText\":\"Within 14 days\"}"))
				.andExpect(status().isOk()).andReturn().getResponse();
		assertTrue(JSON.parseObject(edit.getContentAsString()).getBooleanValue("success"), edit.getContentAsString());
		verify(knowledge).editBussinessKnowledge("k1", "Refund rule", "Within 14 days", 0, List.of("Business"), user);

		var create = mvc.perform(post("/admin/addBussinessKnowledge")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("{\"knowledgeTitle\":\"Cutoff\",\"knowledgeText\":\"Before 18:00\"}"))
				.andExpect(status().isOk()).andReturn().getResponse();
		JSONObject created = JSON.parseObject(create.getContentAsString());
		assertTrue(created.getBooleanValue("success"), create.getContentAsString());
		assertEquals("knowledge_1", created.getJSONObject("data").getString("id"));
	}

	@Test
	void declaredSaveKeepsUntouchedFieldsAndRejectsAConflictingId() throws Exception {
		var entity = new KnowledgeEntity();
		entity.setKnowledgeID("k1");
		entity.setKnowledgeTitle("Refund rule");
		entity.setKnowledgeText("Within 7 days");
		entity.setKnowledgeTags(List.of("Business"));
		entity.setStatus(0);
		when(knowledge.getBussinessKnowledge("domain-a")).thenReturn(Map.of("k1", entity));
		when(knowledge.addBussinessKnowledge("", "", "Within 30 days", 1, List.of(), user)).thenReturn("k-new");
		var mvc = MockMvcBuilders.standaloneSetup(controller)
				.setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
		var selected = JSONObject.of("kind", "object", "objectType", BussinessKnowledgeForm.OBJECT_TYPE, "primaryKey", "k1");
		var save = post(BusinessKnowledgePanelOperations.PATH + "/save").header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON);

		var input = JSONObject.of("values", JSONObject.of("knowledgeID", "other", "knowledgeTitle", "Stale",
				"knowledgeText", "Within 14 days", "knowledgeTags", List.of("Updated"), "status", 1),
				"submittedFields", List.of("/knowledgeText", "/knowledgeTags/0"));
		mvc.perform(save.content(JSONObject.of("target", selected, "input", input).toJSONString()))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.kind").value("success"))
				.andExpect(jsonPath("$.data").isEmpty());
		verify(knowledge).editBussinessKnowledge("k1", "Refund rule", "Within 14 days", 0, List.of("Updated"), user);

		input.put("submittedFields", List.of("/knowledgeID"));
		mvc.perform(save.content(JSONObject.of("target", selected, "input", input).toJSONString()))
				.andExpect(status().isBadRequest())
				.andExpect(jsonPath("$.kind").value("refusal"))
				.andExpect(jsonPath("$.code").value("TARGET_ID_MISMATCH"))
				.andExpect(jsonPath("$.message").value("The values name another entry"));

		var draft = JSONObject.of("kind", "draft");
		var draftInput = JSONObject.of("values", JSONObject.of("knowledgeID", "", "knowledgeText", "Within 30 days"));
		mvc.perform(save.content(JSONObject.of("target", draft, "input", draftInput).toJSONString()))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.kind").value("success"))
				.andExpect(jsonPath("$.data.id").value("k-new"));
		draftInput.getJSONObject("values").put("knowledgeID", "k1");
		mvc.perform(save.content(JSONObject.of("target", draft, "input", draftInput).toJSONString()))
				.andExpect(status().isBadRequest())
				.andExpect(jsonPath("$.kind").value("refusal"))
				.andExpect(jsonPath("$.code").value("TARGET_ID_MISMATCH"))
				.andExpect(jsonPath("$.message").value("A new entry cannot carry a knowledge id"));

		var overlongInput = JSONObject.of("values", JSONObject.of("knowledgeTitle", "a".repeat(501),
				"knowledgeText", "Within 30 days"));
		mvc.perform(save.content(JSONObject.of("target", draft, "input", overlongInput).toJSONString()))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.kind").value("refusal"))
				.andExpect(jsonPath("$.code").value("KNOWLEDGE_TITLE_TOO_LONG"))
				.andExpect(jsonPath("$.errors[0].field").value("/knowledgeTitle"))
				.andExpect(jsonPath("$.errors[0].code").value("value_too_long"));

		var approve = post(BusinessKnowledgePanelOperations.PATH + "/approve").header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON);
		mvc.perform(approve.content(JSONObject.of("target", selected, "input", JSONObject.of()).toJSONString()))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.kind").value("success"))
				.andExpect(jsonPath("$.data").isEmpty());
		verify(knowledge).editBussinessKnowledge("k1", "Refund rule", "Within 7 days", 1, List.of("Business"), user);
	}

	@Test
	void malformedPanelRequestsKeepTheirSpecificLocalizedBadRequestReasons() throws Exception {
		var mvc = MockMvcBuilders.standaloneSetup(controller)
				.setControllerAdvice(new BaseControllerAdvice())
				.setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
		record InvalidCall(String path, String body, String reason) {}
		var cases = List.of(
				new InvalidCall("/save", "{}", "需要指定业务知识目标"),
				new InvalidCall("/save", "{\"target\":{\"kind\":\"draft\"}}", "需要提供业务知识表单值"),
				new InvalidCall("/save", "{\"target\":{\"kind\":\"draft\"},\"input\":{\"values\":{},\"submittedFields\":[\"invalid\"]}}",
						"需要提供有效的已提交字段指针"),
				new InvalidCall("/record", "{}", "需要提供业务知识 ID"),
				new InvalidCall("/approve", "{}", "需要指定业务知识目标"),
				new InvalidCall("/approve", "{\"target\":{\"kind\":\"draft\"},\"input\":{}}", "需要指定业务知识目标"),
				new InvalidCall("/inspect-delete", "{\"calls\":[{\"target\":{\"kind\":\"draft\"}}]}", "需要指定业务知识目标"));
		for (var item : cases) {
			mvc.perform(post(BusinessKnowledgePanelOperations.PATH + item.path())
						.header("Accept-Language", "zh-CN").locale(Locale.SIMPLIFIED_CHINESE)
						.contentType(MediaType.APPLICATION_JSON).content(item.body()))
					.andExpect(status().isBadRequest()).andExpect(jsonPath("$.message").value(item.reason()));
		}
	}

	@Test
	void anUnknownTargetKeepsTheControllersRefusalEnvelope() throws Exception {
		when(knowledge.getBussinessKnowledge("domain-a")).thenReturn(Map.of());

		var mvc = MockMvcBuilders.standaloneSetup(controller)
				.setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
		var response = mvc.perform(post("/admin/bussinessKnowledge/form")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("{\"target\":{\"kind\":\"object\",\"objectType\":\"platform:BusinessKnowledge\","
						+ "\"primaryKey\":\"missing\"},\"changedField\":null}"))
				.andExpect(status().isOk()).andReturn().getResponse();

		JSONObject body = JSON.parseObject(response.getContentAsString());
		assertFalse(body.getBooleanValue("success"));
		assertEquals("Business knowledge not found in the current domain", body.getString("message"));
	}
}

package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.impl.AdminServiceImpl;
import java.sql.ResultSet;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.test.util.ReflectionTestUtils;

class JSONRuleAttributeTypesTest {
	private static final String ATTRIBUTES = """
			[
			  {"name":"id","type":"varchar","primaryKey":true},
			  {"name":"revision","type":"bigint"},
			  {"name":"updated_at","type":"datetime"},
			  {"name":"document","type":"vector"}
			]
			""";

	@Test
	void readsLegacyLedgerTypesWithoutRewritingStorage() {
		var jdbc = mock(JdbcTemplate.class);
		when(jdbc.queryForObject(anyString(), any(RowMapper.class), eq("xingongV2")))
				.thenAnswer(invocation -> {
					ResultSet rs = mock(ResultSet.class);
					when(rs.getString(1)).thenReturn(
							"{\"classDef\":[{\"className\":\"workflow_run\",\"attrs\":" + ATTRIBUTES + "}]}");
					when(rs.getLong(2)).thenReturn(1L);
					return ((RowMapper<?>) invocation.getArgument(1)).mapRow(rs, 0);
				});
		var dao = new JSONRuleDao();
		ReflectionTestUtils.setField(dao, "jdbcTemplate", jdbc);

		assertLedgerTypes(dao.query("xingongV2"));
		verify(jdbc, never()).update(anyString(), any(Object[].class));
	}

	@Test
	void normalizesImportedLedgerBeforeSavingAndRejectsUnknownTypes() {
		var dao = mock(JSONRuleDao.class);
		var admin = new AdminServiceImpl();
		ReflectionTestUtils.setField(admin, "jsonRuleDao", dao);
		var schema = "{\"classDefs\":[{\"name\":\"workflow_run\",\"attrs\":" + ATTRIBUTES + "}]}";

		admin.setPrettyJSONRule(JSONObject.parseObject(schema), "xingongV2");

		@SuppressWarnings("unchecked")
		ArgumentCaptor<Map<String, Object>> saved = ArgumentCaptor.forClass(Map.class);
		verify(dao).save(saved.capture(), eq("xingongV2"));
		assertLedgerTypes(saved.getValue());

		clearInvocations(dao);
		assertThrows(IllegalArgumentException.class, () ->
				admin.setPrettyJSONRule(JSONObject.parseObject(schema.replace("bigint", "geometry")), "xingongV2"));
		verifyNoInteractions(dao);
	}

	@Test
	void rejectsDuplicateAndEmptyAttributeNamesOnSaveAndImportNamingClassAndAttribute() {
		var dao = mock(JSONRuleDao.class);
		var admin = new AdminServiceImpl();
		ReflectionTestUtils.setField(admin, "jsonRuleDao", dao);
		ReflectionTestUtils.setField(admin, "langService", (LangService) (lang, key) -> switch (key) {
			case "Admin.model.duplicateAttribute" -> "Class %s (%s) has duplicate attribute %s";
			case "Admin.model.emptyAttributeName" -> "Class %s (%s) has an empty attribute name";
			default -> throw new AssertionError(key);
		});

		var duplicateImport = JSONObject.parseObject("""
				{"classDefs":[{"name":"person","attrs":[
				  {"name":"id","type":"varchar","primaryKey":true},
				  {"name":"sex","type":"varchar"},
				  {"name":"sex ","type":"varchar"}
				]}]}
				""");
		var importError = assertThrows(IllegalArgumentException.class,
				() -> admin.setPrettyJSONRule(duplicateImport, "domain-1"));
		assertTrue(importError.getMessage().contains("person"), importError.getMessage());
		assertTrue(importError.getMessage().contains("sex"), importError.getMessage());
		verifyNoInteractions(dao);

		var duplicateWrite = JSONObject.parseObject("""
				{"classDef":[{"className":"org","attrs":[
				  {"name":"id","type":"varchar","primaryKey":true},
				  {"name":"code","type":"varchar"},
				  {"name":"code","type":"varchar"}
				]}]}
				""");
		var writeError = assertThrows(IllegalArgumentException.class,
				() -> admin.writeJSONRule(duplicateWrite, "domain-1"));
		assertTrue(writeError.getMessage().contains("org"), writeError.getMessage());
		assertTrue(writeError.getMessage().contains("code"), writeError.getMessage());
		verifyNoInteractions(dao);

		var blankName = JSONObject.parseObject("""
				{"classDef":[{"className":"org","attrs":[
				  {"name":"id","type":"varchar","primaryKey":true},
				  {"name":"   ","type":"varchar"}
				]}]}
				""");
		var blankError = assertThrows(IllegalArgumentException.class,
				() -> admin.writeJSONRule(blankName, "domain-1"));
		assertTrue(blankError.getMessage().contains("org"), blankError.getMessage());
		verifyNoInteractions(dao);
	}

	@Test
	void savesAndImportsAClassWithoutDeclaringItsImplicitKeyAndRejectsTwoDeclarations() {
		var dao = mock(JSONRuleDao.class);
		var admin = new AdminServiceImpl();
		ReflectionTestUtils.setField(admin, "jsonRuleDao", dao);
		var legacy = JSONObject.parseObject("""
				{"classDef":[{"className":"staff","attrs":[{"name":"name","type":"varchar"}]}]}
				""");
		admin.writeJSONRule(legacy, "domain");
		verify(dao).save(legacy, "domain");
		assertEquals("name", legacy.getJSONArray("classDef").getJSONObject(0).getJSONArray("attrs").getJSONObject(0).getString("name"));

		admin.setPrettyJSONRule(JSONObject.parseObject("""
				{"classDefs":[{"name":"staff","attrs":[{"name":"name","type":"varchar"}]}]}
				"""), "import-domain");
		verify(dao).save(anyMap(), eq("import-domain"));

		clearInvocations(dao);
		var invalid = JSONObject.parseObject("""
				{"classDef":[{"className":"staff","attrs":[
				  {"name":"id","type":"varchar","primaryKey":true},
				  {"name":"code","type":"varchar","primaryKey":true,"enable":false}
				]}]}
				""");
		var error = assertThrows(IllegalArgumentException.class, () -> admin.writeJSONRule(invalid, "domain"));
		assertTrue(error.getMessage().contains("at most one"), error.getMessage());
		verifyNoInteractions(dao);
	}


	private static void assertLedgerTypes(Map<String, Object> rule) {
		var attributes = new JSONObject(rule).getJSONArray("classDef").getJSONObject(0).getJSONArray("attrs");
		assertEquals("long", attributes.getJSONObject(1).getString("type"));
		assertEquals("datetime", attributes.getJSONObject(2).getString("type"));
		assertEquals("vector", attributes.getJSONObject(3).getString("type"));
	}
}

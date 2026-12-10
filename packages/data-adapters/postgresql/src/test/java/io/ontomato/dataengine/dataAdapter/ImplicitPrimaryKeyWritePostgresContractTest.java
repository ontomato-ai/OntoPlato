package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.util.ReflectionTestUtils;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.impl.VectorResourceServiceImpl;
import io.ontomato.dataengine.service.impl.WriteFunctionOperationServiceImpl;

/**
 * Writes keyed by the implicit {@code id} of a class that declares no primary key: update and delete by
 * {@code id}, and writing a vector attribute back to one object, on a real PostgreSQL through the platform
 * services that hand the class definition to the adapter.
 */
class ImplicitPrimaryKeyWritePostgresContractTest {

	private static final String DOMAIN = "implicit-pk";

	@Test
	void updateDeleteAndVectorWriteBackOfAClassWithoutADeclaredPrimaryKeyAreKeyedById() throws Exception {
		String url = Objects.requireNonNull(System.getenv("ONTOMATO_TEST_POSTGRES_URL"),
				"ONTOMATO_TEST_POSTGRES_URL is required; database tests must not skip");
		String user = System.getenv("ONTOMATO_TEST_POSTGRES_USER");
		String password = System.getenv("ONTOMATO_TEST_POSTGRES_PASSWORD");
		var admin = new JdbcTemplate(new DriverManagerDataSource(url, user, password));
		String schema = "implicit_pk_writes_" + UUID.randomUUID().toString().replace("-", "");
		admin.execute("CREATE SCHEMA " + schema);
		try {
			String scoped = url + (url.contains("?") ? "&" : "?") + "currentSchema=" + schema;
			var jdbc = new JdbcTemplate(new DriverManagerDataSource(scoped, user, password));
			jdbc.execute("CREATE TABLE staff (id varchar, label varchar, docs text)");
			jdbc.execute("INSERT INTO staff VALUES ('s1', 'A', '[{\"path\":\"a\",\"text\":\"x\"},{\"path\":\"b\",\"text\":\"y\"}]'),"
					+ " ('s2', 'B', null), ('s3', 'C', null)");
			Map<String, Object> model = JSONObject.of(
					"classDef", JSONArray.of(JSONObject.of("className", "staff", "attrs", JSONArray.of(
							JSONObject.of("name", "label", "type", "varchar"),
							JSONObject.of("name", "docs", "type", "vector")))),
					"relationship_rule", new JSONObject());
			String storedModel = JSONObject.toJSONString(model);

			var connection = new DataAdapterConnection();
			connection.put("url", scoped);
			connection.put("user", user);
			connection.put("password", password);
			var config = new BusinessConfig();
			config.setDataAdapter("postgresql");
			config.getDataAdapterConnections().put("postgresql", connection);
			var configs = mock(BusinessConfigService.class);
			when(configs.get(DOMAIN)).thenReturn(config);
			var rules = mock(JSONRuleDao.class);
			when(rules.adapterView(org.mockito.ArgumentMatchers.anyString())).thenCallRealMethod();
			when(rules.query(DOMAIN)).thenReturn(model);
			var registry = new DataAdapterRegistry(List.of(new PostgreAdapterProvider()), new DataRagConfig(), new JdbcProps());
			var vectorRecords = mock(VectorResourceDao.class);

			var writes = new WriteFunctionOperationServiceImpl();
			ReflectionTestUtils.setField(writes, "jsonRuleDao", rules);
			ReflectionTestUtils.setField(writes, "dataRagConfig", new DataRagConfig());
			ReflectionTestUtils.setField(writes, "dataAdapterRegistry", registry);
			ReflectionTestUtils.setField(writes, "businessConfigService", configs);
			ReflectionTestUtils.setField(writes, "vectorResourceDao", vectorRecords);
			var vectors = new VectorResourceServiceImpl();
			ReflectionTestUtils.setField(vectors, "jsonRuleDao", rules);
			ReflectionTestUtils.setField(vectors, "dataAdapterRegistry", registry);
			ReflectionTestUtils.setField(vectors, "businessConfigService", configs);
			ReflectionTestUtils.setField(vectors, "vectorResourceDao", vectorRecords);

			writes.update("staff", JSONObject.of("label", "Z"), byId("s1"), null, DOMAIN);
			assertEquals(List.of(Map.of("id", "s1", "label", "Z"), Map.of("id", "s2", "label", "B"),
					Map.of("id", "s3", "label", "C")), jdbc.queryForList("SELECT id, label FROM staff ORDER BY id"));

			vectors.deleteAndDetach("staff", "docs", "s1", "a", DOMAIN);
			verify(vectorRecords).delete("staff", "docs", "s1", "a", DOMAIN);
			assertEquals(JSONArray.of(JSONObject.of("path", "b", "text", "y")),
					JSONArray.parseArray(jdbc.queryForObject("SELECT docs FROM staff WHERE id = 's1'", String.class)));

			writes.delete("staff", byId("s2"), null, DOMAIN);
			verify(vectorRecords).deleteByObjectId("staff", "docs", "s2", DOMAIN);
			assertEquals(List.of("s1", "s3"), jdbc.queryForList("SELECT id FROM staff ORDER BY id", String.class));

			assertEquals(storedModel, JSONObject.toJSONString(model));
		} finally {
			admin.execute("DROP SCHEMA " + schema + " CASCADE");
		}
	}

	private static JSONObject byId(String id) {
		return JSONObject.of("field", "id", "operator", "=", "value", id);
	}
}

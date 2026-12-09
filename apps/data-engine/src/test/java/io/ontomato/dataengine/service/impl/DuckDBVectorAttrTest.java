package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.io.ByteArrayInputStream;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.util.ReflectionTestUtils;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.VectorResource;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DuckDBAdapterProvider;
import io.ontomato.dataengine.service.BusinessConfigService;

/**
 * The vector attribute round-trips through a real embedded DuckDB file, reached the way the service reaches any
 * adapter: registry, installed module, saved connection. Only the vector store and the rule store are stand-ins.
 */
class DuckDBVectorAttrTest {

	private static final Map<String, Object> PRODUCT = Map.of("className", "product", "attrs", List.of(
			Map.of("name", "code", "type", "varchar", "primaryKey", true),
			Map.of("name", "photos", "type", "vector")));
	private static final Map<String, Object> JSON_RULE = Map.of("classDef", List.of(PRODUCT));

	private final VectorResourceServiceImpl service = new VectorResourceServiceImpl();
	private final VectorResourceDao vectorResourceDao = mock(VectorResourceDao.class);
	private DataAdapter adapter;

	@BeforeEach
	void createTable(@TempDir Path dir) throws Exception {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", "jdbc:duckdb:" + dir.resolve("vector.duckdb"));
		BusinessConfig businessConfig = new BusinessConfig();
		businessConfig.setDataAdapter("duckdb");
		businessConfig.getDataAdapterConnections().put("duckdb", connection);
		DataAdapterRegistry registry = new DataAdapterRegistry(List.of(new DuckDBAdapterProvider()), new DataRagConfig(), new io.ontomato.dataengine.core.db.jdbc.JdbcProps());
		adapter = registry.create(businessConfig, JSON_RULE);

		adapter.createClass("", PRODUCT);
		JSONObject shared = new JSONObject();
		shared.put("code", "O'1");
		shared.put("photos", JSON.parseArray("[{\"path\":\"idx/old.png\",\"text\":\"it's old\"}]"));
		JSONObject other = new JSONObject();
		other.put("code", "O2");
		adapter.insertObjects("", PRODUCT, new JSONArray(List.of(shared, other)));

		JSONRuleDao jsonRuleDao = mock(JSONRuleDao.class);
		when(jsonRuleDao.adapterView(org.mockito.ArgumentMatchers.anyString())).thenCallRealMethod();
		when(jsonRuleDao.query("d1")).thenReturn(JSON_RULE);
		BusinessConfigService businessConfigService = mock(BusinessConfigService.class);
		when(businessConfigService.get("d1")).thenReturn(businessConfig);
		ReflectionTestUtils.setField(service, "vectorResourceDao", vectorResourceDao);
		ReflectionTestUtils.setField(service, "jsonRuleDao", jsonRuleDao);
		ReflectionTestUtils.setField(service, "businessConfigService", businessConfigService);
		ReflectionTestUtils.setField(service, "dataAdapterRegistry", registry);
	}

	@Test
	void anInsertedArrayReadsBackForAQuotedId() throws Exception {
		assertEquals(JSON.parseArray("[{\"path\":\"idx/old.png\",\"text\":\"it's old\"}]"),
				adapter.queryVectorAttr(PRODUCT, "photos", "O'1"));
		assertEquals(new JSONArray(), adapter.queryVectorAttr(PRODUCT, "photos", "O2"));
	}

	@Test
	void uploadThenDeleteRewritesOnlyThatObjectsAttribute() throws Exception {
		when(vectorResourceDao.insert(any(), any(), eq("png"), eq("d1"), org.mockito.ArgumentMatchers.isNull())).thenAnswer(call -> {
			VectorResource saved = call.getArgument(0);
			saved.setPath("idx/new.png");
			return saved;
		});
		VectorResource resource = new VectorResource();
		resource.setClassName("product");
		resource.setAttrName("photos");
		resource.setObjectId("O'1");
		resource.setContent("a 'new' one");

		service.saveAndAttach(resource, new ByteArrayInputStream(new byte[] {1}), "png", "d1");

		assertEquals(JSON.parseArray("[{\"path\":\"idx/old.png\",\"text\":\"it's old\"},{\"path\":\"idx/new.png\",\"text\":\"a 'new' one\"}]"),
				adapter.queryVectorAttr(PRODUCT, "photos", "O'1"));

		service.deleteAndDetach("product", "photos", "O'1", "idx/old.png", "d1");

		assertEquals(JSON.parseArray("[{\"path\":\"idx/new.png\",\"text\":\"a 'new' one\"}]"),
				adapter.queryVectorAttr(PRODUCT, "photos", "O'1"));
		assertEquals(new JSONArray(), adapter.queryVectorAttr(PRODUCT, "photos", "O2"));
	}
}

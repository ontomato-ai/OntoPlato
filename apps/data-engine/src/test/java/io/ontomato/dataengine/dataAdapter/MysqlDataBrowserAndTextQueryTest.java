package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.sql.Connection;
import java.sql.DriverManager;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.impl.DataServiceImpl;
import io.ontomato.dataengine.service.impl.DslServiceImpl;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * End-to-end verification of MySQL data browser pagination search and DSL {@code conditions.text}
 * (including {@code text} columns and field-permission enforcement) against an H2 MySQL-mode database.
 */
class MysqlDataBrowserAndTextQueryTest {

	private static final Map<String, Object> JSON_RULE = JSONObject.parseObject("""
			{"classDef":[{"className":"article","attrs":[
			  {"name":"id","type":"varchar","primaryKey":true,"enable":true},
			  {"name":"title","type":"varchar","bizzkey":true,"enable":true},
			  {"name":"body","type":"text","enable":true},
			  {"name":"secret","type":"varchar","enable":true}
			]}],"relationship_rule":{}}
			""");

	private static MysqlAdapter seedMysqlFixture() throws Exception {
		String url = "jdbc:h2:mem:mysql_browser_" + System.nanoTime()
				+ ";MODE=MySQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1";
		try (Connection conn = DriverManager.getConnection(url, "", "")) {
			conn.createStatement().execute(
					"CREATE TABLE `article` (`id` VARCHAR(20), `title` VARCHAR(100), `body` TEXT, `secret` VARCHAR(100))");
			for (int i = 1; i <= 25; i++) {
				String id = String.format("A%02d", i);
				String title = i == 22 ? "deep_varchar_needle" : "title_" + i;
				String body = i == 24 ? "long content with deep_text_needle inside" : "body_" + i;
				String secret = i == 15 ? "hidden_secret_only" : "sec_" + i;
				conn.createStatement().execute("INSERT INTO `article` VALUES ('" + id + "', '" + title
						+ "', '" + body + "', '" + secret + "')");
			}
		}
		DataAdapterConnection connCfg = new DataAdapterConnection();
		connCfg.put("url", url);
		connCfg.put("user", "");
		connCfg.put("password", "");
		return new MysqlAdapter(connCfg, JSON_RULE);
	}

	private static UserDataPermission restrictedPermission() {
		UserDataPermission permission = new UserDataPermission();
		FieldPermission article = new FieldPermission("article");
		article.getVisibleFields().addAll(List.of("id", "title", "body"));
		permission.addFieldPermission(article);
		permission.getFullRowPermissions().add("article");
		return permission;
	}

	@Test
	void dataBrowserFindsRowsBeyondPageOneAndRespectsFieldPermissions() throws Exception {
		MysqlAdapter adapter = seedMysqlFixture();
		AdminService admin = mock(AdminService.class);
		when(admin.getJSONRule("d1")).thenReturn(JSON_RULE);
		BusinessConfigService configs = mock(BusinessConfigService.class);
		when(configs.get("d1")).thenReturn(new BusinessConfig());
		DataAdapterRegistry registry = mock(DataAdapterRegistry.class);
		when(registry.create(any(), any())).thenReturn(adapter);

		DataServiceImpl dataService = new DataServiceImpl();
		ReflectionTestUtils.setField(dataService, "adminService", admin);
		ReflectionTestUtils.setField(dataService, "businessConfigService", configs);
		ReflectionTestUtils.setField(dataService, "dataAdapterRegistry", registry);
		ReflectionTestUtils.setField(dataService, "dataRagConfig", new DataRagConfig());
		ReflectionTestUtils.setField(dataService, "vectorResourceDao", mock(VectorResourceDao.class));

		UserDataPermission permission = restrictedPermission();

		// Match in varchar column on row 22 (beyond page 1 of size 5)
		JSONObject varcharPage = dataService.getWholeClassDataByPage(
				JSONObject.of("classname", "article", "pagenum", 1, "pagecount", 5, "search", "deep_varchar_needle"),
				"en", permission, "d1");
		assertEquals(1, varcharPage.getIntValue("total_count"));
		assertEquals(1, varcharPage.getJSONArray("data").size());
		assertEquals("A22", varcharPage.getJSONArray("data").getJSONObject(0).getString("id"));

		// Match in text column on row 24 (beyond page 1 of size 5)
		JSONObject textPage = dataService.getWholeClassDataByPage(
				JSONObject.of("classname", "article", "pagenum", 1, "pagecount", 5, "search", "deep_text_needle"),
				"en", permission, "d1");
		assertEquals(1, textPage.getIntValue("total_count"));
		assertEquals(1, textPage.getJSONArray("data").size());
		assertEquals("A24", textPage.getJSONArray("data").getJSONObject(0).getString("id"));

		// Term appearing only in unauthorized 'secret' column must return 0 hits
		JSONObject hiddenPage = dataService.getWholeClassDataByPage(
				JSONObject.of("classname", "article", "pagenum", 1, "pagecount", 5, "search", "hidden_secret_only"),
				"en", permission, "d1");
		assertEquals(0, hiddenPage.getIntValue("total_count"));
		assertTrue(hiddenPage.getJSONArray("data").isEmpty());
	}

	@Test
	void dslTextQueryHonorsPermissionsAndRejectsUnsupportedOptionsOnMysql() throws Exception {
		MysqlAdapter adapter = seedMysqlFixture();
		AdminService admin = mock(AdminService.class);
		when(admin.getJSONRule("d1")).thenReturn(JSON_RULE);
		BusinessConfigService configs = mock(BusinessConfigService.class);
		when(configs.get("d1")).thenReturn(new BusinessConfig());
		DataAdapterRegistry registry = mock(DataAdapterRegistry.class);
		when(registry.create(any(), any())).thenReturn(adapter);

		DslServiceImpl dslService = new DslServiceImpl();
		ReflectionTestUtils.setField(dslService, "adminService", admin);
		ReflectionTestUtils.setField(dslService, "businessConfigService", configs);
		ReflectionTestUtils.setField(dslService, "dataAdapterRegistry", registry);
		ReflectionTestUtils.setField(dslService, "dataRagConfig", new DataRagConfig());
		ReflectionTestUtils.setField(dslService, "vectorResourceDao", mock(VectorResourceDao.class));

		User user = mock(User.class);
		when(user.getDomainId()).thenReturn("d1");
		UserDataPermission permission = restrictedPermission();

		// Explicit unauthorized field -> 403 before adapter creation
		JSONObject forbiddenDsl = textDsl(JSONObject.of("fields", JSONArray.of("secret"), "query", "hidden"));
		ResponseStatusException forbidden = assertThrows(ResponseStatusException.class,
				() -> dslService.executeV1(forbiddenDsl, permission, user));
		assertEquals(403, forbidden.getStatusCode().value());
		verify(registry, never()).create(any(), any());

		// Empty fields searching term only in unauthorized column -> 0 rows
		Map<String, Object> hiddenResult = dslService.executeV1(
				textDsl(JSONObject.of("fields", new JSONArray(), "query", "hidden_secret_only")),
				permission, user);
		assertTrue(rowsOf(hiddenResult).isEmpty());

		// Empty fields searching term in authorized text column -> returns A24
		Map<String, Object> hitResult = dslService.executeV1(
				textDsl(JSONObject.of("fields", new JSONArray(), "query", "deep_text_needle")),
				permission, user);
		JSONArray rows = rowsOf(hitResult);
		assertEquals(1, rows.size());
		assertEquals("A24", rows.getJSONObject(0).getString("id"));

		// Unsupported text options fail explicitly with error
		Map<String, Object> phraseResult = dslService.executeV1(
				textDsl(JSONObject.of("fields", JSONArray.of("body"), "query", "deep", "operator", "phrase")),
				permission, user);
		assertNotNull(phraseResult.get("error"));
		assertTrue(phraseResult.get("error").toString().contains("phrase"), phraseResult.toString());
	}

	private static JSONObject textDsl(JSONObject text) {
		JSONObject object = JSONObject.of("idx", 0, "variable", "a", "class", "article",
				"conditions", JSONObject.of("text", text));
		JSONObject step = JSONObject.of(
				"graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
				"output", JSONObject.of("to_user", true, "fields", JSONArray.of(
						JSONObject.of("variable", "a", "field", "id", "as", "id"))));
		return JSONObject.of("problem", "", "answer", JSONObject.of("steps", JSONArray.of(step)));
	}

	private static JSONArray rowsOf(Map<String, Object> result) {
		return JSONObject.from(result).getJSONArray("data").getJSONObject(0).getJSONArray("answer");
	}
}

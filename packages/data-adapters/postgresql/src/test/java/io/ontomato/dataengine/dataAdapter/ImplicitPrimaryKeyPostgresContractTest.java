package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;

/**
 * Classes that declare no primary key are keyed by the implicit {@code id} column. Reading one object by
 * {@code id} (the object detail) and reading its neighbours through a relationship keyed on {@code id}
 * must work on a real PostgreSQL, with the adapter obtained the way the platform obtains it.
 */
class ImplicitPrimaryKeyPostgresContractTest {

	@Test
	void detailAndNeighboursOfAClassWithoutADeclaredPrimaryKeyAreReadById() throws Exception {
		String url = Objects.requireNonNull(System.getenv("ONTOMATO_TEST_POSTGRES_URL"),
				"ONTOMATO_TEST_POSTGRES_URL is required; database tests must not skip");
		String user = System.getenv("ONTOMATO_TEST_POSTGRES_USER");
		String password = System.getenv("ONTOMATO_TEST_POSTGRES_PASSWORD");
		var admin = new JdbcTemplate(new DriverManagerDataSource(url, user, password));
		String schema = "implicit_pk_" + UUID.randomUUID().toString().replace("-", "");
		admin.execute("CREATE SCHEMA " + schema);
		try {
			String scoped = url + (url.contains("?") ? "&" : "?") + "currentSchema=" + schema;
			var jdbc = new JdbcTemplate(new DriverManagerDataSource(scoped, user, password));
			jdbc.execute("CREATE TABLE org (id varchar, name varchar)");
			jdbc.execute("CREATE TABLE staff (id varchar, org_id varchar, label varchar)");
			jdbc.execute("INSERT INTO org VALUES ('o1', 'North'), ('o2', 'South')");
			jdbc.execute("INSERT INTO staff VALUES ('s1', 'o1', 'A'), ('s2', 'o1', 'B'), ('s3', 'o2', 'C')");
			Map<String, Object> model = JSONObject.of(
					"classDef", JSONArray.of(
							JSONObject.of("className", "org", "attrs",
									JSONArray.of(JSONObject.of("name", "name", "type", "varchar"))),
							JSONObject.of("className", "staff", "attrs", JSONArray.of(
									JSONObject.of("name", "org_id", "type", "varchar"),
									JSONObject.of("name", "label", "type", "varchar")))),
					"relationship_rule", JSONObject.of("works_at", JSONObject.of("fromclass", "staff", "toclass", "org",
							"fromField", "org_id", "toField", "id", "type", OntologyRelation.KIND_FK)));
			String storedModel = JSONObject.toJSONString(model);
			var connection = new DataAdapterConnection();
			connection.put("url", scoped);
			connection.put("user", user);
			connection.put("password", password);
			var config = new BusinessConfig();
			config.setDataAdapter("postgresql");
			config.getDataAdapterConnections().put("postgresql", connection);
			DataAdapter adapter = new DataAdapterRegistry(List.of(new PostgreAdapterProvider()), new DataRagConfig(),
					new JdbcProps()).create(config, model);

			var detail = answer(adapter, """
					{"graph":{"patterns":[{"objects":[{"idx":0,"class":"org","variable":"o",
					  "conditions":{"properties":{"field":"id","operator":"=","value":"o1"}}}]}]},
					 "output":{"to_user":true,"fields":[{"variable":"o","field":"id","as":"id"},
					   {"variable":"o","field":"name","as":"name"}]}}
					""");
			assertEquals(JSONArray.of(JSONObject.of("id", "o1", "name", "North")), detail);

			var neighbours = answer(adapter, """
					{"graph":{"patterns":[{"objects":[
					  {"idx":0,"class":"org","variable":"source",
					   "conditions":{"properties":{"field":"id","operator":"=","value":"o1"}}},
					  {"idx":1,"class":"staff","variable":"target"}],
					  "relationship":[{"from":1,"to":0,"type":["works_at"]}]}]},
					 "output":{"to_user":true,"fields":[{"variable":"target","field":"id","as":"id"},
					   {"variable":"target","field":"label","as":"label"}],
					   "sort":{"fields":[{"variable":"target","field":"id","order":"asc"}]}}}
					""");
			assertEquals(JSONArray.of(JSONObject.of("id", "s1", "label", "A"), JSONObject.of("id", "s2", "label", "B")),
					neighbours);
			assertEquals(storedModel, JSONObject.toJSONString(model));
		} finally {
			admin.execute("DROP SCHEMA " + schema + " CASCADE");
		}
	}

	private static JSONArray answer(DataAdapter adapter, String step) throws Exception {
		var dsl = JSONArray.of(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(JSONObject.parseObject(step)))));
		return JSONArray.parseArray(adapter.executeDsl(dsl.toJSONString(), "test", DslExecutionMode.OPTIMIZED,
				new ArrayList<>())).getJSONObject(0).getJSONArray("answer");
	}
}

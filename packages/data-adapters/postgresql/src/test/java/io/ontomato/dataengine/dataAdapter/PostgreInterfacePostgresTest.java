package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

/** Real PostgreSQL execution of source-local Interface unions and branch-level row permissions. */
class PostgreInterfacePostgresTest {

  @Test
  void executesInterfacePagesRelationsAndAggregatesWithPerBranchRowPermissions() throws Exception {
    String url = System.getenv("ONTOMATO_TEST_POSTGRES_URL");
    Assumptions.assumeTrue(url != null && !url.isBlank(),
        "ONTOMATO_TEST_POSTGRES_URL is required for the real PostgreSQL Interface test");
    String user = System.getenv("ONTOMATO_TEST_POSTGRES_USER");
    String password = System.getenv("ONTOMATO_TEST_POSTGRES_PASSWORD");
    var admin = new JdbcTemplate(new DriverManagerDataSource(url, user, password));
    String schema = "interface_read_" + UUID.randomUUID().toString().replace("-", "");
    admin.execute("CREATE SCHEMA " + schema);
    try {
      String scoped = url + (url.contains("?") ? "&" : "?") + "currentSchema=" + schema;
      var jdbc = new JdbcTemplate(new DriverManagerDataSource(scoped, user, password));
      jdbc.execute("CREATE TABLE airport (id varchar, airport_name varchar, region varchar, alert_id varchar)");
      jdbc.execute("CREATE TABLE plant (id varchar, plant_name varchar, region varchar, alert_id varchar)");
      jdbc.execute("CREATE TABLE alert (id varchar, severity varchar)");
      jdbc.execute("INSERT INTO airport VALUES ('a1','Alpha','east','al_high'),('a2','SecretAirport','west','al_low')");
      jdbc.execute("INSERT INTO plant VALUES ('p1','Gamma','west','al_high'),('p2','SecretPlant','east','al_low')");
      jdbc.execute("INSERT INTO alert VALUES ('al_high','high'),('al_low','low')");

      JSONObject model = ontology();
      DataAdapterConnection connection = new DataAdapterConnection();
      connection.put("url", scoped);
      connection.put("user", user);
      connection.put("password", password);
      PostgreAdapter adapter = new PostgreAdapter(connection, model);
      UserDataPermission permission = permission();

      JSONObject page = execute(adapter, """
          {
            "problem":"Facilities",
            "answer":{"steps":[{
              "graph":{"patterns":[{"objects":[
                {"idx":0,"variable":"facility","class":"Facility"}
              ]}]},
              "output":{"to_user":true,
                "fields":[
                  {"variable":"facility","field":"__ontomato_class","as":"class"},
                  {"variable":"facility","field":"__ontomato_key","as":"key"},
                  {"variable":"facility","field":"name","as":"name"},
                  {"variable":"facility","field":"region","as":"region"}
                ],
                "sort":{"fields":[{"variable":"facility","field":"name","order":"asc"}]},
                "limit":{"count":2,"offset":0}
              }
            }]}
          }
          """, permission);
      JSONArray rows = page.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
      assertEquals(List.of("Alpha", "Gamma"),
          rows.stream().map(value -> JSONObject.from(value).getString("name")).toList());
      assertTrue(rows.stream().noneMatch(value -> JSONObject.from(value).getString("name").startsWith("Secret")));

      JSONObject secondPage = execute(adapter, """
          {
            "problem":"Facilities page 2",
            "answer":{"steps":[{
              "graph":{"patterns":[{"objects":[
                {"idx":0,"variable":"facility","class":"Facility"}
              ]}]},
              "output":{"to_user":true,
                "fields":[
                  {"variable":"facility","field":"__ontomato_class","as":"class"},
                  {"variable":"facility","field":"__ontomato_key","as":"key"},
                  {"variable":"facility","field":"name","as":"name"}
                ],
                "sort":{"fields":[{"variable":"facility","field":"name","order":"asc"}]},
                "limit":{"count":1,"offset":1}
              }
            }]}
          }
          """, permission);
      JSONArray secondRows = secondPage.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
      assertEquals(List.of("Gamma"),
          secondRows.stream().map(value -> JSONObject.from(value).getString("name")).toList());

      JSONObject graph = execute(adapter, """
          {
            "problem":"Facilities and alerts",
            "answer":{"steps":[{
              "graph":{"patterns":[{
                "objects":[
                  {"idx":0,"variable":"facility","class":"Facility"},
                  {"idx":1,"variable":"alert","class":"alert"}
                ],
                "relationship":[
                  {"from":0,"to":1,"type":["facility_has_alert"],"min_hops":1,"max_hops":1}
                ]
              }]},
              "output":{"to_user":true,
                "fields":[
                  {"variable":"facility","field":"__ontomato_class","as":"class"},
                  {"variable":"facility","field":"name","as":"facility_name"},
                  {"variable":"alert","field":"id","as":"alert_id"},
                  {"variable":"alert","field":"severity","as":"severity"}
                ],
                "sort":{"fields":[{"variable":"facility","field":"__ontomato_class","order":"asc"}]}
              }
            }]}
          }
          """, permission);
      JSONArray graphRows = graph.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
      assertEquals(2, graphRows.size(), graphRows.toJSONString());
      assertEquals(java.util.Set.of("airport", "plant"), graphRows.stream()
          .map(value -> JSONObject.from(value).getString("class"))
          .collect(java.util.stream.Collectors.toSet()));
      assertTrue(graphRows.stream().allMatch(value -> "al_high".equals(JSONObject.from(value).getString("alert_id"))));

      JSONObject incoming = execute(adapter, """
          {
            "problem":"Alerts with their airport through an incoming Interface relationship",
            "answer":{"steps":[{
              "graph":{"patterns":[{
                "objects":[
                  {"idx":0,"variable":"alertRecord","class":"AlertRecord"},
                  {"idx":1,"variable":"airport","class":"airport"}
                ],
                "relationship":[
                  {"from":0,"to":1,"type":["belongs_to_airport"],"min_hops":1,"max_hops":1}
                ]
              }]},
              "output":{"to_user":true,
                "fields":[
                  {"variable":"alertRecord","field":"__ontomato_class","as":"alert_class"},
                  {"variable":"alertRecord","field":"__ontomato_key","as":"alert_key"},
                  {"variable":"airport","field":"id","as":"airport_id"}
                ]
              }
            }]}
          }
          """, permission);
      JSONArray incomingRows = incoming.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
      assertEquals(1, incomingRows.size(), incomingRows.toJSONString());
      JSONObject incomingRow = incomingRows.getJSONObject(0);
      assertEquals("alert", incomingRow.getString("alert_class"));
      assertEquals("al_high", incomingRow.getString("alert_key"));
      assertEquals("a1", incomingRow.getString("airport_id"));

      JSONObject aggregate = execute(adapter, """
          {
            "problem":"Facilities by region",
            "answer":{"steps":[{
              "graph":{"patterns":[{"objects":[
                {"idx":0,"variable":"facility","class":"Facility"}
              ]}]},
              "output":{"to_user":true,
                "fields":[
                  {"variable":"facility","field":"region","as":"region"},
                  {"variable":"facility","field":"__ontomato_key","function":"count","as":"total"}
                ],
                "group_by":{"fields":[{"variable":"facility","field":"region"}]},
                "sort":{"fields":[{"variable":"facility","field":"region","order":"asc"}]}
              }
            }]}
          }
          """, permission);
      JSONArray aggregateRows = aggregate.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
      assertEquals(2, aggregateRows.size(), aggregateRows.toJSONString());
      assertEquals(java.util.Set.of("east", "west"), aggregateRows.stream()
          .map(value -> JSONObject.from(value).getString("region"))
          .collect(java.util.stream.Collectors.toSet()));

      UserDataPermission fieldPermission = permission();
      FieldPermission airport = new FieldPermission("airport");
      airport.setVisibleFields(Set.of("id", "airport_name", "region"));
      FieldPermission plant = new FieldPermission("plant");
      plant.setVisibleFields(Set.of("id", "region"));
      plant.setGroupableColumns(Set.of("plant_name"));
      fieldPermission.setFieldPermissions(List.of(airport, plant));
      var visible = QueryPermissions.visibleRule(
          model, fieldPermission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
      PostgreAdapter filteredAdapter = new PostgreAdapter(connection, visible);
      JSONObject masked = execute(filteredAdapter, """
          {
            "problem":"Facilities with branch field permissions",
            "answer":{"steps":[{
              "graph":{"patterns":[{"objects":[
                {"idx":0,"variable":"facility","class":"Facility"}
              ]}]},
              "output":{"to_user":true,
                "fields":[
                  {"variable":"facility","field":"__ontomato_class","as":"class"},
                  {"variable":"facility","field":"name","as":"name"},
                  {"variable":"facility","field":"region","as":"region"}
                ],
                "sort":{"fields":[{"variable":"facility","field":"__ontomato_class","order":"asc"}]}
              }
            }]}
          }
          """, fieldPermission);
      JSONObject airportRow = masked.getJSONArray("data").getJSONObject(0).getJSONArray("answer")
          .stream().map(JSONObject::from).filter(row -> "airport".equals(row.getString("class")))
          .findFirst().orElseThrow();
      JSONObject plantRow = masked.getJSONArray("data").getJSONObject(0).getJSONArray("answer")
          .stream().map(JSONObject::from).filter(row -> "plant".equals(row.getString("class")))
          .findFirst().orElseThrow();
      assertEquals("Alpha", airportRow.getString("name"));
      assertEquals("west", plantRow.getString("region"));
      org.junit.jupiter.api.Assertions.assertNull(plantRow.get("name"));
    } finally {
      admin.execute("DROP SCHEMA " + schema + " CASCADE");
    }
  }

  private static JSONObject execute(
      PostgreAdapter adapter, String dsl, UserDataPermission permission) throws Exception {
    return JSONObject.from(adapter.query(
        JSON.parseObject(dsl),
        null,
        "test",
        mock(VectorResourceDao.class),
        new DataRagConfig(),
        permission));
  }

  private static UserDataPermission permission() {
    UserDataPermission permission = new UserDataPermission();
    permission.setFullData(false);
    permission.addRowPermission("member", "airport",
        "{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"=\",\"value\":\"east\"}]}");
    permission.addRowPermission("member", "plant",
        "{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"=\",\"value\":\"west\"}]}");
    permission.addRowPermission("member", "alert",
        "{\"operator\":\"logic\",\"and\":[{\"field\":\"severity\",\"operator\":\"=\",\"value\":\"high\"}]}");
    return permission;
  }

  private static JSONObject ontology() {
    return Objects.requireNonNull(JSON.parseObject("""
        {
          "classDef": [
            {
              "className": "airport",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "airport_name", "type": "varchar", "enable": true},
                {"name": "region", "type": "varchar", "enable": true},
                {"name": "alert_id", "type": "varchar", "enable": true}
              ]
            },
            {
              "className": "plant",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "plant_name", "type": "varchar", "enable": true},
                {"name": "region", "type": "varchar", "enable": true},
                {"name": "alert_id", "type": "varchar", "enable": true}
              ]
            },
            {
              "className": "alert",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "severity", "type": "varchar", "enable": true}
              ]
            }
          ],
          "relationship_rule": {
            "airport_has_alert": {"fromclass":"airport","toclass":"alert","type":"fk","fromField":"alert_id","toField":"id"},
            "plant_has_alert": {"fromclass":"plant","toclass":"alert","type":"fk","fromField":"alert_id","toField":"id"}
          },
          "interfaceDefs": [
            {
              "name": "Facility",
              "attrs": [
                {"name": "name", "type": "varchar", "required": true},
                {"name": "region", "type": "varchar", "required": true}
              ],
              "relationships": [{
                "name": "facility_has_alert",
                "target": {"kind": "class", "name": "alert"},
                "cardinality": "many",
                "required": true
              }]
            },
            {
              "name": "AlertRecord",
              "attrs": [{"name": "severity", "type": "varchar", "required": true}],
              "relationships": [{
                "name": "belongs_to_airport",
                "target": {"kind": "class", "name": "airport"},
                "direction": "incoming",
                "cardinality": "one",
                "required": true
              }]
            }
          ],
          "interfaceImplementations": [
            {
              "interface": "Facility",
              "className": "airport",
              "attributes": {"name": "airport_name", "region": "region"},
              "relationships": {"facility_has_alert": {"relation": "airport_has_alert", "targetClass": "alert"}}
            },
            {
              "interface": "Facility",
              "className": "plant",
              "attributes": {"name": "plant_name", "region": "region"},
              "relationships": {"facility_has_alert": {"relation": "plant_has_alert", "targetClass": "alert"}}
            },
            {
              "interface": "AlertRecord",
              "className": "alert",
              "attributes": {"severity": "severity"},
              "relationships": {"belongs_to_airport": {"relation": "airport_has_alert", "targetClass": "airport"}}
            }
          ]
        }
        """));
  }
}

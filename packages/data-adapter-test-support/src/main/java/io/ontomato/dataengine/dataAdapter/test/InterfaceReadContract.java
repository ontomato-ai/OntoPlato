package io.ontomato.dataengine.dataAdapter.test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.HttpRequestUtil;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;

/**
 * Reusable real-database contract for source-local Interface reads.
 *
 * <p>The adapter-specific test owns schema creation and database cleanup. This contract exercises
 * paging, sorting, Interface relationships, grouping, and branch-level row/field permissions.</p>
 */
public final class InterfaceReadContract {

  private InterfaceReadContract() {
  }

  public record Fixture(
      String airportClass,
      String plantClass,
      String alertClass,
      String regionAttr,
      String airportNameAttr,
      String plantNameAttr,
      String alertForeignKey,
      String airportRelation,
      String plantRelation,
      boolean graphRelationships) {
    public JSONObject model() {
      JSONObject model = Objects.requireNonNull(JSON.parseObject("""
          {
            "classDef": [
              {
                "className": "%s",
                "attrs": [
                  {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                  {"name": "%s", "type": "varchar", "enable": true},
                  {"name": "%s", "type": "varchar", "enable": true},
                  {"name": "%s", "type": "varchar", "enable": true}
                ]
              },
              {
                "className": "%s",
                "attrs": [
                  {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                  {"name": "%s", "type": "varchar", "enable": true},
                  {"name": "%s", "type": "varchar", "enable": true},
                  {"name": "%s", "type": "varchar", "enable": true}
                ]
              },
              {
                "className": "%s",
                "attrs": [
                  {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                  {"name": "severity", "type": "varchar", "enable": true}
                ]
              }
            ],
            "relationship_rule": {
              "%s": {
                "fromclass": "%s", "toclass": "%s", "type": "fk",
                "fromField": "%s", "toField": "id"
              },
              "%s": {
                "fromclass": "%s", "toclass": "%s", "type": "fk",
                "fromField": "%s", "toField": "id"
              }
            },
            "interfaceDefs": [{
              "name": "Facility",
              "attrs": [
                {"name": "name", "type": "varchar", "required": true},
                {"name": "region", "type": "varchar", "required": true}
              ],
              "relationships": [{
                "name": "facility_has_alert",
                "target": {"kind": "class", "name": "%s"},
                "cardinality": "many",
                "required": true
              }]
            }],
            "interfaceImplementations": [
              {
                "interface": "Facility",
                "className": "%s",
                "attributes": {"name": "%s", "region": "%s"},
                "relationships": {
                  "facility_has_alert": {"relation": "%s", "targetClass": "%s"}
                }
              },
              {
                "interface": "Facility",
                "className": "%s",
                "attributes": {"name": "%s", "region": "%s"},
                "relationships": {
                  "facility_has_alert": {"relation": "%s", "targetClass": "%s"}
                }
              }
            ]
          }
          """.formatted(
          airportClass, airportNameAttr, regionAttr, alertForeignKey,
          plantClass, plantNameAttr, regionAttr, alertForeignKey,
          alertClass,
          airportRelation, airportClass, alertClass, alertForeignKey,
          plantRelation, plantClass, alertClass, alertForeignKey,
          alertClass,
          airportClass, airportNameAttr, regionAttr, airportRelation, alertClass,
          plantClass, plantNameAttr, regionAttr, plantRelation, alertClass)));
      if (graphRelationships) {
        JSONObject relationships = model.getJSONObject("relationship_rule");
        for (String name : relationships.keySet()) {
          JSONObject relation = relationships.getJSONObject(name);
          relation.put("type", "graph");
          relation.remove("fromField");
          relation.remove("toField");
        }
      }
      return model;
    }
  }

  public static Fixture fixture(String prefix) {
    return new Fixture(
        prefix + "airport",
        prefix + "plant",
        prefix + "alert",
        "region",
        "airport_name",
        "plant_name",
        "alert_id",
        prefix + "airport_has_alert",
        prefix + "plant_has_alert",
        false);
  }

  public static Fixture graphFixture(String prefix) {
    return new Fixture(
        prefix + "airport",
        prefix + "plant",
        prefix + "alert",
        "region",
        "airport_name",
        "plant_name",
        "alert_id",
        prefix + "airport_has_alert",
        prefix + "plant_has_alert",
        true);
  }

  public static void verify(
      Fixture fixture,
      Function<Map<String, Object>, DataAdapter> adapterFactory) throws Exception {
    JSONObject model = fixture.model();
    UserDataPermission permission = permission(fixture);

    JSONObject page = execute(
        adapterFactory.apply(model),
        model,
        """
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
        """,
        permission);
    JSONArray rows = answer(page);
    assertEquals(List.of("Alpha", "Gamma"),
        rows.stream().map(value -> JSONObject.from(value).getString("name")).toList());
    assertTrue(rows.stream().noneMatch(
        value -> JSONObject.from(value).getString("name").startsWith("Secret")));

    JSONObject secondPage = execute(
        adapterFactory.apply(model),
        model,
        """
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
        """,
        permission);
    assertEquals(List.of("Gamma"),
        answer(secondPage).stream()
            .map(value -> JSONObject.from(value).getString("name")).toList());

    JSONObject graph = execute(
        adapterFactory.apply(model),
        model,
        """
        {
          "problem":"Facilities and alerts",
          "answer":{"steps":[{
            "graph":{"patterns":[{
              "objects":[
                {"idx":0,"variable":"facility","class":"Facility"},
                {"idx":1,"variable":"alert","class":"%s"}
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
        """.formatted(fixture.alertClass()),
        permission);
    JSONArray graphRows = answer(graph);
    assertEquals(2, graphRows.size(), graphRows.toJSONString());
    assertEquals(Set.of(fixture.airportClass(), fixture.plantClass()), graphRows.stream()
        .map(value -> JSONObject.from(value).getString("class"))
        .collect(Collectors.toSet()));
    assertTrue(graphRows.stream().allMatch(
        value -> "al_high".equals(JSONObject.from(value).getString("alert_id"))));

    JSONObject aggregate = execute(
        adapterFactory.apply(model),
        model,
        """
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
        """,
        permission);
    JSONArray aggregateRows = answer(aggregate);
    assertEquals(Set.of("east", "west"), aggregateRows.stream()
        .map(value -> JSONObject.from(value).getString("region"))
        .collect(Collectors.toSet()));

    UserDataPermission fieldPermission = permission(fixture);
    FieldPermission airport = new FieldPermission(fixture.airportClass());
    airport.setVisibleFields(Set.of("id", fixture.airportNameAttr(), fixture.regionAttr()));
    FieldPermission plant = new FieldPermission(fixture.plantClass());
    plant.setVisibleFields(Set.of("id", fixture.regionAttr()));
    plant.setGroupableColumns(Set.of(fixture.plantNameAttr()));
    fieldPermission.setFieldPermissions(List.of(airport, plant));
    Map<String, Object> visible = QueryPermissions.visibleRule(
        model, fieldPermission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
    JSONObject masked = execute(
        adapterFactory.apply(visible),
        visible,
        """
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
        """,
        fieldPermission);
    JSONObject airportRow = answer(masked).stream().map(JSONObject::from)
        .filter(row -> fixture.airportClass().equals(row.getString("class")))
        .findFirst().orElseThrow();
    JSONObject plantRow = answer(masked).stream().map(JSONObject::from)
        .filter(row -> fixture.plantClass().equals(row.getString("class")))
        .findFirst().orElseThrow();
    assertEquals("Alpha", airportRow.getString("name"));
    assertEquals("west", plantRow.getString("region"));
    assertNull(plantRow.get("name"));
  }

  private static JSONObject execute(
      DataAdapter adapter,
      Map<String, Object> model,
      String dsl,
      UserDataPermission permission) {
    DslExecutionResult[] results = HttpRequestUtil.executeDsl(
        new DataRagConfig(),
        adapter,
        "[" + dsl + "]",
        "interface-contract",
        false,
        model,
        null,
        permission,
        DslExecutionMode.OPTIMIZED,
        "test");
    DslExecutionResult result = results[1];
    assertTrue(!result.failed(), result.failure() == null ? null : result.failure().cause().toString());
    JSONObject data = result.data();
    assertNotNull(data);
    return data;
  }

  private static JSONArray answer(JSONObject result) {
    return result.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
  }

  private static UserDataPermission permission(Fixture fixture) {
    UserDataPermission permission = new UserDataPermission();
    permission.setFullData(false);
    permission.addRowPermission("member", fixture.airportClass(),
        "{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"=\",\"value\":\"east\"}]}");
    permission.addRowPermission("member", fixture.plantClass(),
        "{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"=\",\"value\":\"west\"}]}");
    permission.addRowPermission("member", fixture.alertClass(),
        "{\"operator\":\"logic\",\"and\":[{\"field\":\"severity\",\"operator\":\"=\",\"value\":\"high\"}]}");
    return permission;
  }
}

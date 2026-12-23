package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.util.DslPermissionUtil;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class InterfaceQueryPermissionsTest {

  @Test
  void removesUnauthorizedImplementationsAndMappingsBeforeAdapterCompilation() {
    Map<String, Object> rule = rule();
    UserDataPermission permission = permission();

    Map<String, Object> visible = QueryPermissions.visibleRule(
        rule, permission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
    JSONObject visibleRule = JSON.parseObject(JSON.toJSONString(visible));

    assertEquals(
        List.of("airport"),
        visibleRule.getJSONArray("interfaceImplementations").stream()
            .map(value -> JSON.parseObject(JSON.toJSONString(value)).getString("className"))
            .toList());
    assertTrue(QueryPermissions.classAllowed(
        permission, "Facility", OntologyInterfaceRegistry.readTypes(rule)));
    assertTrue(QueryPermissions.allowed(
        permission, "Facility", "name", QueryPermissions.Use.DETAIL,
        OntologyInterfaceRegistry.readTypes(rule)));
    assertFalse(QueryPermissions.allowed(
        permission, "Facility", "name", QueryPermissions.Use.DETAIL,
        OntologyInterfaceRegistry.readTypes(Map.of(
            "classDef", rule.get("classDef"),
            "relationship_rule", Map.of(),
            "interfaceDefs", rule.get("interfaceDefs"),
            "interfaceImplementations", JSONArray.of(
                Map.of("interface", "Facility", "className", "plant",
                    "attributes", Map.of("name", "plant_name")))))));
  }

  @Test
  void keepsARowRestrictedImplementationAndMovesItsPredicateIntoTheInterfaceBranchPlan() {
    Map<String, Object> rule = rule();
    UserDataPermission permission = permission();
    permission.addRowPermission("sales", "airport", """
        {"operator":"logic","and":[{"field":"region","operator":"=","value":"east"}]}
        """);

    var definitions = OntologyInterfaceRegistry.readTypes(rule);
    Map<String, Object> visible = QueryPermissions.visibleRule(
        rule, permission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
    assertFalse(((List<?>) visible.get("interfaceImplementations")).isEmpty());

    JSONObject dsl = JSON.parseObject("""
        {"problem":"facilities","answer":{"steps":[{"graph":{"patterns":[{"objects":[
          {"idx":0,"variable":"facility","class":"Facility"}
        ]}]},"output":{"fields":[]}}]}}
        """);
    JSONObject restricted = (JSONObject) DslPermissionUtil.addRowPermission(
        "[" + JSON.toJSONString(dsl) + "]", definitions, permission)[0];
    JSONObject branches = restricted.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
        .getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
        .getJSONArray("objects").getJSONObject(0).getJSONObject("conditions")
        .getJSONObject(OntologyInterfaceRegistry.INTERFACE_ROW_PERMISSIONS);

    assertEquals(1, branches.size());
    assertTrue(branches.containsKey("airport"));
    assertTrue(branches.getJSONObject("airport").toJSONString().contains("\"value\":\"east\""));
  }

  @Test
  void recordsPerImplementationDetailVisibilityWithoutDroppingGroupableFilters() {
    Map<String, Object> rule = rule();
    FieldPermission airport = new FieldPermission("airport");
    airport.setVisibleFields(Set.of("id", "airport_name"));
    FieldPermission plant = new FieldPermission("plant");
    plant.setVisibleFields(Set.of("id"));
    plant.setGroupableColumns(Set.of("plant_name"));
    UserDataPermission permission = new UserDataPermission();
    permission.setFieldPermissions(List.of(airport, plant));

    Map<String, Object> visible = QueryPermissions.visibleRule(
        rule, permission, List.of(), ExecutionTarget.ClassScopeMode.CALLER);
    JSONArray implementations = JSON.parseObject(JSON.toJSONString(visible))
        .getJSONArray("interfaceImplementations");
    JSONObject airportImpl = implementations.toJavaList(JSONObject.class).stream()
        .filter(value -> "airport".equals(value.getString("className")))
        .findFirst().orElseThrow();
    JSONObject plantImpl = implementations.toJavaList(JSONObject.class).stream()
        .filter(value -> "plant".equals(value.getString("className")))
        .findFirst().orElseThrow();

    assertEquals("airport_name", airportImpl.getJSONObject("attributes").getString("name"));
    assertEquals("plant_name", plantImpl.getJSONObject("attributes").getString("name"));
    assertTrue(airportImpl.getJSONArray(OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES).contains("name"));
    assertFalse(plantImpl.getJSONArray(OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES).contains("name"));
  }

  private static UserDataPermission permission() {
    FieldPermission fields = new FieldPermission("airport");
    fields.setVisibleFields(Set.of("id", "airport_name"));
    UserDataPermission permission = new UserDataPermission();
    permission.setFieldPermissions(List.of(fields));
    return permission;
  }

  private static Map<String, Object> rule() {
    return JSON.parseObject("""
        {
          "classDef": [
            {
              "className": "airport",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "airport_name", "type": "varchar", "enable": true}
              ]
            },
            {
              "className": "plant",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "plant_name", "type": "varchar", "enable": true}
              ]
            }
          ],
          "relationship_rule": {},
          "interfaceDefs": [{
            "name": "Facility",
            "attrs": [{"name": "name", "type": "varchar", "required": true}]
          }],
          "interfaceImplementations": [
            {
              "interface": "Facility",
              "className": "airport",
              "attributes": {"name": "airport_name"}
            },
            {
              "interface": "Facility",
              "className": "plant",
              "attributes": {"name": "plant_name"}
            }
          ]
        }
        """);
  }
}

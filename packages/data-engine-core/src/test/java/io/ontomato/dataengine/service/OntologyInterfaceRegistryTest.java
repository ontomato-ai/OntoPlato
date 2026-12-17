package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import java.util.List;
import org.junit.jupiter.api.Test;

class OntologyInterfaceRegistryTest {

  @Test
  void validatesAndBuildsLogicalReadType() {
    JSONObject rule = JSON.parseObject("""
        {
          "classDef": [
            {
              "className": "airport",
              "showName": "Airport",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "airport_code", "type": "varchar", "enable": true},
                {"name": "airport_name", "type": "varchar", "enable": true}
              ]
            }
          ],
          "relationship_rule": {},
          "interfaceDefs": [
            {
              "name": "Facility",
              "showName": "Facility",
              "attrs": [
                {"name": "code", "type": "varchar", "required": true},
                {"name": "name", "type": "varchar", "required": true}
              ],
              "relationships": []
            }
          ],
          "interfaceImplementations": [
            {
              "interface": "Facility",
              "className": "airport",
              "attributes": {"code": "airport_code", "name": "airport_name"}
            }
          ]
        }
        """);

    OntologyInterfaceRegistry.validate(rule);

    var logical = OntologyInterfaceRegistry.logicalClass(
        OntologyInterfaceRegistry.definition(rule, "Facility"));
    assertEquals("Facility", logical.get("className"));
    assertTrue(logical.get("attrs").toString().contains("__ontomato_class"));
    assertTrue(rule.getJSONArray("interfaceList").contains("Facility"));
    assertTrue(rule.getJSONArray("interfaceDefs").getJSONObject(0)
        .getString("contractHash").startsWith("sha256:"));
    assertEquals(OntologyInterfaceRegistry.contractHash(
            OntologyInterfaceRegistry.definition(rule, "Facility")),
        rule.getJSONArray("interfaceImplementations").getJSONObject(0).getString("contractHash"));
  }

  @Test
  void rejectsUnmappedRequiredAttribute() {
    JSONObject rule = JSON.parseObject("""
        {
          "classDef": [
            {"className": "airport", "attrs": [{"name": "id", "type": "varchar", "primaryKey": true}]}
          ],
          "relationship_rule": {},
          "interfaceDefs": [
            {"name": "Facility", "attrs": [{"name": "name", "type": "varchar", "required": true}]}
          ],
          "interfaceImplementations": [
            {"interface": "Facility", "className": "airport", "attributes": {}}
          ]
        }
        """);

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class,
        () -> OntologyInterfaceRegistry.validate(rule));
    assertTrue(error.getMessage().contains("Required Interface attribute is not mapped"));
  }

  @Test
  void contractHashCoversTheTypeShapeAndIgnoresUnsupportedMethodFields() {
    JSONObject definition = JSON.parseObject("""
        {
          "name": "Facility",
          "attrs": [{"name": "name", "type": "varchar", "required": true}],
          "relationships": []
        }
        """);
    String shape = OntologyInterfaceRegistry.contractHash(definition);

    JSONObject withMethods = JSON.parseObject(definition.toJSONString());
    withMethods.put("methods", JSON.parseArray("""
        [{"id": "Facility::list", "name": "list", "kind": "read", "parameters": [], "returns": []}]
        """));
    assertEquals(shape, OntologyInterfaceRegistry.contractHash(withMethods));

    JSONObject changed = JSON.parseObject(definition.toJSONString());
    changed.getJSONArray("attrs").getJSONObject(0).put("type", "text");
    assertTrue(!shape.equals(OntologyInterfaceRegistry.contractHash(changed)));
  }

  @Test
  void actionContractsRequireObjectKeyAndAreIncludedInTheContractHash() {
    JSONObject rule = JSON.parseObject("""
        {
          "classDef": [
            {"className": "airport", "attrs": [{"name": "id", "type": "varchar", "primaryKey": true}]}
          ],
          "relationship_rule": {},
          "interfaceDefs": [
            {
              "name": "Facility",
              "attrs": [{"name": "id", "type": "varchar"}],
              "actionDefs": [
                {"name": "ensure", "required": true,
                 "parameters": [{"name": "objectKey", "type": "TYPE_STRING"},
                                {"name": "siteId", "type": "TYPE_STRING"}]}
              ]
            }
          ],
          "interfaceImplementations": [
            {"interface": "Facility", "className": "airport", "attributes": {"id": "id"},
             "actions": {"ensure": "action-1"}}
          ]
        }
        """);

    OntologyInterfaceRegistry.validate(rule);
    assertEquals(List.of(new OntologyInterfaceRegistry.ActionReference("Facility", "ensure", "airport")),
        OntologyInterfaceRegistry.actionReferences(rule, "action-1"));
    String before = OntologyInterfaceRegistry.contractHash(
        OntologyInterfaceRegistry.definition(rule, "Facility"));
    rule.getJSONArray("interfaceDefs").getJSONObject(0).getJSONArray("actionDefs").getJSONObject(0)
        .put("required", false);
    assertTrue(!before.equals(OntologyInterfaceRegistry.contractHash(
        OntologyInterfaceRegistry.definition(rule, "Facility"))));

    rule.getJSONArray("interfaceDefs").getJSONObject(0).getJSONArray("actionDefs").getJSONObject(0)
        .getJSONArray("parameters").getJSONObject(0).put("name", "id");
    assertThrows(IllegalArgumentException.class, () -> OntologyInterfaceRegistry.validate(rule));
  }
}

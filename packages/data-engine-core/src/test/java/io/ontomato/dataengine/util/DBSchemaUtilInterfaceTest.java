package io.ontomato.dataengine.util;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class DBSchemaUtilInterfaceTest {

  @Test
  void rendersInterfaceContractsInTheModelMarkdownUsedByAgentsAndSchemaReads() throws Exception {
    JSONObject rule = JSON.parseObject("""
        {
          "datasetdesc": "Facilities",
          "classDef": [{
            "className": "airport",
            "classDesc": "Airport",
            "attrs": [{"name": "id", "type": "varchar", "primaryKey": true, "enable": true}]
          }],
          "relationship_rule": {},
          "interfaceDefs": [{
            "name": "Facility",
            "desc": "Shared facility contract",
            "attrs": [{"name": "name", "type": "varchar", "required": true, "showName": "Name"}],
            "relationships": [{
              "name": "facility_has_alert",
              "target": {"kind": "class", "name": "alert"},
              "cardinality": "many",
              "required": true,
              "description": "Facility alerts"
            }]
          }],
          "interfaceImplementations": [{
            "interface": "Facility",
            "className": "airport",
            "attributes": {"name": "id"}
          }]
        }
        """);

    Map<String, String> schema = DBSchemaUtil.getDBSchema(rule, List.of());
    String definitions = schema.get(DBSchemaUtil.KEY_CLASS_DEF);
    assertTrue(definitions.contains("interface name: Facility"), definitions);
    assertTrue(definitions.contains("Implementations: airport"), definitions);
    assertTrue(schema.get(DBSchemaUtil.KEY_RELATIONSHIP_DEF).contains("Interface:Facility"));
    assertTrue(schema.get(DBSchemaUtil.KEY_RELATIONSHIP_DEF).contains("class:alert"));

    String names = DBSchemaUtil.generateClassNameMarkDown(rule, List.of());
    assertTrue(names.contains("#### Interface definitions"), names);
    assertTrue(names.contains("| Facility | Shared facility contract |"), names);

    String facility = DBSchemaUtil.generateMarkDownByClassName("Facility", rule);
    assertTrue(facility.contains("interface name: Facility"), facility);
    assertTrue(facility.contains("facility_has_alert"), facility);
    assertTrue(facility.contains("| direction |"), facility);
    assertTrue(facility.contains("| outgoing |"), facility);
    assertTrue(schema.get(DBSchemaUtil.KEY_RELATIONSHIP_DEF).contains("| Interface:Facility | class:alert |"));
    assertFalse(facility.contains("Methods:"), facility);

    Map<String, String> concreteOnly = DBSchemaUtil.getDBSchema(rule, List.of("airport"));
    assertFalse(concreteOnly.get(DBSchemaUtil.KEY_CLASS_DEF).contains("interface name: Facility"));
  }
}

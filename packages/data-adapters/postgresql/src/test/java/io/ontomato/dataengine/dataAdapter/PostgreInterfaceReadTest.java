package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

class PostgreInterfaceReadTest {

  @Test
  void preservesMixedCaseInterfaceColumnsInsteadOfFoldingThemAsPhysicalNames() {
    JSONObject ontology = JSON.parseObject("""
        {
          "classDef": [
            {
              "className": "research_request",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "request_title", "type": "varchar", "enable": true}
              ]
            },
            {
              "className": "research_deliverable",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "deliverable_name", "type": "varchar", "enable": true}
              ]
            }
          ],
          "relationship_rule": {},
          "interfaceDefs": [{
            "name": "IResearchArtifact",
            "attrs": [{"name": "displayName", "type": "varchar", "required": true}]
          }],
          "interfaceImplementations": [
            {"interface": "IResearchArtifact", "className": "research_request",
              "attributes": {"displayName": "request_title"}},
            {"interface": "IResearchArtifact", "className": "research_deliverable",
              "attributes": {"displayName": "deliverable_name"}}
          ]
        }
        """);
    JSONObject dsl = JSON.parseObject("""
        {
          "problem": "List mixed-case interface fields",
          "answer": {
            "steps": [{
              "graph": {
                "patterns": [{
                  "objects": [{
                    "idx": 0,
                    "variable": "artifact",
                    "class": "IResearchArtifact",
                    "conditions": {
                      "properties": {
                        "operator": "logic",
                        "and": [{"field": "displayName", "operator": "like", "value": "Report"}]
                      }
                    }
                  }]
                }]
              },
              "output": {
                "to_user": true,
                "fields": [
                  {"variable": "artifact", "field": "__ontomato_class", "as": "class"},
                  {"variable": "artifact", "field": "displayName", "as": "name"}
                ],
                "group_by": {"fields": [{"variable": "artifact", "field": "displayName"}]},
                "sort": {"fields": [{"variable": "artifact", "field": "displayName", "order": "asc"}]}
              }
            }]
          }
        }
        """);
    PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), ontology);

    String sql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", dsl, ontology, new DslRowLimit.Tracker());

    assertTrue(sql.contains("\"__if_impl_0\".\"request_title\" as \"displayName\""), sql);
    assertTrue(sql.contains("\"artifact\".\"displayName\" as \"name\""), sql);
    assertTrue(sql.contains("\"artifact\".\"displayName\" like '%Report%'"), sql);
    assertTrue(sql.contains("group by\n    \"artifact\".\"displayName\""), sql);
    assertTrue(sql.contains("order by\n    \"artifact\".\"displayName\""), sql);

    JSONObject detailDsl = JSON.parseObject(dsl.toJSONString());
    detailDsl.getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
        .getJSONObject("output").remove("group_by");
    String detailSql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", detailDsl, ontology, new DslRowLimit.Tracker());
    assertTrue(detailSql.contains("\"__if_impl_0\".\"request_title\" as \"__ontomato_visible_displayName\""),
        detailSql);
    assertTrue(detailSql.contains("\"artifact\".\"__ontomato_visible_displayName\" as \"name\""), detailSql);
  }

  @Test
  void compilesInterfaceAsSourceLocalUnionWithIdentityColumns() {
    JSONObject ontology = JSON.parseObject("""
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
            },
            {
              "className": "plant",
              "showName": "Plant",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "plant_code", "type": "varchar", "enable": true},
                {"name": "plant_name", "type": "varchar", "enable": true}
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
              ]
            }
          ],
          "interfaceImplementations": [
            {
              "interface": "Facility",
              "className": "airport",
              "attributes": {"code": "airport_code", "name": "airport_name"}
            },
            {
              "interface": "Facility",
              "className": "plant",
              "attributes": {"code": "plant_code", "name": "plant_name"}
            }
          ]
        }
        """);
    JSONObject dsl = JSON.parseObject("""
        {
          "problem": "List facilities",
          "answer": {
            "steps": [{
              "graph": {
                "patterns": [{
                  "objects": [{"idx": 0, "variable": "facility", "class": "Facility"}]
                }]
              },
              "output": {
                "to_user": true,
                "fields": [
                  {"variable": "facility", "field": "__ontomato_class", "as": "class_name"},
                  {"variable": "facility", "field": "__ontomato_key", "as": "class_key"},
                  {"variable": "facility", "field": "code", "as": "code"},
                  {"variable": "facility", "field": "name", "as": "name"}
                ]
              }
            }]
          }
        }
        """);
    PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), ontology);

    String sql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", dsl, ontology, new DslRowLimit.Tracker());

    assertTrue(sql.contains("union all"));
    assertTrue(sql.contains("'airport' as \"__ontomato_class\""));
    assertTrue(sql.contains("'plant' as \"__ontomato_class\""));
    assertTrue(sql.contains("\"__if_impl_0\".\"airport_code\" as \"code\""));
    assertTrue(sql.contains("\"__if_impl_1\".\"plant_name\" as \"name\""));
    assertTrue(sql.contains("as \"facility\""));
  }

  @Test
  void appliesEachImplementationsRowPredicateInsideItsOwnUnionBranch() {
    JSONObject ontology = JSON.parseObject("""
        {
          "classDef": [
            {
              "className": "airport",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "airport_name", "type": "varchar", "enable": true},
                {"name": "region", "type": "varchar", "enable": true}
              ]
            },
            {
              "className": "plant",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "plant_name", "type": "varchar", "enable": true},
                {"name": "region", "type": "varchar", "enable": true}
              ]
            }
          ],
          "relationship_rule": {},
          "interfaceDefs": [{
            "name": "Facility",
            "attrs": [{"name": "name", "type": "varchar", "required": true}]
          }],
          "interfaceImplementations": [
            {"interface": "Facility", "className": "airport", "attributes": {"name": "airport_name"}},
            {"interface": "Facility", "className": "plant", "attributes": {"name": "plant_name"}}
          ]
        }
        """);
    JSONObject dsl = JSON.parseObject("""
        {
          "problem": "List facilities",
          "answer": {
            "steps": [{
              "graph": {"patterns": [{"objects": [{
                "idx": 0, "variable": "facility", "class": "Facility",
                "conditions": {
                  "__ontomato_interface_rows": {
                    "airport": {"operator":"logic","and":[{"field":"region","operator":"=","value":"east"}]},
                    "plant": {"operator":"logic","and":[{"field":"region","operator":"=","value":"west"}]}
                  }
                }
              }]}]},
              "output": {"to_user": true, "fields": [
                {"variable": "facility", "field": "name", "as": "name"}
              ]}
            }]
          }
        }
        """);
    PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), ontology);

    String sql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", dsl, ontology, new DslRowLimit.Tracker());

    assertTrue(sql.contains(
        "\"__if_impl_0\" where (\"__if_impl_0\".\"region\" = 'east')"));
    assertTrue(sql.contains(
        "\"__if_impl_1\" where (\"__if_impl_1\".\"region\" = 'west')"));
  }

  @Test
  void masksDetailOutputPerImplementationWhileKeepingTheRawColumnForFiltersAndGroups() {
    JSONObject ontology = JSON.parseObject("""
        {
          "classDef": [
            {"className": "airport", "attrs": [
              {"name": "id", "type": "varchar", "primaryKey": true},
              {"name": "airport_name", "type": "varchar", "enable": true}
            ]},
            {"className": "plant", "attrs": [
              {"name": "id", "type": "varchar", "primaryKey": true},
              {"name": "plant_name", "type": "varchar", "enable": true}
            ]}
          ],
          "relationship_rule": {},
          "interfaceDefs": [{"name": "Facility", "attrs": [{"name": "name", "type": "varchar"}]}],
          "interfaceImplementations": [
            {"interface": "Facility", "className": "airport", "attributes": {"name": "airport_name"},
              "__ontomato_detail_attributes": ["name"]},
            {"interface": "Facility", "className": "plant", "attributes": {"name": "plant_name"},
              "__ontomato_detail_attributes": []}
          ]
        }
        """);
    JSONObject dsl = JSON.parseObject("""
        {
          "problem": "List facilities",
          "answer": {"steps": [{
            "graph": {"patterns": [{"objects": [{"idx": 0, "variable": "facility", "class": "Facility"}]}]},
            "output": {"to_user": true, "fields": [
              {"variable": "facility", "field": "name", "as": "name"}
            ]}
          }]}
        }
        """);
    PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), ontology);

    String sql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", dsl, ontology, new DslRowLimit.Tracker());

    assertTrue(sql.contains(
        "\"__if_impl_0\".\"airport_name\" as \"__ontomato_visible_name\""));
    assertTrue(sql.contains(
        "null as \"__ontomato_visible_name\""));
    assertTrue(sql.contains(
        "\"facility\".\"__ontomato_visible_name\" as \"name\""));
    assertTrue(sql.contains(
        "\"__if_impl_1\".\"plant_name\" as \"name\""));
  }

  @Test
  void compilesInterfaceRelationshipToConcreteClassAsVirtualEdgeUnion() {
    JSONObject ontology = JSON.parseObject("""
        {
          "classDef": [
            {
              "className": "airport",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "airport_name", "type": "varchar", "enable": true},
                {"name": "alert_id", "type": "varchar", "enable": true}
              ]
            },
            {
              "className": "plant",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "plant_name", "type": "varchar", "enable": true},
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
            "airport_has_alert": {"fromclass": "airport", "toclass": "alert", "type": "fk", "fromField": "alert_id", "toField": "id"},
            "plant_has_alert": {"fromclass": "plant", "toclass": "alert", "type": "fk", "fromField": "alert_id", "toField": "id"}
          },
          "interfaceDefs": [{
            "name": "Facility",
            "attrs": [{"name": "name", "type": "varchar", "required": true}],
            "relationships": [{
              "name": "facility_has_alert",
              "target": {"kind": "class", "name": "alert"},
              "cardinality": "many",
              "required": true
            }]
          }],
          "interfaceImplementations": [
            {
              "interface": "Facility",
              "className": "airport",
              "attributes": {"name": "airport_name"},
              "relationships": {"facility_has_alert": {"relation": "airport_has_alert", "targetClass": "alert"}}
            },
            {
              "interface": "Facility",
              "className": "plant",
              "attributes": {"name": "plant_name"},
              "relationships": {"facility_has_alert": {"relation": "plant_has_alert", "targetClass": "alert"}}
            }
          ]
        }
        """);
    JSONObject dsl = JSON.parseObject("""
        {
          "problem": "Facilities and alerts",
          "answer": {
            "steps": [{
              "graph": {
                "patterns": [{
                  "objects": [
                    {"idx": 0, "variable": "facility", "class": "Facility"},
                    {"idx": 1, "variable": "alert", "class": "alert"}
                  ],
                  "relationship": [{
                    "from": 0, "to": 1, "type": ["facility_has_alert"], "min_hops": 1, "max_hops": 1
                  }]
                }]
              },
              "output": {
                "to_user": true,
                "fields": [
                  {"variable": "facility", "field": "name", "as": "facility_name"},
                  {"variable": "alert", "field": "id", "as": "alert_id"}
                ]
              }
            }]
          }
        }
        """);
    PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), ontology);

    String sql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", dsl, ontology, new DslRowLimit.Tracker());

    assertTrue(sql.contains("__if_rel"));
    assertTrue(sql.contains("from \"airport\""));
    assertTrue(sql.contains("from \"plant\""));
    assertTrue(sql.contains("\"alert_id\""));
  }

  @Test
  void compilesIncomingInterfaceRelationshipUsingTheConcreteDirection() {
    JSONObject ontology = JSON.parseObject("""
        {
          "classDef": [
            {
              "className": "airport",
              "attrs": [
                {"name": "id", "type": "varchar", "enable": true, "primaryKey": true},
                {"name": "airport_name", "type": "varchar", "enable": true},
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
            "airport_has_alert": {
              "fromclass": "airport", "toclass": "alert", "type": "fk",
              "fromField": "alert_id", "toField": "id"
            }
          },
          "interfaceDefs": [{
            "name": "AlertRecord",
            "attrs": [{"name": "severity", "type": "varchar", "required": true}],
            "relationships": [{
              "name": "belongs_to_airport",
              "target": {"kind": "class", "name": "airport"},
              "direction": "incoming",
              "cardinality": "one",
              "required": true
            }]
          }],
          "interfaceImplementations": [{
            "interface": "AlertRecord",
            "className": "alert",
            "attributes": {"severity": "severity"},
            "relationships": {
              "belongs_to_airport": {"relation": "airport_has_alert", "targetClass": "airport"}
            }
          }]
        }
        """);
    JSONObject dsl = JSON.parseObject("""
        {
          "problem": "Alerts with their airport",
          "answer": {
            "steps": [{
              "graph": {
                "patterns": [{
                  "objects": [
                    {"idx": 0, "variable": "alert", "class": "AlertRecord"},
                    {"idx": 1, "variable": "airport", "class": "airport"}
                  ],
                  "relationship": [{
                    "from": 0, "to": 1, "type": ["belongs_to_airport"], "min_hops": 1, "max_hops": 1
                  }]
                }]
              },
              "output": {
                "to_user": true,
                "fields": [
                  {"variable": "alert", "field": "severity", "as": "severity"},
                  {"variable": "airport", "field": "airport_name", "as": "airport_name"}
                ]
              }
            }]
          }
        }
        """);
    PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), ontology);

    String sql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", dsl, ontology, new DslRowLimit.Tracker());

    assertTrue(sql.contains("'alert' as \"__from_class\""), sql);
    assertTrue(sql.contains("'airport' as \"__to_class\""), sql);
    assertTrue(sql.contains("from \"airport\""), sql);
    assertTrue(sql.contains("inner join \"alert\""), sql);
    assertTrue(sql.contains("\"alert_id\""), sql);
  }

  @Test
  void resolvesInterfaceToInterfaceRelationshipFromTheDeclaringEndpoint() {
    JSONObject ontology = JSON.parseObject("""
        {
          "classDef": [
            {"className": "airport", "attrs": [
              {"name": "id", "type": "varchar", "primaryKey": true},
              {"name": "airport_name", "type": "varchar"},
              {"name": "alert_ref", "type": "varchar"}
            ]},
            {"className": "plant", "attrs": [
              {"name": "id", "type": "varchar", "primaryKey": true},
              {"name": "plant_name", "type": "varchar"},
              {"name": "alert_ref", "type": "varchar"}
            ]},
            {"className": "high_alert", "attrs": [
              {"name": "id", "type": "varchar", "primaryKey": true},
              {"name": "label", "type": "varchar"}
            ]},
            {"className": "low_alert", "attrs": [
              {"name": "id", "type": "varchar", "primaryKey": true},
              {"name": "label", "type": "varchar"}
            ]}
          ],
          "relationship_rule": {
            "airport_alert": {"fromclass":"airport","toclass":"high_alert","type":"fk","fromField":"alert_ref","toField":"id"},
            "plant_alert": {"fromclass":"plant","toclass":"low_alert","type":"fk","fromField":"alert_ref","toField":"id"}
          },
          "interfaceDefs": [
            {
              "name": "Facility",
              "attrs": [{"name":"name","type":"varchar"}],
              "relationships": [{
                "name":"has_alert",
                "target":{"kind":"interface","name":"Alert"},
                "cardinality":"many"
              }]
            },
            {
              "name": "Alert",
              "attrs": [{"name":"label","type":"varchar"}]
            }
          ],
          "interfaceImplementations": [
            {
              "interface":"Facility","className":"airport",
              "attributes":{"name":"airport_name"},
              "relationships":{"has_alert":{"relation":"airport_alert","targetClass":"high_alert"}}
            },
            {
              "interface":"Facility","className":"plant",
              "attributes":{"name":"plant_name"},
              "relationships":{"has_alert":{"relation":"plant_alert","targetClass":"low_alert"}}
            },
            {"interface":"Alert","className":"high_alert","attributes":{"label":"label"}},
            {"interface":"Alert","className":"low_alert","attributes":{"label":"label"}}
          ]
        }
        """);
    JSONObject dsl = JSON.parseObject("""
        {
          "answer":{"steps":[{
            "graph":{"patterns":[{
              "objects":[
                {"idx":0,"variable":"alert","class":"Alert"},
                {"idx":1,"variable":"facility","class":"Facility"}
              ],
              "relationship":[{
                "from":0,"to":1,"type":["has_alert"],"min_hops":1,"max_hops":1
              }]
            }]},
            "output":{"fields":[
              {"variable":"alert","field":"label","as":"alert_label"},
              {"variable":"facility","field":"name","as":"facility_name"}
            ]}
          }]}
        }
        """);
    PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), ontology);

    String sql = ReflectionTestUtils.invokeMethod(
        adapter, "toSql", dsl, ontology, new DslRowLimit.Tracker());

    assertTrue(sql.contains("'high_alert' as \"__from_class\""), sql);
    assertTrue(sql.contains("'airport' as \"__to_class\""), sql);
    assertTrue(sql.contains("'low_alert' as \"__from_class\""), sql);
    assertTrue(sql.contains("'plant' as \"__to_class\""), sql);
  }
}

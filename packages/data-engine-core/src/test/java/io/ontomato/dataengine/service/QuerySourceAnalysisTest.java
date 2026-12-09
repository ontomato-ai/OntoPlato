package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dataAdapter.DslContractViolationException;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

class QuerySourceAnalysisTest {

  @Test
  void classNodeUsesShowNameInsteadOfClassDescAndFallsBackToClassName() {
    List<Map<String, Object>> definitions = List.of(
        JSONObject.of(
            "className", "person",
            "showName", " 教职工 ",
            "classDesc", "全校教职工基础台账",
            "attrs", JSONArray.of(JSONObject.of("name", "id", "showName", "工号", "enable", true))),
        JSONObject.of(
            "className", "org",
            "showName", "组织机构",
            "classDesc", "学校学院及职能部门说明",
            "attrs", JSONArray.of(JSONObject.of("name", "name", "showName", "机构名称", "enable", true))),
        JSONObject.of(
            "className", "role",
            "showName", "   ",
            "classDesc", "岗位职责描述",
            "attrs", JSONArray.of(JSONObject.of("name", "code", "enable", true))),
        JSONObject.of(
            "className", "campus",
            "classDesc", "校区补充说明",
            "attrs", JSONArray.of(JSONObject.of("name", "code", "enable", true))));

    JSONObject dsl = JSONObject.of(
        "answer", JSONObject.of(
            "steps", JSONArray.of(JSONObject.of(
                "graph", JSONObject.of(
                    "patterns", JSONArray.of(JSONObject.of(
                        "objects", JSONArray.of(
                            JSONObject.of("idx", 0, "variable", "p", "class", "person"),
                            JSONObject.of("idx", 1, "variable", "o", "class", "org"),
                            JSONObject.of("idx", 2, "variable", "r", "class", "role"),
                            JSONObject.of("idx", 3, "variable", "c", "class", "campus")),
                        "relationship", JSONArray.of(
                            JSONObject.of("from", 0, "to", 1, "type", JSONArray.of("person_to_org")))))),
                "output", JSONObject.of(
                    "to_user", true,
                    "fields", JSONArray.of(
                        JSONObject.of("variable", "o", "field", "name", "as", "org_name"),
                        JSONObject.of("variable", "p", "field", "*", "function", "COUNT", "as", "headcount")))))));

    JSONObject graph = QuerySourceAnalysis.fromDsl(dsl, definitions);

    Map<String, String> classLabels = graph.getJSONArray("nodes").stream()
        .map(JSONObject::from)
        .filter(node -> "class".equals(node.getString("kind")))
        .collect(Collectors.toMap(node -> node.getString("className"), node -> node.getString("label")));

    assertEquals(
        Map.of("person", "教职工", "org", "组织机构", "role", "role", "campus", "campus"),
        classLabels);
    assertEquals(
        "教职工 / 组织机构 / role / campus",
        graph.getJSONArray("queries").getJSONObject(0).getString("label"));
  }

  @Test
  void relationEdgeUsesRelationshipDescAndFallsBackToInternalName() {
    List<Map<String, Object>> definitions = List.of(
        JSONObject.of("className", "person", "showName", "教职工",
            "attrs", JSONArray.of(JSONObject.of("name", "id", "showName", "工号", "enable", true))),
        JSONObject.of("className", "org", "showName", "组织机构",
            "attrs", JSONArray.of(JSONObject.of("name", "name", "showName", "机构名称", "enable", true))),
        JSONObject.of("className", "role", "showName", "岗位",
            "attrs", JSONArray.of(JSONObject.of("name", "code", "enable", true))));

    JSONObject dsl = JSONObject.of(
        "answer", JSONObject.of(
            "steps", JSONArray.of(JSONObject.of(
                "graph", JSONObject.of(
                    "patterns", JSONArray.of(JSONObject.of(
                        "objects", JSONArray.of(
                            JSONObject.of("idx", 0, "variable", "p", "class", "person"),
                            JSONObject.of("idx", 1, "variable", "o", "class", "org"),
                            JSONObject.of("idx", 2, "variable", "r", "class", "role")),
                        "relationship", JSONArray.of(
                            JSONObject.of("from", 0, "to", 1, "type", JSONArray.of("person_to_org")),
                            JSONObject.of("from", 0, "to", 2, "type", JSONArray.of("person_to_role")))))),
                "output", JSONObject.of(
                    "to_user", true,
                    "fields", JSONArray.of(
                        JSONObject.of("variable", "o", "field", "name", "as", "org_name")))))));

    Map<String, Object> relationships = Map.of(
        "person_to_org", Map.of("fromclass", "person", "toclass", "org", "desc", " 担任 "),
        "person_to_role", Map.of("fromclass", "person", "toclass", "role", "desc", "   "));

    JSONObject graph = QuerySourceAnalysis.fromDsl(dsl, definitions, relationships);
    Map<String, String> labelsByName = graph.getJSONArray("edges").stream()
        .map(JSONObject::from)
        .filter(edge -> "relation".equals(edge.getString("kind")))
        .collect(Collectors.toMap(edge -> edge.getString("name"), edge -> edge.getString("label")));

    assertEquals(Map.of("person_to_org", "担任", "person_to_role", "person_to_role"), labelsByName);
  }

  @Test
  void implicitPrimaryKeyIdIsRecognizedBySourceAnalysisAndAuthorizeInputsOnlyWhenNoPrimaryKeyIsDeclared() {
    List<Map<String, Object>> definitions = List.of(
        JSONObject.of("className", "org", "showName", "Organization",
            "attrs", JSONArray.of(JSONObject.of("name", "name", "showName", "Name", "enable", true))),
        JSONObject.of("className", "custom_pk", "showName", "CustomPK",
            "attrs", JSONArray.of(
                JSONObject.of("name", "code", "showName", "Code", "type", "varchar", "enable", true, "primaryKey", true),
                JSONObject.of("name", "name", "showName", "Name", "enable", true))),
        JSONObject.of("className", "disabled_id", "showName", "DisabledId",
            "attrs", JSONArray.of(
                JSONObject.of("name", "id", "showName", "ID", "type", "varchar", "enable", false),
                JSONObject.of("name", "name", "showName", "Name", "enable", true))));

    JSONObject orgDsl = JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(JSONObject.of(
        "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of(
            "objects", JSONArray.of(JSONObject.of("idx", 0, "variable", "o", "class", "org"))))),
        "output", JSONObject.of("to_user", true, "fields", JSONArray.of(
            JSONObject.of("variable", "o", "field", "name", "as", "name"),
            JSONObject.of("variable", "o", "field", "id", "as", "id")))))));

    JSONObject graph = QuerySourceAnalysis.fromDsl(orgDsl, definitions);
    assertEquals(
        Set.of(new QueryPermissions.Source("org", "id", QueryPermissions.Use.DETAIL)),
        QueryPermissions.sources(graph).get("id"));

    UserDataPermission admin = new UserDataPermission();
    admin.setFullData(true);
    QueryPermissions.authorizeInputs(graph, admin, definitions);

    // Non-admin without permission on id is still refused with 403.
    UserDataPermission restricted = new UserDataPermission();
    FieldPermission orgPerm = new FieldPermission("org");
    orgPerm.getVisibleFields().add("name");
    restricted.addFieldPermission(orgPerm);
    assertEquals(403, assertThrows(ResponseStatusException.class,
        () -> QueryPermissions.authorizeInputs(graph, restricted, definitions)).getStatusCode().value());

    // When an explicit primaryKey is declared, undeclared id is still unknown and names the class.
    JSONObject customPkDsl = JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(JSONObject.of(
        "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of(
            "objects", JSONArray.of(JSONObject.of("idx", 0, "variable", "c", "class", "custom_pk"))))),
        "output", JSONObject.of("to_user", true, "fields", JSONArray.of(
            JSONObject.of("variable", "c", "field", "id", "as", "id")))))));
    var customError = assertThrows(DslContractViolationException.class,
        () -> QuerySourceAnalysis.fromDsl(customPkDsl, definitions));
    assertTrue(customError.getMessage().contains("id") && customError.getMessage().contains("custom_pk"),
        customError.getMessage());

    // An explicitly disabled id attribute is not bypassed by the implicit primary-key fallback.
    JSONObject disabledIdDsl = JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(JSONObject.of(
        "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of(
            "objects", JSONArray.of(JSONObject.of("idx", 0, "variable", "d", "class", "disabled_id"))))),
        "output", JSONObject.of("to_user", true, "fields", JSONArray.of(
            JSONObject.of("variable", "d", "field", "id", "as", "id")))))));
    var disabledError = assertThrows(DslContractViolationException.class,
        () -> QuerySourceAnalysis.fromDsl(disabledIdDsl, definitions));
    assertTrue(disabledError.getMessage().contains("id") && disabledError.getMessage().contains("disabled_id"),
        disabledError.getMessage());
  }
}

package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;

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
}

package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class FunctionPackageTest {

  private static List<Map<String, Object>> classDefs() {
    return List.of(Map.of(
        "className", "Employee",
        "showName", "员工",
        "attrs", List.of(
            Map.of("name", "id", "showName", "工号", "enable", true),
            Map.of("name", "dept", "showName", "部门", "enable", true),
            Map.of("name", "salary", "showName", "薪资", "enable", true),
            Map.of("name", "disabled_col", "showName", "禁用列", "enable", false))));
  }

  private static String sampleDsl() {
    return JSONObject.of(
        "problem", "List employees",
        "answer", JSONObject.of("steps", JSONArray.of(JSONObject.of(
            "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of(
                "objects", JSONArray.of(JSONObject.of("idx", 0, "variable", "e", "class", "Employee"))))),
            "output", JSONObject.of("to_user", true, "fields", JSONArray.of(
                JSONObject.of("variable", "e", "field", "dept", "as", "dept"),
                JSONObject.of("variable", "e", "field", "salary", "as", "salary"))))))).toJSONString();
  }

  @Test
  void acceptsSingleDslJsonAndAlwaysNamesItQueryJsonWithStandardMainPy() {
    List<FunctionFile> accepted = FunctionPackage.accept(
        List.of(new FunctionFile("custom_name.json", sampleDsl())), List.of(), "en");
    assertEquals(2, accepted.size());
    assertEquals("main.py", accepted.get(0).getPath());
    assertEquals(FunctionPackage.STANDARD_PURE_DSL_MAIN_PY, accepted.get(0).getContent());
    assertEquals("query.json", accepted.get(1).getPath());
    assertTrue(FunctionPackage.isPureDsl(accepted, List.of()));
    assertFalse(FunctionPackage.isPureDsl(accepted, List.of(new Parameter())));
  }

  @Test
  void allowsUnreferencedNestedPythonFilesForLegacyMigrationPlaceholders() {
    List<FunctionFile> accepted = FunctionPackage.accept(List.of(
        new FunctionFile("legacy/original.py", "def old():\n    pass\n"),
        new FunctionFile("main.py", "# ontomato-python:2\nraise RuntimeError('not migrated')\n")),
        List.of(), "en");
    assertEquals(List.of("legacy/original.py", "main.py"),
        accepted.stream().map(FunctionFile::getPath).toList());
    assertFalse(FunctionPackage.isPureDsl(accepted, List.of()));
  }

  @Test
  void rejectsReservedRuntimeFilenamesAndPathTraversal() {
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.path("query_runtime.py"));
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.path("parameters.json"));
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.path("_uploads"));
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.path("_uploads/doc.pdf"));
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.path("../escape.py"));
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.path("/abs.py"));
  }

  @Test
  void hashIsOrderIndependentAndChangesWhenAnyFileChanges() {
    FunctionFile a = new FunctionFile("helpers.py", "X = 1\n");
    FunctionFile b = new FunctionFile("main.py", "# ontomato-python:2\nimport helpers\n");
    String h1 = FunctionPackage.hash(List.of(a, b));
    String h2 = FunctionPackage.hash(List.of(b, a));
    assertEquals(h1, h2);
    assertEquals(64, h1.length());
    String h3 = FunctionPackage.hash(List.of(new FunctionFile("helpers.py", "X = 2\n"), b));
    assertNotEquals(h1, h3);
  }

  @Test
  void convertsOutputColumnsToSingleSourceAnalysisWithExactMaskingUsesAndTransform() {
    JSONArray cols = JSONArray.of(
        JSONObject.of("key", "dept", "label", "部门",
            "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "dept", "use", "group")),
            "transform", "按部门分组"),
        JSONObject.of("key", "avg_salary", "label", "平均薪资",
            "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "salary", "use", "aggregate")),
            "transform", "计算各部门薪资平均值"),
        JSONObject.of("key", "ratio_detail",
            "sources", JSONArray.of(
                JSONObject.of("className", "Employee", "attrName", "id", "use", "detail"),
                JSONObject.of("className", "Employee", "attrName", "salary", "use", "aggregate")),
            "transform", "员工工号与部门平均薪资拼接"),
        JSONObject.of("key", "unit", "sources", new JSONArray(), "transform", "固定常量 CNY"));

    JSONObject graph = FunctionPackage.toSourceAnalysis(cols, null, classDefs());
    Map<String, Set<QueryPermissions.Source>> sources = QueryPermissions.sources(graph);
    assertEquals(Set.of(new QueryPermissions.Source("Employee", "dept", QueryPermissions.Use.GROUP)), sources.get("dept"));
    assertEquals(Set.of(new QueryPermissions.Source("Employee", "salary", QueryPermissions.Use.AGGREGATE)), sources.get("avg_salary"));
    assertEquals(Set.of(
        new QueryPermissions.Source("Employee", "id", QueryPermissions.Use.DETAIL),
        new QueryPermissions.Source("Employee", "salary", QueryPermissions.Use.AGGREGATE)), sources.get("ratio_detail"));
    assertEquals(Set.of(), sources.get("unit"));

    JSONArray projected = FunctionPackage.projectOutputColumns(graph);
    assertEquals(4, projected.size());
    assertEquals("计算各部门薪资平均值", projected.getJSONObject(1).getString("transform"));
  }

  @Test
  void rejectsUnknownOrDisabledSchemaAttributesInOutputColumns() {
    JSONArray bad = JSONArray.of(JSONObject.of("key", "x",
        "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "disabled_col", "use", "detail")),
        "transform", "直接输出"));
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.toSourceAnalysis(bad, null, classDefs()));
  }

  @Test
  void buildsDeterministicExplanationForPureDslWithoutLlm() {
    List<FunctionFile> files = FunctionPackage.fromDsl(sampleDsl());
    FunctionPackage.DeterministicExplanation exp = FunctionPackage.buildPureDslExplanation(
        files, JSONObject.of("dept", "部门", "salary", "薪资"), classDefs(), "zh-CN");
    assertEquals(Function.EXPLANATION_VERSION, exp.explanationVersion());
    assertEquals(FunctionPackage.hash(files), exp.codeHash());
    assertEquals(2, exp.codeSegments().size());
    assertEquals("main.py", exp.codeSegments().getJSONObject(0).getString("file"));
    assertEquals("query.json", exp.codeSegments().getJSONObject(1).getString("file"));
    assertEquals(List.of("dept", "salary"), QuerySourceAnalysis.outputKeys(exp.sourceAnalysis()));
  }

  private static List<Map<String, Object>> multiClassDefs() {
    return List.of(
        Map.of("className", "Employee", "showName", "员工", "attrs", List.of(
            Map.of("name", "id", "showName", "工号", "enable", true),
            Map.of("name", "name", "showName", "姓名", "enable", true),
            Map.of("name", "salary", "showName", "薪资", "enable", true),
            Map.of("name", "disabled_attr", "showName", "禁用字段", "enable", false))),
        Map.of("className", "Department", "showName", "部门", "attrs", List.of(
            Map.of("name", "id", "showName", "部门ID", "enable", true),
            Map.of("name", "name", "showName", "部门名称", "enable", true))),
        Map.of("className", "Budget", "showName", "预算", "attrs", List.of(
            Map.of("name", "dept_id", "showName", "部门编号", "enable", true),
            Map.of("name", "amount", "showName", "预算金额", "enable", true),
            Map.of("name", "year", "showName", "年份", "enable", true))));
  }

  private static Map<String, Object> multiRelationships() {
    return Map.of("works_in", Map.of("fromclass", "Employee", "toclass", "Department", "desc", "任职于"));
  }

  private static JSONObject employeeDeptDsl(String deptFilterValue) {
    JSONObject empObj = JSONObject.of("idx", 0, "variable", "e", "class", "Employee");
    JSONObject deptObj = JSONObject.of("idx", 1, "variable", "d", "class", "Department");
    if (deptFilterValue != null) {
      deptObj.put("conditions", JSONObject.of("properties",
          JSONObject.of("field", "name", "operator", "=", "value", deptFilterValue)));
    }
    return JSONObject.of(
        "problem", "Query employees and departments",
        "answer", JSONObject.of("steps", JSONArray.of(JSONObject.of(
            "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of(
                "objects", JSONArray.of(empObj, deptObj),
                "relationship", JSONArray.of(JSONObject.of("from", 0, "to", 1, "type", JSONArray.of("works_in")))))),
            "output", JSONObject.of(
                "to_user", true,
                "group_by", JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", "d", "field", "id"))),
                "fields", JSONArray.of(
                    JSONObject.of("variable", "d", "field", "id", "as", "internal_dept_id"),
                    JSONObject.of("variable", "e", "field", "salary", "function", "SUM", "as", "internal_sal_sum")),
                "having", JSONObject.of("field", "salary", "variable", "e", "function", "SUM", "operator", ">", "value", 100))))));
  }

  private static JSONObject budgetDsl(int year) {
    return JSONObject.of(
        "problem", "Query department budgets",
        "answer", JSONObject.of("steps", JSONArray.of(JSONObject.of(
            "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of(
                "objects", JSONArray.of(JSONObject.of("idx", 0, "variable", "b", "class", "Budget",
                    "conditions", JSONObject.of("properties",
                        JSONObject.of("field", "year", "operator", "=", "value", year))))))),
            "output", JSONObject.of("to_user", true, "fields", JSONArray.of(
                JSONObject.of("variable", "b", "field", "dept_id", "as", "b_dept"),
                JSONObject.of("variable", "b", "field", "amount", "as", "b_amount")))))));
  }

  @Test
  void mergesDslRelationsAndPythonJoinsWithoutMergingInternalDslOutputsAndDropsInvalidJoins() {
    var defs = multiClassDefs();
    var rels = multiRelationships();
    JSONObject q1 = QuerySourceAnalysis.fromDsl(employeeDeptDsl("R&D"), defs, rels);
    JSONObject q2 = QuerySourceAnalysis.fromDsl(budgetDsl(2026), defs, rels);

    JSONArray outputCols = JSONArray.of(
        JSONObject.of("key", "total_salary", "transform", "Sum of employee salaries",
            "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "salary", "use", "aggregate"))),
        JSONObject.of("key", "budget_amount", "transform", "Department budget",
            "sources", JSONArray.of(JSONObject.of("className", "Budget", "attrName", "amount", "use", "detail"))));
    JSONArray joins = JSONArray.of(
        JSONObject.of(
            "left", JSONObject.of("queryIndex", 0, "className", "Department", "attrName", "id"),
            "right", JSONObject.of("queryIndex", 1, "className", "Budget", "attrName", "dept_id")),
        // Duplicate reversed join should be deduplicated.
        JSONObject.of(
            "left", JSONObject.of("queryIndex", 1, "className", "Budget", "attrName", "dept_id"),
            "right", JSONObject.of("queryIndex", 0, "className", "Department", "attrName", "id")),
        // Invalid joins: out-of-range queryIndex, unqueried field, disabled attr, malformed item.
        JSONObject.of(
            "left", JSONObject.of("queryIndex", 9, "className", "Department", "attrName", "id"),
            "right", JSONObject.of("queryIndex", 1, "className", "Budget", "attrName", "dept_id")),
        JSONObject.of(
            "left", JSONObject.of("queryIndex", 0, "className", "Employee", "attrName", "name"),
            "right", JSONObject.of("queryIndex", 1, "className", "Budget", "attrName", "dept_id")),
        JSONObject.of(
            "left", JSONObject.of("className", "Employee", "attrName", "disabled_attr"),
            "right", JSONObject.of("className", "Budget", "attrName", "dept_id")),
        "not-an-object");

    JSONObject graph = FunctionPackage.toSourceAnalysis(
        outputCols, joins, new FunctionPackage.SourceGraphOptions(List.of(q1, q2), true, true), null, defs);

    // Internal DSL outputs (internal_dept_id, internal_sal_sum, b_dept, b_amount) must NOT leak into graph outputs.
    assertEquals(List.of("total_salary", "budget_amount"), QuerySourceAnalysis.outputKeys(graph));

    var relationEdges = graph.getJSONArray("edges").stream().map(JSONObject::from)
        .filter(e -> "relation".equals(e.getString("kind"))).toList();
    assertEquals(1, relationEdges.size());
    assertEquals("任职于", relationEdges.get(0).getString("label"));
    assertEquals("works_in", relationEdges.get(0).getString("name"));

    var joinEdges = graph.getJSONArray("edges").stream().map(JSONObject::from)
        .filter(e -> "join".equals(e.getString("kind"))).toList();
    assertEquals(1, joinEdges.size());
    assertEquals("部门ID = 部门编号", joinEdges.get(0).getString("label"));
    assertEquals("id", joinEdges.get(0).getString("sourceAttr"));
    assertEquals("dept_id", joinEdges.get(0).getString("targetAttr"));

    // All filters (including HAVING remapped off internal DSL operations) must reference existing nodes.
    assertTrue(graph.getJSONArray("filters").size() >= 2);
    assertDoesNotThrow(() -> FunctionPackage.validateSourcesExistInSchema(graph, defs));
  }

  @Test
  void deduplicatesLoopExecutedDslsByStructureAndMapsOriginalQueryIndex() {
    var defs = multiClassDefs();
    var rels = multiRelationships();
    // 5 loop executions of the exact same Budget DSL structure with different years + 1 Employee-Department DSL.
    List<JSONObject> dsls = List.of(
        QuerySourceAnalysis.fromDsl(budgetDsl(2021), defs, rels),
        QuerySourceAnalysis.fromDsl(budgetDsl(2022), defs, rels),
        QuerySourceAnalysis.fromDsl(budgetDsl(2023), defs, rels),
        QuerySourceAnalysis.fromDsl(budgetDsl(2024), defs, rels),
        QuerySourceAnalysis.fromDsl(budgetDsl(2025), defs, rels),
        QuerySourceAnalysis.fromDsl(employeeDeptDsl("R&D"), defs, rels));

    JSONArray outputCols = JSONArray.of(
        JSONObject.of("key", "budget_amount", "transform", "Budget",
            "sources", JSONArray.of(JSONObject.of("className", "Budget", "attrName", "amount", "use", "detail"))));
    // Model cites original queryIndex 4 (the 5th loop execution) and original queryIndex 5.
    JSONArray joins = JSONArray.of(JSONObject.of(
        "left", JSONObject.of("queryIndex", 4, "className", "Budget", "attrName", "dept_id"),
        "right", JSONObject.of("queryIndex", 5, "className", "Department", "attrName", "id")));

    JSONObject graph = FunctionPackage.toSourceAnalysis(
        outputCols, joins, new FunctionPackage.SourceGraphOptions(dsls, true, true), null, defs);

    // 5 structurally identical Budget executions collapse to 1 query (+ 1 Employee-Department query = 2 total).
    assertEquals(2, graph.getJSONArray("queries").size());
    var budgetFilters = graph.getJSONArray("filters").stream().map(JSONObject::from)
        .filter(f -> "q-1".equals(f.getString("queryId"))).toList();
    assertEquals(1, budgetFilters.size());
    assertTrue(budgetFilters.get(0).getString("label").contains("×5"));

    var joinEdges = graph.getJSONArray("edges").stream().map(JSONObject::from)
        .filter(e -> "join".equals(e.getString("kind"))).toList();
    assertEquals(1, joinEdges.size());
    assertEquals("部门编号 = 部门ID", joinEdges.get(0).getString("label"));
  }

  @Test
  void ignoresQueryIndexWhenDisabledAndRejectsDisabledJoinAttrInSchemaCheck() {
    var defs = multiClassDefs();
    var rels = multiRelationships();
    JSONObject q1 = QuerySourceAnalysis.fromDsl(employeeDeptDsl(null), defs, rels);
    JSONObject q2 = QuerySourceAnalysis.fromDsl(budgetDsl(2026), defs, rels);
    JSONArray outputCols = JSONArray.of(
        JSONObject.of("key", "budget_amount", "transform", "Budget",
            "sources", JSONArray.of(JSONObject.of("className", "Budget", "attrName", "amount", "use", "detail"))));
    // Bogus queryIndex is ignored when allowQueryIndex=false (speculative concurrent path).
    JSONArray joins = JSONArray.of(JSONObject.of(
        "left", JSONObject.of("queryIndex", 99, "className", "Department", "attrName", "id"),
        "right", JSONObject.of("queryIndex", -1, "className", "Budget", "attrName", "dept_id")));

    JSONObject graph = FunctionPackage.toSourceAnalysis(
        outputCols, joins, new FunctionPackage.SourceGraphOptions(List.of(q1, q2), true, false), null, defs);
    var joinEdges = graph.getJSONArray("edges").stream().map(JSONObject::from)
        .filter(e -> "join".equals(e.getString("kind"))).toList();
    assertEquals(1, joinEdges.size());

    // Tamper join attr to disabled attribute -> validateSourcesExistInSchema must reject it.
    joinEdges.get(0).put("sourceAttr", "missing_attr");
    assertThrows(IllegalArgumentException.class, () -> FunctionPackage.validateSourcesExistInSchema(graph, defs));
  }

  @Test
  void permissionSourcesAndMaskingStayIdenticalAcrossPureDslSingleDslPythonAndJoinedTwoDslPython() {
    var defs = multiClassDefs();
    var rels = multiRelationships();

    // Restricted user: Employee.salary is groupable only (not detail-visible); Budget.amount is visible; Department.id is visible.
    UserDataPermission permission = new UserDataPermission();
    FieldPermission empPerm = new FieldPermission("Employee");
    empPerm.getGroupableColumns().add("salary");
    empPerm.getVisibleFields().add("name");
    permission.addFieldPermission(empPerm);
    FieldPermission deptPerm = new FieldPermission("Department");
    deptPerm.getVisibleFields().add("id");
    deptPerm.getVisibleFields().add("name");
    permission.addFieldPermission(deptPerm);
    FieldPermission budgetPerm = new FieldPermission("Budget");
    budgetPerm.getVisibleFields().add("dept_id");
    budgetPerm.getVisibleFields().add("amount");
    budgetPerm.getVisibleFields().add("year");
    permission.addFieldPermission(budgetPerm);

    // 1) Pure DSL: before (no relationship_rule) vs after (with relationship_rule description).
    JSONObject pureDsl = employeeDeptDsl(null);
    JSONObject pureBefore = QuerySourceAnalysis.fromDsl(pureDsl, defs);
    JSONObject pureAfter = QuerySourceAnalysis.fromDsl(pureDsl, defs, rels);
    JSONArray pureRows = JSONArray.of(JSONObject.of("internal_dept_id", "D1", "internal_sal_sum", 500));
    assertEquals(QueryPermissions.sources(pureBefore), QueryPermissions.sources(pureAfter));
    assertEquals(QueryPermissions.mask(pureRows, pureBefore, permission), QueryPermissions.mask(pureRows, pureAfter, permission));

    // 2) Single DSL + Python: flat graph (old) vs merged graph with DSL relation (new).
    JSONArray singleCols = JSONArray.of(
        JSONObject.of("key", "raw_sal", "transform", "Raw salary",
            "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "salary", "use", "detail"))),
        JSONObject.of("key", "sum_sal", "transform", "Sum salary",
            "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "salary", "use", "aggregate"))));
    JSONObject singleBefore = FunctionPackage.toSourceAnalysis(singleCols, null, defs);
    JSONObject singleAfter = FunctionPackage.toSourceAnalysis(
        singleCols, null, new FunctionPackage.SourceGraphOptions(List.of(pureAfter), true, true), null, defs);
    JSONArray singleRows = JSONArray.of(JSONObject.of("raw_sal", 100, "sum_sal", 500));
    assertEquals(QueryPermissions.sources(singleBefore), QueryPermissions.sources(singleAfter));
    assertEquals(QueryPermissions.mask(singleRows, singleBefore, permission), QueryPermissions.mask(singleRows, singleAfter, permission));
    assertEquals("****", QueryPermissions.mask(singleRows, singleAfter, permission).getJSONObject(0).get("raw_sal"));
    assertEquals(500, QueryPermissions.mask(singleRows, singleAfter, permission).getJSONObject(0).get("sum_sal"));

    // 3) Two DSLs + Python join: flat graph (old) vs merged graph with DSL relations + join edge (new).
    JSONObject q2 = QuerySourceAnalysis.fromDsl(budgetDsl(2026), defs, rels);
    JSONArray twoCols = JSONArray.of(
        JSONObject.of("key", "raw_sal", "transform", "Raw salary",
            "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "salary", "use", "detail"))),
        JSONObject.of("key", "budget_amount", "transform", "Budget amount",
            "sources", JSONArray.of(JSONObject.of("className", "Budget", "attrName", "amount", "use", "detail"))));
    JSONArray joins = JSONArray.of(JSONObject.of(
        "left", JSONObject.of("queryIndex", 0, "className", "Department", "attrName", "id"),
        "right", JSONObject.of("queryIndex", 1, "className", "Budget", "attrName", "dept_id")));
    JSONObject twoBefore = FunctionPackage.toSourceAnalysis(twoCols, null, defs);
    JSONObject twoAfter = FunctionPackage.toSourceAnalysis(
        twoCols, joins, new FunctionPackage.SourceGraphOptions(List.of(pureAfter, q2), true, true), null, defs);
    JSONArray twoRows = JSONArray.of(JSONObject.of("raw_sal", 100, "budget_amount", 1000));
    assertEquals(QueryPermissions.sources(twoBefore), QueryPermissions.sources(twoAfter));
    assertEquals(QueryPermissions.mask(twoRows, twoBefore, permission), QueryPermissions.mask(twoRows, twoAfter, permission));
    assertEquals("****", QueryPermissions.mask(twoRows, twoAfter, permission).getJSONObject(0).get("raw_sal"));
    assertEquals(1000, QueryPermissions.mask(twoRows, twoAfter, permission).getJSONObject(0).get("budget_amount"));
  }
}

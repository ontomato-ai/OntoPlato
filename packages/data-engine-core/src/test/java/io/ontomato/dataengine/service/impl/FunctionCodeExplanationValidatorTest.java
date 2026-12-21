package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryPermissions;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class FunctionCodeExplanationValidatorTest {
  static final List<FunctionFile> FILES = List.of(
      new FunctionFile("main.py", "# ontomato-python:2\nimport helpers\n"),
      new FunctionFile("helpers.py", "pass\n"));
  static final List<Map<String, Object>> SCHEMA = List.of(Map.of("className", "Employee", "attrs",
      List.of(Map.of("name", "salary", "enable", true))));

  static JSONObject segment(String file, int end) {
    var segment = JSONObject.of("id", "s1", "kind", "COMPUTE", "title", "Calculate salary",
        "codeRange", JSONObject.of("start", 1, "end", end));
    if (file != null) segment.put("file", file);
    return segment;
  }

  static JSONObject column(String key, String attr) {
    return JSONObject.of("key", key, "transform", "Calculate the mean",
        "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", attr, "use", "aggregate")));
  }

  @Test
  void checksEachNestedFileRangeAndPersistsInheritedFile() {
    var parent = segment("main.py", 2);
    var child = segment(null, 2);
    var helper = segment("helpers.py", 2);
    parent.put("children", JSONArray.of(child, helper));
    var result = JSONObject.of("segs", JSONArray.of(parent), "operations", new JSONArray(), "negativeEffect", "");
    var invalid = assertThrows(IllegalArgumentException.class, () ->
        FunctionCodeExplanationValidator.validate(Function.OPERATION_WRITE, FILES, result, null, SCHEMA));
    assertTrue(invalid.getMessage().contains("segs[0].children[1].codeRange"));

    helper.getJSONObject("codeRange").put("end", 1);
    var verified = FunctionCodeExplanationValidator.validate(Function.OPERATION_WRITE, FILES, result, null, SCHEMA);
    var children = verified.codeSegments().getJSONObject(0).getJSONArray("children");
    assertEquals("main.py", children.getJSONObject(0).getString("file"));
    assertEquals("helpers.py", children.getJSONObject(1).getString("file"));
    assertNull(verified.sourceAnalysis());
  }

  @Test
  void rejectsFabricatedOrMissingWriteClassInExplanationAndNormalizesSchemaNames() {
    List<Map<String, Object>> multiSchema = List.of(
        Map.of("className", "/Employee", "attrs", List.of(Map.of("name", "id", "enable", true))),
        Map.of("className", "Department", "attrs", List.of(Map.of("name", "id", "enable", true))));

    // Fail-closed: fabricated class not in domain schema MUST fail validation.
    var fabricated = JSONObject.of(
        "segs", JSONArray.of(JSONObject.of(
            "id", "s1", "file", "main.py", "kind", "UPDATE_OBJECT", "title", "Write ghost",
            "class", "NonExistentClass", "codeRange", JSONObject.of("start", 1, "end", 2))),
        "operations", JSONArray.of("Update ghost"), "negativeEffect", "");
    OwnerRefusal unknown = assertThrows(OwnerRefusal.class, () ->
        FunctionCodeExplanationValidator.validate(Function.OPERATION_WRITE, FILES, fabricated, null, multiSchema));
    assertEquals("FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID", unknown.code());
    assertTrue(unknown.getMessage().contains("NonExistentClass"));

    // Fail-closed: edge write referencing an unknown targetClass MUST fail validation.
    var fabricatedEdge = JSONObject.of(
        "segs", JSONArray.of(JSONObject.of(
            "id", "s1", "file", "main.py", "kind", "CREATE_EDGE", "title", "Link ghost",
            "relation", "belongs_to", "sourceClass", "Employee", "targetClass", "UnknownTarget",
            "codeRange", JSONObject.of("start", 1, "end", 2))),
        "operations", JSONArray.of("Link"), "negativeEffect", "");
    OwnerRefusal unknownEdge = assertThrows(OwnerRefusal.class, () ->
        FunctionCodeExplanationValidator.validate(Function.OPERATION_WRITE, FILES, fabricatedEdge, null, multiSchema));
    assertEquals("FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID", unknownEdge.code());
    assertTrue(unknownEdge.getMessage().contains("UnknownTarget"));

    // Leading-slash normalization: bare "Employee" resolves to canonical "/Employee".
    var valid = JSONObject.of(
        "segs", JSONArray.of(JSONObject.of(
            "id", "s1", "file", "main.py", "kind", "CREATE_EDGE", "title", "Link dept",
            "relation", "belongs_to", "sourceClass", "Employee", "targetClass", "/Department",
            "codeRange", JSONObject.of("start", 1, "end", 2))),
        "operations", JSONArray.of("Link employee to department"), "negativeEffect", "");
    var accepted = FunctionCodeExplanationValidator.validate(Function.OPERATION_WRITE, FILES, valid, null, multiSchema);
    assertEquals(List.of("/Employee", "Department"), ActionDefinitionProjector.writeClasses(accepted.codeSegments()));
  }

  @Test
  void requiresReadLineageAndRevalidatesStoredGraphAgainstCurrentSchema() {
    var result = JSONObject.of("segs", JSONArray.of(segment("main.py", 2)),
        "operations", new JSONArray(), "negativeEffect", "");
    assertThrows(OwnerRefusal.class, () ->
        FunctionCodeExplanationValidator.validate(Function.OPERATION_READ, FILES, result, null, SCHEMA));
    result.put("outputColumns", JSONArray.of(column("avg", "missing")));
    assertThrows(OwnerRefusal.class, () ->
        FunctionCodeExplanationValidator.validate(Function.OPERATION_READ, FILES, result, null, SCHEMA));

    result.put("outputColumns", JSONArray.of(column("avg", "salary")));
    var verified = FunctionCodeExplanationValidator.validate(Function.OPERATION_READ, FILES, result, null, SCHEMA);
    assertEquals(Set.of(new QueryPermissions.Source("Employee", "salary", QueryPermissions.Use.AGGREGATE)),
        QueryPermissions.sources(verified.sourceAnalysis()).get("avg"));

    var function = new Function();
    function.setOperation(Function.OPERATION_READ);
    function.setFiles(FILES);
    function.setCodeSegments(verified.codeSegments());
    function.setCodeHash(FunctionPackage.hash(FILES));
    function.setExplanationVersion(Function.EXPLANATION_VERSION);
    var returns = new ReturnDef();
    returns.setSourceAnalysis(verified.sourceAnalysis());
    function.setReturnDef(returns);
    assertTrue(FunctionCodeExplanationValidator.ready(function));
    assertDoesNotThrow(() -> FunctionCodeExplanationValidator.requireReady(function, SCHEMA));
    assertEquals("FUNCTION_EXPLANATION_REQUIRED", assertThrows(OwnerRefusal.class,
        () -> FunctionCodeExplanationValidator.requireReady(function, List.of())).code());
  }

  @Test
  void callInterfaceSegmentNamesTheContractWithoutAddingConcreteWriteClasses() {
    var valid = JSONObject.of(
        "segs", JSONArray.of(JSONObject.of(
            "id", "s1", "file", "main.py", "kind", "CALL_INTERFACE", "title", "Ensure linked entity",
            "interfaceKey", "ILinkedEntity", "actionKey", "ensureLinked", "className", "OrderItem",
            "codeRange", JSONObject.of("start", 1, "end", 2))),
        "operations", JSONArray.of("Ensure linked entity through Interface"), "negativeEffect", "");
    var accepted = FunctionCodeExplanationValidator.validate(
        Function.OPERATION_WRITE, FILES, valid, null, SCHEMA);
    assertEquals(List.of(), FunctionCodeExplanationValidator.validateWriteScope(
        accepted.codeSegments(), SCHEMA));
    var effect = ActionDefinitionProjector.project(action(accepted.codeSegments())).getJSONArray("effects").getJSONObject(0);
    assertEquals("CALL_INTERFACE", effect.getString("kind"));
    assertEquals("ILinkedEntity", effect.getString("interfaceKey"));
    assertEquals("ensureLinked", effect.getString("actionKey"));
    assertEquals("OrderItem", effect.getString("className"));

    var missingAction = JSONObject.of(
        "segs", JSONArray.of(JSONObject.of(
            "id", "s1", "file", "main.py", "kind", "CALL_INTERFACE", "title", "Missing action",
            "interfaceKey", "ILinkedEntity",
            "codeRange", JSONObject.of("start", 1, "end", 2))),
        "operations", JSONArray.of(), "negativeEffect", "");
    assertThrows(OwnerRefusal.class, () ->
        FunctionCodeExplanationValidator.validate(Function.OPERATION_WRITE, FILES, missingAction, null, SCHEMA));
  }

  private static io.ontomato.dataengine.bean.action.Action action(JSONArray segments) {
    var action = new io.ontomato.dataengine.bean.action.Action();
    action.setName("outer");
    action.setDomainId("d1");
    var function = new Function();
    function.setOperation(Function.OPERATION_WRITE);
    function.setCodeSegments(segments);
    action.setFunction(function);
    return action;
  }
}

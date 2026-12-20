package io.ontomato.dataengine.service.impl;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.util.DBSchemaUtil;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

public final class FunctionCodeExplanationValidator {
  private static final Set<String> KINDS = Set.of(
      "QUERY", "CREATE_OBJECT", "UPDATE_OBJECT", "DELETE_OBJECT", "CREATE_EDGE", "DELETE_EDGE",
      "APPEND_VECTOR", "UPDATE_VECTOR", "DELETE_VECTOR", "CALL_INTERFACE", "COMPUTE", "EXTERNAL_CALL",
      "BRANCH", "LOOP", "TRY_CATCH", "ERROR_HANDLING", "CUSTOM");
  private static final Set<String> SINGLE_CLASS_WRITE_KINDS = Set.of(
      "CREATE_OBJECT", "UPDATE_OBJECT", "DELETE_OBJECT",
      "APPEND_VECTOR", "UPDATE_VECTOR", "DELETE_VECTOR");
  private static final Set<String> EDGE_WRITE_KINDS = Set.of("CREATE_EDGE", "DELETE_EDGE");

  public record Accepted(JSONArray codeSegments, BusinessMeaning businessMeaning, JSONObject sourceAnalysis) {}

  private FunctionCodeExplanationValidator() {}

  public static Accepted validate(String operation, List<FunctionFile> files, JSONObject result,
      JSONObject columnLabels, List<Map<String, Object>> classDefs) {
    return validate(operation, files, result, columnLabels, classDefs, List.of());
  }

  public static Accepted validate(String operation, List<FunctionFile> files, JSONObject result,
      JSONObject columnLabels, List<Map<String, Object>> classDefs, List<JSONObject> staticDslGraphs) {
    requireOperation(operation);
    if (result == null) throw new IllegalArgumentException("Expected a function explanation object");
    JSONObject graph;
    try {
      var columns = result.get("outputColumns");
      boolean read = Function.OPERATION_READ.equals(operation);
      var output = columns == null && !read ? new JSONArray() : array(columns, "outputColumns");
      var options = new FunctionPackage.SourceGraphOptions(
          staticDslGraphs == null ? List.of() : staticDslGraphs, false, false);
      graph = output.isEmpty() && !read ? null : sourceAnalysis(output, result.get("joins"), options, columnLabels, classDefs);
    } catch (IllegalArgumentException invalid) {
      throw new OwnerRefusal("FUNCTION_EXPLANATION_SOURCE_INVALID", invalid.getMessage());
    }
    BusinessMeaning meaning;
    try {
      if (result.get("operations") == null || result.get("negativeEffect") == null)
        throw new IllegalArgumentException("operations and negativeEffect are required");
      meaning = ActionCodeExplanationValidator.businessMeaning(result);
      if (meaning == null) {
        meaning = new BusinessMeaning();
        meaning.setOperations(List.of());
        meaning.setNegativeEffect("");
      }
    } catch (IllegalArgumentException invalid) {
      throw new OwnerRefusal("FUNCTION_EXPLANATION_BUSINESS_MEANING_INVALID", invalid.getMessage());
    }
    if (Function.OPERATION_WRITE.equals(operation)) {
      JSONArray codeSegments = segments(files, result.get("segs"));
      validateWriteScope(codeSegments, classDefs);
      return new Accepted(codeSegments, meaning, graph);
    }
    return new Accepted(verifiedSegments(files, result.get("segs")), meaning, graph);
  }

  /**
   * Validates that every write segment in a write Function's explanation names existing object
   * classes from the domain schema and normalizes them to canonical schema spellings.
   * Rejects any missing or fabricated class name (fail-closed).
   */
  public static List<String> validateWriteScope(JSONArray segments, List<Map<String, Object>> classDefs) {
    if (segments == null || segments.isEmpty()) {
      throw new OwnerRefusal("FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID",
          "Write function explanation must include non-empty code segments");
    }
    Set<String> schemaClasses = schemaClassNames(classDefs);
    Set<String> writeClasses = new LinkedHashSet<>();
    validateWriteSegments(segments, "segs", classDefs == null ? List.of() : classDefs, schemaClasses, writeClasses);
    return List.copyOf(writeClasses);
  }

  private static void validateWriteSegments(
      JSONArray segments,
      String path,
      List<Map<String, Object>> classDefs,
      Set<String> schemaClasses,
      Set<String> writeClasses) {
    if (segments == null) return;
    for (int i = 0; i < segments.size(); i++) {
      String location = path + "[" + i + "]";
      JSONObject segment = segments.getJSONObject(i);
      if (segment == null) continue;
      String kind = segment.getString("kind");
      if (SINGLE_CLASS_WRITE_KINDS.contains(kind)) {
        String canonical = requireSchemaWriteClass(segment.get("class"), location + ".class", classDefs, schemaClasses);
        segment.put("class", canonical);
        writeClasses.add(canonical);
      } else if (EDGE_WRITE_KINDS.contains(kind)) {
        String source = requireSchemaWriteClass(segment.get("sourceClass"), location + ".sourceClass", classDefs, schemaClasses);
        String target = requireSchemaWriteClass(segment.get("targetClass"), location + ".targetClass", classDefs, schemaClasses);
        segment.put("sourceClass", source);
        segment.put("targetClass", target);
        writeClasses.add(source);
        writeClasses.add(target);
      } else if ("CALL_INTERFACE".equals(kind)) {
        requireActionContractText(segment, "interfaceKey", location + ".interfaceKey");
        requireActionContractText(segment, "actionKey", location + ".actionKey");
        if (segment.get("className") != null) {
          requireActionContractText(segment, "className", location + ".className");
        }
      }
      for (String key : List.of("children", "segs", "trySegs")) {
        if (segment.getJSONArray(key) != null) {
          validateWriteSegments(segment.getJSONArray(key), location + "." + key, classDefs, schemaClasses, writeClasses);
        }
      }
      for (String key : List.of("branchArms", "catchs")) {
        JSONArray arms = segment.getJSONArray(key);
        if (arms == null) continue;
        for (int j = 0; j < arms.size(); j++) {
          JSONObject arm = arms.getJSONObject(j);
          if (arm != null && arm.getJSONArray("segs") != null) {
            validateWriteSegments(arm.getJSONArray("segs"), location + "." + key + "[" + j + "].segs",
                classDefs, schemaClasses, writeClasses);
          }
        }
      }
    }
  }

  private static String requireSchemaWriteClass(
      Object raw, String path, List<Map<String, Object>> classDefs, Set<String> schemaClasses) {
    if (!(raw instanceof String text) || text.isBlank()) {
      throw new OwnerRefusal("FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID",
          path + ": write segment must declare an object class from the domain schema");
    }
    String normalized = DBSchemaUtil.normalizeClassName(text.strip(), classDefs);
    if (!schemaClasses.contains(normalized)) {
      throw new OwnerRefusal("FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID",
          path + ": unknown object class '" + text.strip() + "' in domain schema");
    }
    return normalized;
  }

  private static void requireActionContractText(JSONObject segment, String field, String path) {
    if (!(segment.get(field) instanceof String text) || text.isBlank()) {
      throw new OwnerRefusal("FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID",
          path + ": CALL_INTERFACE must declare interfaceKey, actionKey and optional className");
    }
  }

  private static Set<String> schemaClassNames(List<Map<String, Object>> classDefs) {
    Set<String> names = new LinkedHashSet<>();
    if (classDefs != null) {
      for (Map<String, Object> def : classDefs) {
        if (def != null && def.get("className") instanceof String name && !name.isBlank()) {
          names.add(name);
        }
      }
    }
    return names;
  }

  public static JSONArray verifiedSegments(List<FunctionFile> files, Object value) {
    try {
      return segments(files, value);
    } catch (IllegalArgumentException invalid) {
      return null;
    }
  }

  static JSONObject sourceAnalysis(JSONArray output, JSONObject labels, List<Map<String, Object>> classDefs) {
    return sourceAnalysis(output, null, FunctionPackage.SourceGraphOptions.EMPTY, labels, classDefs);
  }

  static JSONObject sourceAnalysis(JSONArray output, Object rawJoins, FunctionPackage.SourceGraphOptions options,
      JSONObject labels, List<Map<String, Object>> classDefs) {
    for (int i = 0; i < output.size(); i++) {
      String path = "outputColumns[" + i + "]";
      var column = object(output.get(i), path);
      text(column.get("key"), path + ".key");
      text(column.get("transform"), path + ".transform");
      var sources = array(column.get("sources"), path + ".sources");
      for (int j = 0; j < sources.size(); j++) {
        String sourcePath = path + ".sources[" + j + "]";
        var source = object(sources.get(j), sourcePath);
        for (String field : List.of("className", "attrName", "use"))
          text(source.get(field), sourcePath + "." + field);
      }
    }
    return FunctionPackage.toSourceAnalysis(output, rawJoins, options, labels, classDefs);
  }

  public static boolean ready(Function function) {
    return FunctionPackage.isExplanationReady(function);
  }

  public static void requireReady(Function function, List<Map<String, Object>> classDefs) {
    FunctionPackage.requireExplanationReady(function, null);
    try {
      var returns = function.getReturnDef();
      if (returns != null && returns.getSourceAnalysis() != null)
        FunctionPackage.validateSourcesExistInSchema(returns.getSourceAnalysis(), classDefs);
    } catch (IllegalArgumentException invalid) {
      throw new OwnerRefusal("FUNCTION_EXPLANATION_REQUIRED", invalid.getMessage());
    }
    if (Function.OPERATION_WRITE.equals(function.getOperation())) {
      validateWriteScope(function.getCodeSegments(), classDefs);
    }
  }

  static void requireOperation(String operation) {
    if (!Function.OPERATION_READ.equals(operation) && !Function.OPERATION_WRITE.equals(operation))
      throw new IllegalArgumentException("Expected OPERATION_READ or OPERATION_WRITE");
  }

  private static JSONArray segments(List<FunctionFile> files, Object value) {
    if (!(value instanceof List<?> values) || values.isEmpty())
      throw new IllegalArgumentException("segs: expected a non-empty array");
    var segments = JSON.parseArray(JSON.toJSONString(values));
    var lines = new HashMap<String, Integer>();
    files.forEach(file -> lines.put(file.getPath(), FunctionPackage.countLines(file.getContent())));
    validateSegments(segments, "segs", null, lines);
    return segments;
  }

  private static void validateSegments(JSONArray segments, String path, String parentFile, Map<String, Integer> lines) {
    for (int i = 0; i < segments.size(); i++) {
      String location = path + "[" + i + "]";
      var segment = object(segments.get(i), location);
      String file = text(segment.getOrDefault("file", parentFile), location + ".file");
      if (!lines.containsKey(file))
        throw new IllegalArgumentException(location + ".file: unknown package file " + file);
      segment.put("file", file);
      if (!KINDS.contains(text(segment.get("kind"), location + ".kind")))
        throw new IllegalArgumentException(location + ".kind: unknown segment kind " + segment.get("kind"));
      text(segment.get("title"), location + ".title");

      var range = object(segment.get("codeRange"), location + ".codeRange");
      long start = line(range.get("start"), location + ".codeRange.start");
      long end = line(range.get("end"), location + ".codeRange.end");
      if (start < 1 || start > end || end > lines.get(file))
        throw new IllegalArgumentException(location + ".codeRange: expected 1 <= start <= end <= "
            + lines.get(file) + " for " + file);

      for (String key : List.of("children", "segs", "trySegs")) {
        if (segment.containsKey(key))
          validateSegments(array(segment.get(key), location + "." + key), location + "." + key, file, lines);
      }
      for (String key : List.of("branchArms", "catchs")) {
        if (!segment.containsKey(key)) continue;
        var arms = array(segment.get(key), location + "." + key);
        for (int j = 0; j < arms.size(); j++) {
          String armPath = location + "." + key + "[" + j + "]";
          var arm = object(arms.get(j), armPath);
          validateSegments(array(arm.get("segs"), armPath + ".segs"), armPath + ".segs", file, lines);
        }
      }
    }
  }

  private static JSONObject object(Object value, String path) {
    if (value instanceof JSONObject object) return object;
    throw new IllegalArgumentException(path + ": expected an object");
  }

  private static JSONArray array(Object value, String path) {
    if (value instanceof JSONArray array) return array;
    throw new IllegalArgumentException(path + ": expected an array");
  }

  private static String text(Object value, String path) {
    if (value instanceof String text && !text.isBlank()) return text;
    throw new IllegalArgumentException(path + ": expected non-empty text");
  }

  private static long line(Object value, String path) {
    if (value instanceof Integer || value instanceof Long) return ((Number) value).longValue();
    throw new IllegalArgumentException(path + ": expected an integer");
  }
}

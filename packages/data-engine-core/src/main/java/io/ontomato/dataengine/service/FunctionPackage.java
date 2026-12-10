package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Single owner of the unified Function file bundle shape, pure-DSL constant/detection,
 * canonical package hashing, and deterministic outputColumns -> QuerySubgraph conversion.
 */
public final class FunctionPackage {
  private static final Logger log = LoggerFactory.getLogger(FunctionPackage.class);
  private static final int MAX_VARYING_LOOP_FILTERS = 3;

  private FunctionPackage() {}

  public static final String ENTRY_PATH = "main.py";
  public static final String PURE_DSL_QUERY_PATH = "query.json";
  public static final String UPLOADS_DIR = "_uploads";
  public static final String UPLOADS_PREFIX = UPLOADS_DIR + "/";
  public static final Set<String> RESERVED_PATHS =
      Set.of("query_runtime.py", "parameters.json", "identity.json", "query-status.json");
  public static final int MAX_FILES = 64;
  public static final int MAX_TOTAL_BYTES = 1024 * 1024;

  /**
   * The single standard entrypoint constant used both when generating a pure-DSL function
   * from one DSL JSON file and when recognizing whether a function is pure DSL.
   */
  public static final String STANDARD_PURE_DSL_MAIN_PY =
      "# ontomato-python:2\n"
          + "import json\n"
          + "from pathlib import Path\n"
          + "from query_runtime import query\n\n"
          + "print(json.dumps({\"answer\": query(json.loads(Path(\"query.json\").read_text(encoding=\"utf-8\")))}, ensure_ascii=False))\n";

  public record DeterministicExplanation(
      JSONArray codeSegments,
      BusinessMeaning businessMeaning,
      JSONObject sourceAnalysis,
      String codeHash,
      int explanationVersion) {}

  public static String path(String name) {
    if (name == null || name.isBlank() || name.startsWith("/") || name.contains("\\") || name.contains(":"))
      throw new IllegalArgumentException("Expected a package-relative file path: " + name);
    for (int i = 0; i < name.length(); i++) {
      char c = name.charAt(i);
      if (c < 0x20 || c == 0x7f)
        throw new IllegalArgumentException("Control characters are not allowed in package path: " + name);
    }
    for (String part : name.split("/", -1))
      if (part.isEmpty() || part.equals(".") || part.equals(".."))
        throw new IllegalArgumentException("Expected a package-relative file path: " + name);
    if (RESERVED_PATHS.contains(name))
      throw new IllegalArgumentException("Reserved runtime filename is not allowed in package: " + name);
    if (UPLOADS_DIR.equals(name) || name.startsWith(UPLOADS_PREFIX))
      throw new IllegalArgumentException("Reserved upload directory is not allowed in package: " + name);
    return name;
  }

  /** Validate paths, uniqueness, non-null contents, size limits, and sort canonically by path. */
  public static List<FunctionFile> normalize(List<FunctionFile> input) {
    if (input == null || input.isEmpty())
      throw new IllegalArgumentException("Function.files must contain at least one file");
    if (input.size() > MAX_FILES)
      throw new IllegalArgumentException("Function.files exceeds maximum file count (" + MAX_FILES + ")");
    Set<String> seen = new HashSet<>();
    List<FunctionFile> normalized = new ArrayList<>(input.size());
    int totalBytes = 0;
    for (int i = 0; i < input.size(); i++) {
      FunctionFile item = input.get(i);
      if (item == null) throw new IllegalArgumentException("Function.files[" + i + "] must not be null");
      String cleanPath = path(item.getPath());
      if (!seen.add(cleanPath))
        throw new IllegalArgumentException("Duplicate file path in Function.files: " + cleanPath);
      if (item.getContent() == null)
        throw new IllegalArgumentException("Function.files[" + cleanPath + "].content must be a string");
      totalBytes += item.getContent().getBytes(StandardCharsets.UTF_8).length;
      if (totalBytes > MAX_TOTAL_BYTES)
        throw new IllegalArgumentException("Function.files exceeds maximum total size (" + MAX_TOTAL_BYTES + " bytes)");
      normalized.add(new FunctionFile(cleanPath, item.getContent()));
    }
    normalized.sort((a, b) -> Arrays.compareUnsigned(
        a.getPath().getBytes(StandardCharsets.UTF_8),
        b.getPath().getBytes(StandardCharsets.UTF_8)));
    return List.copyOf(normalized);
  }

  /**
   * Accept an authored file bundle. If a single parameterless DSL JSON file is submitted without main.py,
   * always normalize its filename to query.json and inject STANDARD_PURE_DSL_MAIN_PY as main.py.
   */
  public static List<FunctionFile> accept(List<FunctionFile> input, List<Parameter> parameters, String lang) {
    List<FunctionFile> normalized = normalize(input);
    boolean hasParameters = parameters != null && !parameters.isEmpty();
    if (normalized.size() == 1 && !ENTRY_PATH.equals(normalized.get(0).getPath())) {
      FunctionFile only = normalized.get(0);
      if (hasParameters)
        throw new IllegalArgumentException("Function with parameters must provide an explicit main.py entrypoint");
      if (!only.getPath().endsWith(".json"))
        throw new IllegalArgumentException("Function.files must include main.py (or a single DSL .json file)");
      parseSingleDslObject(only.getContent());
      return fromDsl(only.getContent());
    }
    FunctionFile entry = findFile(normalized, ENTRY_PATH);
    if (entry == null)
      throw new IllegalArgumentException("Function.files must include " + ENTRY_PATH);
    PythonProgramProtocol.requireSupported(entry.getContent(), lang);
    return normalized;
  }

  public static List<FunctionFile> fromDsl(String dslJson) {
    parseSingleDslObject(dslJson);
    return normalize(List.of(
        new FunctionFile(ENTRY_PATH, STANDARD_PURE_DSL_MAIN_PY),
        new FunctionFile(PURE_DSL_QUERY_PATH, dslJson)));
  }

  public static List<FunctionFile> fromDsl(JSONObject dsl) {
    if (dsl == null || dsl.isEmpty())
      throw new IllegalArgumentException("DSL must be a single non-empty JSON object");
    return fromDsl(dsl.toJSONString(Feature.WriteMapNullValue));
  }

  public static JSONObject parseSingleDslObject(String dslJson) {
    if (dslJson == null || dslJson.isBlank())
      throw new IllegalArgumentException("DSL query file must contain a single non-empty JSON object");
    Object parsed;
    try {
      parsed = JSON.parse(dslJson);
    } catch (Exception error) {
      throw new IllegalArgumentException("Invalid DSL JSON: " + error.getMessage());
    }
    if (!(parsed instanceof JSONObject dsl) || dsl.isEmpty())
      throw new IllegalArgumentException("DSL must be a single non-empty JSON object, not an array");
    JSONObject answer = dsl.getJSONObject("answer");
    JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
    if (steps == null || steps.isEmpty())
      throw new IllegalArgumentException("DSL object must contain a non-empty answer.steps array");
    return dsl;
  }

  /**
   * True iff this bundle has no parameters, contains exactly main.py (equal to STANDARD_PURE_DSL_MAIN_PY)
   * and query.json, and query.json parses as a single valid DSL object.
   */
  public static boolean isPureDsl(List<FunctionFile> files, List<Parameter> parameters) {
    if (parameters != null && !parameters.isEmpty()) return false;
    if (files == null || files.size() != 2) return false;
    FunctionFile main = findFile(files, ENTRY_PATH);
    FunctionFile query = findFile(files, PURE_DSL_QUERY_PATH);
    if (main == null || query == null) return false;
    if (!STANDARD_PURE_DSL_MAIN_PY.equals(main.getContent())) return false;
    try {
      parseSingleDslObject(query.getContent());
      return true;
    } catch (IllegalArgumentException ignored) {
      return false;
    }
  }

  public static JSONObject pureDslQuery(List<FunctionFile> files, List<Parameter> parameters) {
    if (!isPureDsl(files, parameters))
      throw new IllegalArgumentException("Function is not a pure DSL package");
    return parseSingleDslObject(findFile(files, PURE_DSL_QUERY_PATH).getContent());
  }

  public static FunctionFile findFile(List<FunctionFile> files, String path) {
    if (files == null || path == null) return null;
    for (FunctionFile file : files)
      if (file != null && path.equals(file.getPath())) return file;
    return null;
  }

  public static String entryContent(List<FunctionFile> files) {
    FunctionFile entry = findFile(files, ENTRY_PATH);
    return entry == null ? null : entry.getContent();
  }

  public static String hash(List<FunctionFile> files) {
    List<FunctionFile> canonical = normalize(files);
    JSONArray payload = new JSONArray(canonical.size());
    for (FunctionFile file : canonical)
      payload.add(JSONObject.of("path", file.getPath(), "content", file.getContent()));
    return OntologyQueryService.digest(payload);
  }

  public static List<FunctionFile> parseFilesInput(Object raw) {
    if (raw == null) return null;
    if (!(raw instanceof List<?> list))
      throw new IllegalArgumentException("Function.files: expected an array of {path, content} file objects");
    List<FunctionFile> files = new ArrayList<>(list.size());
    for (int i = 0; i < list.size(); i++) {
      if (!(list.get(i) instanceof Map<?, ?> item))
        throw new IllegalArgumentException("Function.files[" + i + "]: expected an object with path and content");
      Object p = item.get("path"), c = item.get("content");
      if (!(p instanceof String pathText))
        throw new IllegalArgumentException("Function.files[" + i + "].path: expected a string");
      if (!(c instanceof String contentText))
        throw new IllegalArgumentException("Function.files[" + i + "].content: expected a string");
      for (Object key : item.keySet())
        if (!"path".equals(key) && !"content".equals(key))
          throw new IllegalArgumentException("Function.files[" + i + "]: unexpected property " + key);
      files.add(new FunctionFile(pathText, contentText));
    }
    return files;
  }

  public record SourceGraphOptions(
      List<JSONObject> sourceDslGraphs,
      boolean enforceExecutedSources,
      boolean allowQueryIndex) {
    public static final SourceGraphOptions EMPTY = new SourceGraphOptions(List.of(), false, false);
  }

  private record FieldRef(String className, String attrName) {}

  private record ResolvedFilter(List<String> targetIds, String label, String expression) {}

  private static final class MergedQuerySlot {
    final String queryId;
    final Map<String, String> classNodeByKey = new LinkedHashMap<>();
    final Map<String, String> fieldNodeByKey = new LinkedHashMap<>();
    final Map<String, List<String>> classNodeIdsByClass = new LinkedHashMap<>();
    final Map<FieldRef, LinkedHashSet<String>> classNodeIdsByField = new LinkedHashMap<>();
    final Set<FieldRef> queriedFields = new LinkedHashSet<>();
    final List<String> allClassNodeIds = new ArrayList<>();
    final Map<ResolvedFilter, Integer> filterCounts = new LinkedHashMap<>();
    int executionCount;

    MergedQuerySlot(String queryId) {
      this.queryId = queryId;
    }
  }

  /**
   * Convert validated explainer outputColumns into a single-source ontomato.query-subgraph.v1 graph.
   * Every class and attribute is checked against the domain schema; transform text is stored on
   * the output column's upstream operation node so no second output_columns store is needed.
   */
  public static JSONObject toSourceAnalysis(
      JSONArray outputColumns,
      JSONObject columnLabels,
      List<Map<String, Object>> classDefs) {
    return toSourceAnalysis(outputColumns, null, SourceGraphOptions.EMPTY, columnLabels, classDefs);
  }

  /**
   * Single graph builder shared by one-shot Python retrieval and saved Function/MetricView explanation:
   * (1) deterministically merges executed/static DSL classes, fields, ontology relations and filters
   *     (never merging internal DSL operations or output nodes, deduplicating loop-repeated DSLs by structure);
   * (2) attaches strictly validated outputColumns (preserving exact permission semantics);
   * (3) validates optional Python joins and appends display-only kind="join" edges, logging and dropping invalid items.
   */
  public static JSONObject toSourceAnalysis(
      JSONArray outputColumns,
      Object rawJoins,
      SourceGraphOptions options,
      JSONObject columnLabels,
      List<Map<String, Object>> classDefs) {
    if (outputColumns == null || outputColumns.isEmpty())
      throw new IllegalArgumentException("outputColumns: expected a non-empty array of output column declarations");
    SourceGraphOptions opts = options == null ? SourceGraphOptions.EMPTY : options;
    List<JSONObject> sourceDslGraphs = opts.sourceDslGraphs() == null ? List.of() : opts.sourceDslGraphs();

    Map<String, JSONObject> schema = schemaMap(classDefs);
    JSONArray queries = new JSONArray();
    JSONArray nodes = new JSONArray();
    JSONArray edges = new JSONArray();
    JSONArray filters = new JSONArray();
    int[] seq = {0};

    Map<String, MergedQuerySlot> slotsBySignature = new LinkedHashMap<>();
    List<MergedQuerySlot> mergedSlots = new ArrayList<>();
    Map<Integer, MergedQuerySlot> origIndexToSlot = new HashMap<>();
    Map<String, String> nodeQueryId = new HashMap<>();
    Map<String, List<String>> classNodeIdsByClass = new LinkedHashMap<>();
    Map<FieldRef, String> fieldNodeByClassAttr = new LinkedHashMap<>();
    Set<FieldRef> globalQueriedFields = new LinkedHashSet<>();

    for (int origIdx = 0; origIdx < sourceDslGraphs.size(); origIdx++) {
      JSONObject dslGraph = sourceDslGraphs.get(origIdx);
      if (dslGraph == null) continue;

      JSONArray dslNodes = dslGraph.getJSONArray("nodes");
      JSONArray dslEdges = dslGraph.getJSONArray("edges");
      JSONArray dslQueries = dslGraph.getJSONArray("queries");
      JSONArray dslFilters = dslGraph.getJSONArray("filters");

      Map<String, JSONObject> dslNodesById = new LinkedHashMap<>();
      if (dslNodes != null) {
        for (Object item : dslNodes) {
          JSONObject n = JSONObject.from(item);
          dslNodesById.put(n.getString("id"), n);
        }
      }
      Map<String, List<JSONObject>> dslIncoming = new HashMap<>();
      Map<String, String> dslOwnerByFieldId = new HashMap<>();
      if (dslEdges != null) {
        for (Object item : dslEdges) {
          JSONObject e = JSONObject.from(item);
          dslIncoming.computeIfAbsent(e.getString("target"), ignored -> new ArrayList<>()).add(e);
          if ("contains".equals(e.getString("kind"))) {
            dslOwnerByFieldId.put(e.getString("target"), e.getString("source"));
          }
        }
      }

      String signature = dslStructuralSignature(dslNodesById, dslEdges, dslOwnerByFieldId);
      MergedQuerySlot slot = slotsBySignature.get(signature);
      if (slot == null) {
        int slotNum = mergedSlots.size() + 1;
        String queryId = "q-" + slotNum;
        String queryLabel = "Query " + slotNum;
        if (dslQueries != null && !dslQueries.isEmpty()) {
          String rawLabel = dslQueries.getJSONObject(0).getString("label");
          if (rawLabel != null && !rawLabel.isBlank()) queryLabel = rawLabel.strip();
        }
        queries.add(JSONObject.of("id", queryId, "label", queryLabel));
        slot = new MergedQuerySlot(queryId);
        Map<String, String> origToMerged = new HashMap<>();

        if (dslNodes != null) {
          for (Object item : dslNodes) {
            JSONObject n = JSONObject.from(item);
            if (!"class".equals(n.getString("kind"))) continue;
            String origId = n.getString("id");
            String className = n.getString("className");
            String variable = n.getString("variable");
            String mergedId = "node-" + (++seq[0]);
            nodes.add(JSONObject.of(
                "id", mergedId,
                "kind", "class",
                "label", n.getString("label"),
                "queryId", queryId,
                "className", className,
                "variable", variable));
            origToMerged.put(origId, mergedId);
            nodeQueryId.put(mergedId, queryId);
            slot.classNodeByKey.put(className + "\0" + variable, mergedId);
            slot.classNodeIdsByClass.computeIfAbsent(className, ignored -> new ArrayList<>()).add(mergedId);
            slot.allClassNodeIds.add(mergedId);
            classNodeIdsByClass.computeIfAbsent(className, ignored -> new ArrayList<>()).add(mergedId);
          }
        }

        if (dslEdges != null) {
          for (Object item : dslEdges) {
            JSONObject e = JSONObject.from(item);
            if (!"contains".equals(e.getString("kind"))) continue;
            String origOwnerId = e.getString("source");
            String origFieldId = e.getString("target");
            String mergedOwnerId = origToMerged.get(origOwnerId);
            JSONObject origOwner = dslNodesById.get(origOwnerId);
            JSONObject origField = dslNodesById.get(origFieldId);
            if (mergedOwnerId == null || origOwner == null || origField == null) continue;
            String className = origOwner.getString("className");
            String variable = origOwner.getString("variable");
            String attrName = origField.getString("attrName");
            String mergedFieldId = "node-" + (++seq[0]);
            nodes.add(JSONObject.of(
                "id", mergedFieldId,
                "kind", "field",
                "label", origField.getString("label"),
                "attrName", attrName));
            edges.add(JSONObject.of(
                "id", "edge-" + (++seq[0]),
                "kind", "contains",
                "source", mergedOwnerId,
                "target", mergedFieldId));
            origToMerged.put(origFieldId, mergedFieldId);
            slot.fieldNodeByKey.put(className + "\0" + variable + "\0" + attrName, mergedFieldId);
            FieldRef ref = new FieldRef(className, attrName);
            slot.queriedFields.add(ref);
            slot.classNodeIdsByField.computeIfAbsent(ref, ignored -> new LinkedHashSet<>()).add(mergedOwnerId);
            globalQueriedFields.add(ref);
            fieldNodeByClassAttr.putIfAbsent(ref, mergedFieldId);
          }
          for (Object item : dslEdges) {
            JSONObject e = JSONObject.from(item);
            if (!"relation".equals(e.getString("kind"))) continue;
            String mergedFrom = origToMerged.get(e.getString("source"));
            String mergedTo = origToMerged.get(e.getString("target"));
            if (mergedFrom == null || mergedTo == null) continue;
            JSONObject hops = e.getJSONObject("hops");
            edges.add(JSONObject.of(
                "id", "edge-" + (++seq[0]),
                "kind", "relation",
                "source", mergedFrom,
                "target", mergedTo,
                "label", e.getString("label"),
                "name", e.getString("name"),
                "relationType", e.getString("relationType"),
                "direction", e.getString("direction"),
                "hops", JSONObject.of("min", hops.getIntValue("min"), "max", hops.getInteger("max"))));
          }
        }

        slotsBySignature.put(signature, slot);
        mergedSlots.add(slot);
      }

      origIndexToSlot.put(origIdx, slot);
      slot.executionCount++;

      if (dslFilters != null) {
        Set<ResolvedFilter> seenInExecution = new LinkedHashSet<>();
        for (Object item : dslFilters) {
          JSONObject filter = JSONObject.from(item);
          String filterLabel = filter.getString("label");
          String filterExpr = filter.getString("expression");
          List<String> rawTargets = filter.getList("targetIds", String.class);
          if (filterLabel == null || filterLabel.isBlank()
              || filterExpr == null || filterExpr.isBlank()
              || rawTargets == null || rawTargets.isEmpty()) continue;
          LinkedHashSet<String> resolvedTargets = new LinkedHashSet<>();
          for (String rawTarget : rawTargets) {
            resolveFilterTarget(rawTarget, dslNodesById, dslIncoming, dslOwnerByFieldId, slot, resolvedTargets);
          }
          if (resolvedTargets.isEmpty()) resolvedTargets.addAll(slot.allClassNodeIds);
          if (resolvedTargets.isEmpty()) continue;
          ResolvedFilter resolved = new ResolvedFilter(List.copyOf(resolvedTargets), filterLabel, filterExpr);
          if (seenInExecution.add(resolved)) {
            slot.filterCounts.merge(resolved, 1, Integer::sum);
          }
        }
      }
    }

    for (MergedQuerySlot slot : mergedSlots) {
      if (slot.executionCount <= 1) {
        for (ResolvedFilter rf : slot.filterCounts.keySet()) {
          filters.add(JSONObject.of(
              "id", "filter-" + (++seq[0]),
              "queryId", slot.queryId,
              "targetIds", new JSONArray(rf.targetIds()),
              "label", rf.label(),
              "expression", rf.expression()));
        }
      } else {
        List<ResolvedFilter> common = new ArrayList<>();
        List<ResolvedFilter> varying = new ArrayList<>();
        for (var entry : slot.filterCounts.entrySet()) {
          if (entry.getValue() >= slot.executionCount) common.add(entry.getKey());
          else varying.add(entry.getKey());
        }
        for (ResolvedFilter rf : common) {
          filters.add(JSONObject.of(
              "id", "filter-" + (++seq[0]),
              "queryId", slot.queryId,
              "targetIds", new JSONArray(rf.targetIds()),
              "label", rf.label(),
              "expression", rf.expression()));
        }
        if (varying.size() <= MAX_VARYING_LOOP_FILTERS) {
          for (ResolvedFilter rf : varying) {
            filters.add(JSONObject.of(
                "id", "filter-" + (++seq[0]),
                "queryId", slot.queryId,
                "targetIds", new JSONArray(rf.targetIds()),
                "label", rf.label(),
                "expression", rf.expression()));
          }
        } else {
          ResolvedFilter first = varying.get(0);
          LinkedHashSet<String> allTargets = new LinkedHashSet<>();
          for (ResolvedFilter rf : varying) allTargets.addAll(rf.targetIds());
          filters.add(JSONObject.of(
              "id", "filter-" + (++seq[0]),
              "queryId", slot.queryId,
              "targetIds", new JSONArray(new ArrayList<>(allTargets)),
              "label", first.label() + " (×" + varying.size() + ")",
              "expression", first.expression()));
        }
      }
    }

    boolean[] fallbackQueryAdded = {false};
    int[] fallbackClassCount = {0};
    Set<String> outputKeys = new LinkedHashSet<>();

    for (int i = 0; i < outputColumns.size(); i++) {
      Object raw = outputColumns.get(i);
      if (!(raw instanceof Map<?, ?>))
        throw new IllegalArgumentException("outputColumns[" + i + "]: expected an object");
      JSONObject col = JSONObject.from(raw);
      String key = col.getString("key");
      if (key == null || key.isBlank())
        throw new IllegalArgumentException("outputColumns[" + i + "].key: expected a non-empty column key");
      if (!outputKeys.add(key))
        throw new IllegalArgumentException("outputColumns[" + i + "].key: duplicate output key '" + key + "'");
      String transform = col.getString("transform");
      if (transform == null || transform.isBlank())
        throw new IllegalArgumentException("outputColumns[" + i + "].transform: expected a non-empty transform description");
      transform = transform.strip();

      String label = columnLabels != null && columnLabels.getString(key) != null && !columnLabels.getString(key).isBlank()
          ? columnLabels.getString(key).strip()
          : (col.getString("label") != null && !col.getString("label").isBlank() ? col.getString("label").strip() : key);

      JSONArray sources = col.getJSONArray("sources");
      if (sources == null) sources = new JSONArray();

      record ValidSource(String fieldNodeId, String use) {}
      List<ValidSource> validSources = new ArrayList<>();
      Set<String> distinctUses = new LinkedHashSet<>();
      Set<String> dedupSourceKeys = new HashSet<>();

      for (int j = 0; j < sources.size(); j++) {
        Object sRaw = sources.get(j);
        if (!(sRaw instanceof Map<?, ?>))
          throw new IllegalArgumentException("outputColumns[" + i + "].sources[" + j + "]: expected an object");
        JSONObject src = JSONObject.from(sRaw);
        String className = src.getString("className");
        String attrName = src.getString("attrName");
        String use = src.getString("use");
        if (className == null || className.isBlank())
          throw new IllegalArgumentException("outputColumns[" + i + "].sources[" + j + "].className: required");
        if (attrName == null || attrName.isBlank())
          throw new IllegalArgumentException("outputColumns[" + i + "].sources[" + j + "].attrName: required");
        if (use == null || !Set.of("detail", "group", "aggregate").contains(use.toLowerCase(Locale.ROOT)))
          throw new IllegalArgumentException("outputColumns[" + i + "].sources[" + j + "].use: expected detail, group, or aggregate");
        String normalizedUse = use.toLowerCase(Locale.ROOT);
        JSONObject classDef = requireSchemaClass(schema, className, "outputColumns[" + i + "].sources[" + j + "]");
        String attrLabel = requireSchemaAttr(classDef, className, attrName, "outputColumns[" + i + "].sources[" + j + "]");

        if (!dedupSourceKeys.add(className + "\0" + attrName + "\0" + normalizedUse)) continue;

        FieldRef ref = new FieldRef(className, attrName);
        String fieldNodeId = fieldNodeByClassAttr.get(ref);
        if (fieldNodeId == null) {
          List<String> existingClasses = classNodeIdsByClass.get(className);
          String classNodeId;
          if (existingClasses != null && !existingClasses.isEmpty()) {
            classNodeId = existingClasses.get(0);
          } else {
            if (!fallbackQueryAdded[0]) {
              queries.add(JSONObject.of("id", "python-explain", "label", "Function output sources"));
              fallbackQueryAdded[0] = true;
            }
            classNodeId = "node-" + (++seq[0]);
            String classLabel = showLabel(classDef.get("showName"), className);
            nodes.add(JSONObject.of("id", classNodeId, "kind", "class", "label", classLabel,
                "queryId", "python-explain", "className", className, "variable", "c" + (fallbackClassCount[0]++)));
            nodeQueryId.put(classNodeId, "python-explain");
            classNodeIdsByClass.computeIfAbsent(className, ignored -> new ArrayList<>()).add(classNodeId);
          }
          fieldNodeId = "node-" + (++seq[0]);
          nodes.add(JSONObject.of("id", fieldNodeId, "kind", "field", "label", attrLabel, "attrName", attrName));
          edges.add(JSONObject.of("id", "edge-" + (++seq[0]), "kind", "contains", "source", classNodeId, "target", fieldNodeId));
          fieldNodeByClassAttr.put(ref, fieldNodeId);
        }
        validSources.add(new ValidSource(fieldNodeId, normalizedUse));
        distinctUses.add(normalizedUse);
      }

      String opNodeId = "node-" + (++seq[0]);
      String opKind;
      if (validSources.isEmpty()) {
        opKind = "constant";
      } else if (distinctUses.size() == 1) {
        String singleUse = distinctUses.iterator().next();
        opKind = switch (singleUse) {
          case "aggregate" -> "aggregate";
          case "group" -> "group";
          default -> "calculate";
        };
      } else {
        opKind = "calculate";
      }
      nodes.add(JSONObject.of("id", opNodeId, "kind", "operation", "label", transform,
          "queryId", null, "operation", opKind, "expression", transform));

      if (distinctUses.size() == 1) {
        String role = "group".equals(distinctUses.iterator().next()) ? "group" : "value";
        for (ValidSource src : validSources)
          edges.add(JSONObject.of("id", "edge-" + (++seq[0]), "kind", "dependency",
              "source", src.fieldNodeId(), "target", opNodeId, "role", role, "label", ""));
      } else if (distinctUses.size() > 1) {
        for (ValidSource src : validSources) {
          if ("aggregate".equals(src.use())) {
            String aggId = "node-" + (++seq[0]);
            nodes.add(JSONObject.of("id", aggId, "kind", "operation", "label", "aggregate",
                "queryId", null, "operation", "aggregate", "expression", "aggregate"));
            edges.add(JSONObject.of("id", "edge-" + (++seq[0]), "kind", "dependency",
                "source", src.fieldNodeId(), "target", aggId, "role", "value", "label", ""));
            edges.add(JSONObject.of("id", "edge-" + (++seq[0]), "kind", "dependency",
                "source", aggId, "target", opNodeId, "role", "value", "label", ""));
          } else {
            String role = "group".equals(src.use()) ? "group" : "value";
            edges.add(JSONObject.of("id", "edge-" + (++seq[0]), "kind", "dependency",
                "source", src.fieldNodeId(), "target", opNodeId, "role", role, "label", ""));
          }
        }
      }

      String outNodeId = "node-" + (++seq[0]);
      nodes.add(JSONObject.of("id", outNodeId, "kind", "output", "label", label, "key", key));
      edges.add(JSONObject.of("id", "edge-" + (++seq[0]), "kind", "dependency",
          "source", opNodeId, "target", outNodeId, "role", "value", "label", ""));
    }

    if (queries.isEmpty()) {
      queries.add(JSONObject.of("id", "python-explain", "label", "Function output sources"));
    }

    appendValidatedJoins(
        rawJoins, opts, sourceDslGraphs.size(), schema, origIndexToSlot, mergedSlots,
        nodeQueryId, classNodeIdsByClass, globalQueriedFields, edges, seq);

    JSONObject graph = JSONObject.of("schema", "ontomato.query-subgraph.v1",
        "queries", queries, "nodes", nodes, "edges", edges, "filters", filters);
    return QuerySubgraphContract.validate(graph);
  }

  private static String dslStructuralSignature(
      Map<String, JSONObject> nodesById,
      JSONArray dslEdges,
      Map<String, String> ownerByFieldId) {
    List<String> classes = new ArrayList<>();
    for (JSONObject n : nodesById.values()) {
      if ("class".equals(n.getString("kind"))) {
        classes.add(n.getString("className") + "\0" + n.getString("variable"));
      }
    }
    List<String> relations = new ArrayList<>();
    List<String> fields = new ArrayList<>();
    if (dslEdges != null) {
      for (Object item : dslEdges) {
        JSONObject e = JSONObject.from(item);
        String kind = e.getString("kind");
        if ("relation".equals(kind)) {
          JSONObject from = nodesById.get(e.getString("source"));
          JSONObject to = nodesById.get(e.getString("target"));
          JSONObject hops = e.getJSONObject("hops");
          if (from != null && to != null && hops != null) {
            relations.add(from.getString("className") + "\0" + from.getString("variable")
                + "->" + to.getString("className") + "\0" + to.getString("variable")
                + ":" + e.getString("name") + ":" + e.getString("direction")
                + ":" + hops.getIntValue("min") + ":" + hops.getInteger("max"));
          }
        } else if ("contains".equals(kind)) {
          JSONObject owner = nodesById.get(e.getString("source"));
          JSONObject field = nodesById.get(e.getString("target"));
          if (owner != null && field != null) {
            fields.add(owner.getString("className") + "\0" + owner.getString("variable")
                + "." + field.getString("attrName"));
          }
        }
      }
    }
    Collections.sort(relations);
    Collections.sort(fields);
    return String.join(",", classes) + "|" + String.join(",", relations) + "|" + String.join(",", fields);
  }

  private static void resolveFilterTarget(
      String origTargetId,
      Map<String, JSONObject> dslNodesById,
      Map<String, List<JSONObject>> dslIncoming,
      Map<String, String> dslOwnerByFieldId,
      MergedQuerySlot slot,
      LinkedHashSet<String> resolvedTargets) {
    JSONObject node = dslNodesById.get(origTargetId);
    if (node == null) return;
    String kind = node.getString("kind");
    if ("class".equals(kind)) {
      String merged = slot.classNodeByKey.get(node.getString("className") + "\0" + node.getString("variable"));
      if (merged != null) resolvedTargets.add(merged);
      return;
    }
    if ("field".equals(kind)) {
      String ownerId = dslOwnerByFieldId.get(origTargetId);
      JSONObject owner = ownerId == null ? null : dslNodesById.get(ownerId);
      if (owner != null) {
        String merged = slot.fieldNodeByKey.get(
            owner.getString("className") + "\0" + owner.getString("variable") + "\0" + node.getString("attrName"));
        if (merged != null) resolvedTargets.add(merged);
      }
      return;
    }
    // Remap filters targeting internal DSL operation/output nodes (e.g. HAVING) to upstream merged field nodes.
    Set<String> visited = new HashSet<>();
    List<String> queue = new ArrayList<>();
    queue.add(origTargetId);
    visited.add(origTargetId);
    for (int i = 0; i < queue.size(); i++) {
      String current = queue.get(i);
      for (JSONObject edge : dslIncoming.getOrDefault(current, List.of())) {
        if (!"dependency".equals(edge.getString("kind"))) continue;
        String upstreamId = edge.getString("source");
        if (!visited.add(upstreamId)) continue;
        JSONObject upstream = dslNodesById.get(upstreamId);
        if (upstream == null) continue;
        if ("field".equals(upstream.getString("kind"))) {
          String ownerId = dslOwnerByFieldId.get(upstreamId);
          JSONObject owner = ownerId == null ? null : dslNodesById.get(ownerId);
          if (owner != null) {
            String merged = slot.fieldNodeByKey.get(
                owner.getString("className") + "\0" + owner.getString("variable") + "\0" + upstream.getString("attrName"));
            if (merged != null) resolvedTargets.add(merged);
          }
        } else {
          queue.add(upstreamId);
        }
      }
    }
  }

  private static void appendValidatedJoins(
      Object rawJoins,
      SourceGraphOptions opts,
      int origQueryCount,
      Map<String, JSONObject> schema,
      Map<Integer, MergedQuerySlot> origIndexToSlot,
      List<MergedQuerySlot> mergedSlots,
      Map<String, String> nodeQueryId,
      Map<String, List<String>> classNodeIdsByClass,
      Set<FieldRef> globalQueriedFields,
      JSONArray edges,
      int[] seq) {
    if (rawJoins == null) return;
    if (!(rawJoins instanceof List<?> joinList)) {
      log.warn("Dropped Python sourceAnalysis joins: expected an array but got {}", rawJoins.getClass().getSimpleName());
      return;
    }
    Set<String> seenJoinKeys = new HashSet<>();
    for (int idx = 0; idx < joinList.size(); idx++) {
      Object rawItem = joinList.get(idx);
      if (!(rawItem instanceof Map<?, ?>)) {
        log.warn("Dropped Python sourceAnalysis join[{}]: expected an object ({})", idx, rawItem);
        continue;
      }
      JSONObject item = JSONObject.from(rawItem);
      Object rawLeft = item.get("left");
      Object rawRight = item.get("right");
      if (!(rawLeft instanceof Map<?, ?>) || !(rawRight instanceof Map<?, ?>)) {
        log.warn("Dropped Python sourceAnalysis join[{}]: left and right objects are required ({})", idx, item);
        continue;
      }
      JSONObject left = JSONObject.from(rawLeft);
      JSONObject right = JSONObject.from(rawRight);
      String leftClass = left.getString("className");
      String leftAttr = left.getString("attrName");
      String rightClass = right.getString("className");
      String rightAttr = right.getString("attrName");
      if (leftClass == null || leftClass.isBlank() || leftAttr == null || leftAttr.isBlank()
          || rightClass == null || rightClass.isBlank() || rightAttr == null || rightAttr.isBlank()) {
        log.warn("Dropped Python sourceAnalysis join[{}]: non-empty className and attrName required ({})", idx, item);
        continue;
      }
      leftClass = leftClass.strip();
      leftAttr = leftAttr.strip();
      rightClass = rightClass.strip();
      rightAttr = rightAttr.strip();

      Integer leftQueryIdx = null;
      Integer rightQueryIdx = null;
      if (opts.allowQueryIndex()) {
        try {
          leftQueryIdx = parseOptionalQueryIndex(left.get("queryIndex"), origQueryCount);
          rightQueryIdx = parseOptionalQueryIndex(right.get("queryIndex"), origQueryCount);
        } catch (IllegalArgumentException invalidIndex) {
          log.warn("Dropped Python sourceAnalysis join[{}]: {} ({})", idx, invalidIndex.getMessage(), item);
          continue;
        }
      }

      JSONObject leftClassDef = schema.get(leftClass);
      JSONObject rightClassDef = schema.get(rightClass);
      String leftAttrLabel = findEnabledAttrLabel(leftClassDef, leftAttr);
      String rightAttrLabel = findEnabledAttrLabel(rightClassDef, rightAttr);
      if (leftClassDef == null || leftAttrLabel == null || rightClassDef == null || rightAttrLabel == null) {
        log.warn("Dropped Python sourceAnalysis join[{}]: unknown class or disabled attribute ({}.{} = {}.{})",
            idx, leftClass, leftAttr, rightClass, rightAttr);
        continue;
      }

      FieldRef leftRef = new FieldRef(leftClass, leftAttr);
      FieldRef rightRef = new FieldRef(rightClass, rightAttr);
      List<String> leftCandidates = resolveJoinCandidates(
          leftRef, leftQueryIdx, opts.enforceExecutedSources(), origIndexToSlot, mergedSlots,
          classNodeIdsByClass, globalQueriedFields);
      List<String> rightCandidates = resolveJoinCandidates(
          rightRef, rightQueryIdx, opts.enforceExecutedSources(), origIndexToSlot, mergedSlots,
          classNodeIdsByClass, globalQueriedFields);
      if (leftCandidates.isEmpty() || rightCandidates.isEmpty()) {
        log.warn("Dropped Python sourceAnalysis join[{}]: endpoint not in {} sources ({}.{} [q={}] = {}.{} [q={}])",
            idx, opts.enforceExecutedSources() ? "executed" : "graph",
            leftClass, leftAttr, leftQueryIdx, rightClass, rightAttr, rightQueryIdx);
        continue;
      }

      String[] pair = selectJoinEndpoints(leftCandidates, rightCandidates, leftAttr, rightAttr, nodeQueryId);
      if (pair == null) {
        log.warn("Dropped Python sourceAnalysis join[{}]: trivial self-join on same node and attribute ({}.{})",
            idx, leftClass, leftAttr);
        continue;
      }

      String srcId = pair[0];
      String tgtId = pair[1];
      String leftKey = srcId + "\0" + leftAttr;
      String rightKey = tgtId + "\0" + rightAttr;
      String dedupKey = leftKey.compareTo(rightKey) <= 0 ? leftKey + "|" + rightKey : rightKey + "|" + leftKey;
      if (!seenJoinKeys.add(dedupKey)) {
        log.warn("Dropped Python sourceAnalysis join[{}]: duplicate join ({}.{} = {}.{})",
            idx, leftClass, leftAttr, rightClass, rightAttr);
        continue;
      }

      edges.add(JSONObject.of(
          "id", "edge-" + (++seq[0]),
          "kind", "join",
          "source", srcId,
          "target", tgtId,
          "sourceAttr", leftAttr,
          "targetAttr", rightAttr,
          "label", leftAttrLabel + " = " + rightAttrLabel));
    }
  }

  private static Integer parseOptionalQueryIndex(Object raw, int queryCount) {
    if (raw == null) return null;
    if (!(raw instanceof Integer || raw instanceof Long || raw instanceof Short || raw instanceof Byte))
      throw new IllegalArgumentException("queryIndex must be an integer");
    long value = ((Number) raw).longValue();
    if (value < 0 || value >= queryCount)
      throw new IllegalArgumentException("queryIndex out of range: " + value);
    return (int) value;
  }

  private static List<String> resolveJoinCandidates(
      FieldRef ref,
      Integer queryIdx,
      boolean enforceExecutedSources,
      Map<Integer, MergedQuerySlot> origIndexToSlot,
      List<MergedQuerySlot> mergedSlots,
      Map<String, List<String>> classNodeIdsByClass,
      Set<FieldRef> globalQueriedFields) {
    if (enforceExecutedSources) {
      if (queryIdx != null) {
        MergedQuerySlot slot = origIndexToSlot.get(queryIdx);
        if (slot == null || !slot.queriedFields.contains(ref)) return List.of();
        return new ArrayList<>(slot.classNodeIdsByField.getOrDefault(ref, new LinkedHashSet<>()));
      }
      if (!globalQueriedFields.contains(ref)) return List.of();
      LinkedHashSet<String> ids = new LinkedHashSet<>();
      for (MergedQuerySlot slot : mergedSlots) {
        ids.addAll(slot.classNodeIdsByField.getOrDefault(ref, new LinkedHashSet<>()));
      }
      return new ArrayList<>(ids);
    }
    List<String> existing = classNodeIdsByClass.get(ref.className());
    if (existing == null || existing.isEmpty()) return List.of();
    LinkedHashSet<String> byField = new LinkedHashSet<>();
    for (MergedQuerySlot slot : mergedSlots) {
      byField.addAll(slot.classNodeIdsByField.getOrDefault(ref, new LinkedHashSet<>()));
    }
    return byField.isEmpty() ? existing : new ArrayList<>(byField);
  }

  private static String[] selectJoinEndpoints(
      List<String> leftCandidates,
      List<String> rightCandidates,
      String leftAttr,
      String rightAttr,
      Map<String, String> nodeQueryId) {
    for (String src : leftCandidates) {
      for (String tgt : rightCandidates) {
        if (!Objects.equals(nodeQueryId.get(src), nodeQueryId.get(tgt))) return new String[] {src, tgt};
      }
    }
    for (String src : leftCandidates) {
      for (String tgt : rightCandidates) {
        if (!src.equals(tgt)) return new String[] {src, tgt};
      }
    }
    if (!leftAttr.equals(rightAttr)) {
      return new String[] {leftCandidates.get(0), rightCandidates.get(0)};
    }
    return null;
  }

  private static String findEnabledAttrLabel(JSONObject classDef, String attrName) {
    JSONArray attrs = classDef == null ? null : classDef.getJSONArray("attrs");
    if (attrs != null) {
      for (Object item : attrs) {
        JSONObject attr = JSONObject.from(item);
        if (attrName.equals(attr.getString("name")) && !Boolean.FALSE.equals(attr.getBoolean("enable")))
          return showLabel(attr.get("showName"), attrName);
      }
    }
    return null;
  }

  /** Validate that every class, field, and join attribute referenced in a QuerySubgraph exists and is enabled in classDefs. */
  public static void validateSourcesExistInSchema(JSONObject graph, List<Map<String, Object>> classDefs) {
    QuerySubgraphContract.validate(graph);
    Map<String, JSONObject> schema = schemaMap(classDefs);
    Map<String, JSONObject> nodes = new HashMap<>();
    for (Object item : graph.getJSONArray("nodes")) {
      JSONObject n = JSONObject.from(item);
      nodes.put(n.getString("id"), n);
      if ("class".equals(n.getString("kind"))) {
        String className = n.getString("className");
        requireSchemaClass(schema, className, "sourceAnalysis");
      }
    }
    for (Object item : graph.getJSONArray("edges")) {
      JSONObject e = JSONObject.from(item);
      String kind = e.getString("kind");
      if ("contains".equals(kind)) {
        JSONObject owner = nodes.get(e.getString("source"));
        JSONObject field = nodes.get(e.getString("target"));
        String className = owner.getString("className");
        String attrName = field.getString("attrName");
        requireSchemaAttr(schema.get(className), className, attrName, "sourceAnalysis");
      } else if ("join".equals(kind)) {
        JSONObject src = nodes.get(e.getString("source"));
        JSONObject tgt = nodes.get(e.getString("target"));
        String srcClass = src.getString("className");
        String tgtClass = tgt.getString("className");
        requireSchemaAttr(schema.get(srcClass), srcClass, e.getString("sourceAttr"), "sourceAnalysis");
        requireSchemaAttr(schema.get(tgtClass), tgtClass, e.getString("targetAttr"), "sourceAnalysis");
      }
    }
  }

  /** Apply columnLabels onto a QuerySubgraph's output nodes (if labels is non-null). */
  public static void applyLabels(JSONObject graph, JSONObject labels) {
    if (labels == null || labels.isEmpty()) return;
    Set<String> outputs = new LinkedHashSet<>(QuerySourceAnalysis.outputKeys(graph));
    Set<String> declared = labels.keySet();
    if (!outputs.equals(declared)) {
      Set<String> missing = new LinkedHashSet<>(outputs);
      missing.removeAll(declared);
      Set<String> extra = new LinkedHashSet<>(declared);
      extra.removeAll(outputs);
      throw new IllegalArgumentException("Column labels must match outputs; missing labels for "
          + missing + "; extra labels for " + extra);
    }
    for (Object item : graph.getJSONArray("nodes")) {
      JSONObject node = (JSONObject) item;
      if ("output".equals(node.getString("kind"))) {
        String label = labels.getString(node.getString("key"));
        if (label == null || label.isBlank())
          throw new IllegalArgumentException("Column labels must not be blank");
        node.put("label", label.strip());
      }
    }
  }

  public static JSONObject extractLabels(JSONObject graph) {
    JSONObject result = new JSONObject();
    if (graph == null || graph.getJSONArray("nodes") == null) return result;
    for (Object item : graph.getJSONArray("nodes")) {
      JSONObject node = JSONObject.from(item);
      if ("output".equals(node.getString("kind")))
        result.put(node.getString("key"), node.getString("label"));
    }
    return result;
  }

  public static List<String> sourceClasses(JSONObject graph) {
    if (graph == null || graph.getJSONArray("nodes") == null) return List.of();
    return graph.getJSONArray("nodes").stream().map(JSONObject::from)
        .filter(n -> "class".equals(n.getString("kind")))
        .map(n -> n.getString("className"))
        .distinct()
        .toList();
  }

  /**
   * Project single-source returnDef.sourceAnalysis into UI-friendly output column summaries
   * [{key, label, sources: [{className, attrName, use}], transform}].
   */
  public static JSONArray projectOutputColumns(JSONObject graph) {
    JSONArray rows = new JSONArray();
    if (graph == null) return rows;
    Map<String, Set<QueryPermissions.Source>> sourcesByKey = QueryPermissions.sources(graph);
    Map<String, JSONObject> nodes = new HashMap<>();
    Map<String, List<JSONObject>> incoming = new HashMap<>();
    for (Object item : graph.getJSONArray("nodes")) {
      JSONObject n = JSONObject.from(item);
      nodes.put(n.getString("id"), n);
    }
    for (Object item : graph.getJSONArray("edges")) {
      JSONObject e = JSONObject.from(item);
      incoming.computeIfAbsent(e.getString("target"), ignored -> new ArrayList<>()).add(e);
    }
    for (Object item : graph.getJSONArray("nodes")) {
      JSONObject node = JSONObject.from(item);
      if (!"output".equals(node.getString("kind"))) continue;
      String key = node.getString("key");
      String label = node.getString("label");
      String transform = "";
      List<JSONObject> deps = incoming.getOrDefault(node.getString("id"), List.of());
      for (JSONObject dep : deps) {
        if ("dependency".equals(dep.getString("kind"))) {
          JSONObject upstream = nodes.get(dep.getString("source"));
          if (upstream != null && "operation".equals(upstream.getString("kind"))) {
            String expr = upstream.getString("expression");
            transform = expr != null && !expr.isBlank() ? expr : Objects.toString(upstream.getString("label"), "");
          }
        }
      }
      JSONArray srcArray = new JSONArray();
      for (QueryPermissions.Source src : sourcesByKey.getOrDefault(key, Set.of())) {
        srcArray.add(JSONObject.of(
            "className", src.className(),
            "attrName", src.attrName(),
            "use", src.use().name().toLowerCase(Locale.ROOT)));
      }
      rows.add(JSONObject.of("key", key, "label", label, "sources", srcArray, "transform", transform));
    }
    return rows;
  }

  /** Deterministically explain a pure-DSL function without any LLM call. */
  public static DeterministicExplanation buildPureDslExplanation(
      List<FunctionFile> files,
      JSONObject columnLabels,
      List<Map<String, Object>> classDefs,
      String lang) {
    return buildPureDslExplanation(files, columnLabels, classDefs, null, lang);
  }

  /** Deterministically explain a pure-DSL function without any LLM call, resolving ontology relationship descriptions. */
  public static DeterministicExplanation buildPureDslExplanation(
      List<FunctionFile> files,
      JSONObject columnLabels,
      List<Map<String, Object>> classDefs,
      Map<String, ?> relationships,
      String lang) {
    JSONObject dsl = pureDslQuery(files, List.of());
    boolean zh = lang != null && lang.toLowerCase(Locale.ROOT).startsWith("zh");
    String title = zh ? "执行本体查询并返回结果" : "Execute ontology query and return results";
    String problem = dsl.getString("problem");
    String narrative = (problem != null && !problem.isBlank())
        ? problem.strip()
        : (zh ? "读取 query.json 中的本体查询定义并按当前调用人权限直接返回查询结果。"
            : "Read the ontology DSL query in query.json and return results under the caller's permissions.");
    return buildPlatformGeneratedExplanation(files, dsl, columnLabels, classDefs, relationships, title, narrative, lang);
  }

  /**
   * Deterministically build explanation and sourceAnalysis (strictly via QuerySourceAnalysis.fromDsl)
   * for pure-DSL and platform-generated functions (such as workflow pending / detail metrics).
   */
  public static DeterministicExplanation buildPlatformGeneratedExplanation(
      List<FunctionFile> files,
      JSONObject dsl,
      JSONObject columnLabels,
      List<Map<String, Object>> classDefs,
      String title,
      String narrative,
      String lang) {
    return buildPlatformGeneratedExplanation(files, dsl, columnLabels, classDefs, null, title, narrative, lang);
  }

  public static DeterministicExplanation buildPlatformGeneratedExplanation(
      List<FunctionFile> files,
      JSONObject dsl,
      JSONObject columnLabels,
      List<Map<String, Object>> classDefs,
      Map<String, ?> relationships,
      String title,
      String narrative,
      String lang) {
    List<FunctionFile> canonical = normalize(files);
    JSONObject graph = QuerySourceAnalysis.fromDsl(dsl, classDefs, relationships);
    if (columnLabels != null && !columnLabels.isEmpty()) applyLabels(graph, columnLabels);
    String mainContent = entryContent(canonical);
    int mainLines = Math.max(1, countLines(mainContent));
    JSONArray segs = JSONArray.of(JSONObject.of(
        "id", "s1",
        "file", ENTRY_PATH,
        "kind", "QUERY",
        "title", title,
        "narrative", narrative,
        "codeRange", JSONObject.of("start", 1, "end", mainLines)));
    FunctionFile queryFile = findFile(canonical, PURE_DSL_QUERY_PATH);
    if (queryFile != null) {
      int qLines = Math.max(1, countLines(queryFile.getContent()));
      boolean zh = lang != null && lang.toLowerCase(Locale.ROOT).startsWith("zh");
      segs.add(JSONObject.of(
          "id", "s2",
          "file", PURE_DSL_QUERY_PATH,
          "kind", "QUERY",
          "title", zh ? "本体查询定义" : "Ontology DSL definition",
          "narrative", narrative,
          "codeRange", JSONObject.of("start", 1, "end", qLines)));
    }
    BusinessMeaning meaning = new BusinessMeaning();
    meaning.setOperations(List.of());
    meaning.setNegativeEffect("");
    return new DeterministicExplanation(segs, meaning, graph, hash(canonical), Function.EXPLANATION_VERSION);
  }

  public enum ExplanationWrite {
    SAVED(true, null),
    SAVED_WITHOUT_SEGMENTS(true, "saved_without_segments"),
    PRESERVED(false, "preserved_previous"),
    SKIPPED(false, null);

    private final boolean saved;
    private final String segmentOutcome;

    ExplanationWrite(boolean saved, String segmentOutcome) {
      this.saved = saved;
      this.segmentOutcome = segmentOutcome;
    }

    public boolean saved() {
      return saved;
    }

    public JSONObject warning(String id) {
      return segmentOutcome == null ? null : JSONObject.of("id", id,
          "code", "FUNCTION_EXPLANATION_SEGMENTS_INVALID", "outcome", segmentOutcome);
    }
  }

  public static boolean keepExistingExplanation(Function current, String codeHash, JSONArray newSegments) {
    return newSegments == null && isExplanationReady(current) && codeHash.equals(current.getCodeHash());
  }

  public static boolean isExplanationReady(Function function) {
    return explanationGap(function) == null;
  }

  /** Why the function's explanation cannot be used for its current files, or null when it is ready. */
  public static String explanationGap(Function function) {
    if (function == null || function.getFiles() == null || function.getFiles().isEmpty())
      return "The function has no files";
    boolean write = Function.OPERATION_WRITE.equals(function.getOperation());
    if (write) {
      // Write functions derive their write scope from structured code segments, so segments are mandatory.
      if (function.getCodeSegments() == null || function.getCodeSegments().isEmpty())
        return "The explanation has no code segments";
    } else {
      // Earlier v2 read explanations stored validated empty business meaning as SQL NULL.
      if (function.getBusinessMeaning() == null
          && (function.getCodeSegments() == null || function.getCodeSegments().isEmpty()))
        return "The explanation has neither business meaning nor code segments";
    }
    if (!Integer.valueOf(Function.EXPLANATION_VERSION).equals(function.getExplanationVersion()))
      return "The explanation was made by an older explanation version";
    try {
      if (!Objects.equals(hash(function.getFiles()), function.getCodeHash()))
        return "The explanation belongs to other files";
    } catch (IllegalArgumentException invalid) {
      return invalid.getMessage();
    }
    boolean read = Function.OPERATION_READ.equals(function.getOperation());
    var returns = function.getReturnDef();
    var graph = returns == null ? null : returns.getSourceAnalysis();
    if (graph == null) return read ? "The explanation has no column lineage (sourceAnalysis)" : null;
    try {
      QuerySubgraphContract.validate(graph);
      if (read && QuerySourceAnalysis.outputKeys(graph).isEmpty())
        return "The explanation names no output columns";
    } catch (IllegalArgumentException invalid) {
      return "The explanation's column lineage is invalid: " + invalid.getMessage();
    }
    return null;
  }

  public static void requireExplanationReady(Function function, String message) {
    if (!isExplanationReady(function))
      throw new OwnerRefusal("FUNCTION_EXPLANATION_REQUIRED",
          message == null || message.isBlank()
              ? "Function has not been explained for its current files and cannot be published or executed."
              : message);
  }

  public static int countLines(String content) {
    if (content == null || content.isEmpty()) return 1;
    int lines = 1;
    int end = content.endsWith("\n") ? content.length() - 1 : content.length();
    for (int i = 0; i < end; i++) if (content.charAt(i) == '\n') lines++;
    return lines;
  }

  private static Map<String, JSONObject> schemaMap(List<Map<String, Object>> classDefs) {
    Map<String, JSONObject> schema = new HashMap<>();
    if (classDefs != null)
      for (Map<String, Object> def : classDefs) {
        Object name = def.get("className");
        if (name instanceof String text) schema.put(text, JSONObject.from(def));
      }
    return schema;
  }

  private static JSONObject requireSchemaClass(Map<String, JSONObject> schema, String className, String path) {
    JSONObject def = schema.get(className);
    if (def == null)
      throw new IllegalArgumentException(path + ": unknown object class '" + className + "'");
    return def;
  }

  private static String requireSchemaAttr(JSONObject classDef, String className, String attrName, String path) {
    JSONArray attrs = classDef == null ? null : classDef.getJSONArray("attrs");
    if (attrs != null) {
      for (Object item : attrs) {
        JSONObject attr = JSONObject.from(item);
        if (attrName.equals(attr.getString("name")) && !Boolean.FALSE.equals(attr.getBoolean("enable")))
          return showLabel(attr.get("showName"), attrName);
      }
    }
    throw new IllegalArgumentException(path + ": unknown or disabled attribute '" + className + "." + attrName + "'");
  }

  private static String showLabel(Object showName, String fallback) {
    if (showName instanceof String s && !s.isBlank()) return s;
    if (showName instanceof Map<?, ?> map) {
      for (Object v : map.values())
        if (v instanceof String s && !s.isBlank()) return s;
    }
    return fallback;
  }
}

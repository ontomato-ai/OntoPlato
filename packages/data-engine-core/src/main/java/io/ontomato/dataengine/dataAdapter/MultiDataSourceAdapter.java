package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.TimeZone;
import java.util.TreeMap;
import java.util.function.Consumer;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import lombok.extern.slf4j.Slf4j;

/**
 * One domain spread over several data sources, routed by ontology name.
 *
 * <p>This adapter touches no database itself. It does exactly two things: route each call to the
 * delegate adapter of the source that owns the named class or relationship, and reject a call that
 * cannot be routed uniquely. Because it is an ordinary {@link DataAdapter}, every caller above it is
 * unchanged, and a domain that is not configured with {@code multiDataSource} never reaches it.</p>
 *
 * <p><b>Each delegate sees only its own physical names.</b> A delegate is the ordinary adapter of its
 * source's type and knows nothing of other sources. The ontomap it is handed holds only the
 * relationships of its own source, keyed by their physical edge names, and every relationship name this
 * adapter forwards (in a DSL or a write) is translated the same way, so reads and writes of one
 * relationship always use one name inside its source. A relationship lives in the source of its
 * endpoint classes.</p>
 *
 * <p><b>What it deliberately does not do.</b> A graph query whose classes span sources is not a
 * supported construct here — the same kind of limitation as {@code timeseries} on an adapter that has
 * not implemented it — so it is rejected with a located {@link DslContractViolationException#Code#UNSUPPORTED_CONSTRUCT},
 * never silently answered with partial rows. Only the first step names classes (later steps aggregate
 * over the first step's result), so routing looks at the first step alone; the whole element is then
 * handed to that one source.</p>
 */
@Slf4j
public class MultiDataSourceAdapter extends SandboxDataAdapter {

	private final Map<String, Object> jsonRule;
	private final MultiDataSourceDefinition definition;
	private final DataSourceRouter router;
	private final DataAdapterRegistry registry;
	private final DelegatingAdapterFactory factory;
	/** Each source's view of {@link #jsonRule}, built on first use; the jsonRule is fixed for this instance. */
	private final Map<String, Map<String, Object>> sourceViews = new HashMap<>();

	public MultiDataSourceAdapter(DataAdapterRegistry registry, BusinessConfig businessConfig,
			DataRagConfig dataRagConfig, Map<String, Object> jsonRule) {
		this.jsonRule = jsonRule;
		this.definition = businessConfig.getMultiDataSource();
		if (this.definition == null) {
			throw new IllegalStateException(
					"The multi data adapter needs businessConfig.multiDataSource; an unset block means the domain is single-source");
		}
		MultiDataSourceValidator.validate(this.definition, registry);
		this.router = new DataSourceRouter(this.definition);
		this.registry = registry;
		this.factory = new DelegatingAdapterFactory(registry, dataRagConfig);
	}

	@Override
	public boolean supportsInterfaceReads() {
		if (jsonRule == null) return false;
		Set<String> interfaceSources = new HashSet<>();
		for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(jsonRule)) {
			for (Map<String, Object> implementation :
					OntologyInterfaceRegistry.implementations(jsonRule, Objects.toString(definition.get("name"), ""))) {
				String sourceId = router.sourceOfClass(Objects.toString(implementation.get("className"), ""));
				if (sourceId != null) interfaceSources.add(sourceId);
			}
		}
		return !interfaceSources.isEmpty() && interfaceSources.stream()
				.map(id -> definition.source(id))
				.filter(Objects::nonNull)
				.allMatch(source -> factory.create(source, viewFor(source.getId())).supportsInterfaceReads());
	}

	// ----------------------------------------------------------------------------------
	// Routing
	// ----------------------------------------------------------------------------------

	/**
	 * The one source a class name belongs to.
	 *
	 * <p>When a single source is configured, an unrouted name falls back to it: there is no ambiguity to
	 * resolve, and this keeps a one-source {@code multi} domain behaving exactly like that source alone.</p>
	 *
	 * @throws IllegalArgumentException when the class cannot be routed
	 */
	private String configSourceOfClass(String className) {
		String sourceId = resolveSourceOfClass(className);
		if (sourceId == null) {
			throw new IllegalArgumentException("The class `" + className
					+ "` is not routed to any data source in this domain's multi-source configuration");
		}
		return sourceId;
	}

	private String resolveSourceOfClass(String className) {
		String sourceId = router.sourceOfClass(className);
		if (sourceId == null && jsonRule != null
				&& OntologyInterfaceRegistry.isInterface(jsonRule, className)) {
			Set<String> implementationSources = new HashSet<>();
			for (Map<String, Object> implementation :
					OntologyInterfaceRegistry.implementations(jsonRule, className)) {
				String implementationSource = router.sourceOfClass(
						Objects.toString(implementation.get("className"), ""));
				if (implementationSource != null) implementationSources.add(implementationSource);
			}
			if (implementationSources.size() > 1) {
				throw new IllegalArgumentException("Interface implementations span data sources: " + className);
			}
			sourceId = implementationSources.stream().findFirst().orElse(null);
		}
		return sourceId != null ? sourceId : singleConfiguredSource();
	}

	private String singleConfiguredSource() {
		List<DataSourceEntry> businessSources = definition.getDataSources().stream()
				.filter(source -> !source.isBuiltin())
				.toList();
		return businessSources.size() == 1 ? businessSources.get(0).getId() : null;
	}

	/** The source both ends of an edge live in. @throws IllegalArgumentException when they differ */
	private String sourceOfEdge(String relationName, String sourceClassName, String targetClassName) {
		String from = configSourceOfClass(sourceClassName);
		String to = configSourceOfClass(targetClassName);
		if (!from.equals(to)) {
			throw new IllegalArgumentException("The relationship `" + relationName + "` spans data sources (`"
					+ sourceClassName + "` is in `" + from + "`, `" + targetClassName + "` is in `" + to + "`)");
		}
		return from;
	}

	@SuppressWarnings("unchecked")
	private static Map<String, Object> relationshipRule(Map<String, Object> jsonRule) {
		return (Map<String, Object>) jsonRule.get("relationship_rule");
	}

	/** The source a relationship lives in, found from its endpoint classes in the ontomap. */
	@SuppressWarnings("unchecked")
	private String sourceOfRelationship(String relationName) {
		if (jsonRule == null) {
			throw new IllegalStateException("Routing the relationship `" + relationName
					+ "` needs the domain's ontomap, and this multi data adapter was built without one");
		}
		Map<String, Object> relationshipDef = (Map<String, Object>) relationshipRule(jsonRule).get(relationName);
		if (relationshipDef == null) {
			throw new IllegalArgumentException("The relationship `" + relationName + "` is not defined in the ontomap");
		}
		return sourceOfEdge(relationName, (String) relationshipDef.get("fromclass"), (String) relationshipDef.get("toclass"));
	}

	/**
	 * One source's view of the ontomap: the same object, except that {@code relationship_rule} holds only
	 * the relationships whose two ends live in this source, keyed by their physical edge names. Without a
	 * jsonRule there is nothing to view, and the delegate gets none either.
	 */
	@SuppressWarnings("unchecked")
	private Map<String, Object> viewFor(String sourceId) {
		if (jsonRule == null) {
			return null;
		}
		return sourceViews.computeIfAbsent(sourceId, id -> {
			JSONObject relationships = new JSONObject();
			relationshipRule(jsonRule).forEach((name, value) -> {
				Map<String, Object> relationshipDef = (Map<String, Object>) value;
				if (id.equals(resolveSourceOfClass((String) relationshipDef.get("fromclass")))
						&& id.equals(resolveSourceOfClass((String) relationshipDef.get("toclass")))) {
					relationships.put(executionEdgeName(name), relationshipDef);
				}
			});
			JSONObject view = new JSONObject(jsonRule);
			view.put("relationship_rule", relationships);
			view.put("classDef", filteredClasses(id));
			view.put("interfaceImplementations", filteredInterfaceImplementations(id));
			return view;
		});
	}

	@SuppressWarnings("unchecked")
	private List<Map<String, Object>> filteredClasses(String sourceId) {
		if (!(jsonRule.get("classDef") instanceof List<?> classes)) return List.of();
		return classes.stream()
				.filter(Map.class::isInstance)
				.map(value -> (Map<String, Object>) value)
				.filter(definition -> sourceId.equals(resolveSourceOfClass(
						Objects.toString(definition.get("className"), ""))))
				.toList();
	}

	@SuppressWarnings("unchecked")
	private List<Map<String, Object>> filteredInterfaceImplementations(String sourceId) {
		if (!(jsonRule.get(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS) instanceof List<?> implementations)) {
			return List.of();
		}
		return implementations.stream()
				.filter(Map.class::isInstance)
				.map(value -> (Map<String, Object>) value)
				.filter(implementation -> sourceId.equals(resolveSourceOfClass(
						Objects.toString(implementation.get("className"), ""))))
				.toList();
	}

	private DataAdapter delegate(String sourceId) {
		var adapter = factory.create(definition.source(sourceId), viewFor(sourceId));
		return sandboxTarget == null ? adapter : adapter.forSandbox(sandboxTarget);
	}

	private DataAdapter delegateOfClass(String className) {
		return delegate(configSourceOfClass(className));
	}

	private static String classNameOf(Map<String, Object> classDef) {
		return (String) classDef.get("className");
	}

	/**
	 * The single source a DSL element resolves to.
	 *
	 * <p>Only the first step's objects are examined: every adapter ignores a later step's class (it
	 * aggregates over the first step's result), so those classes never name a table and must not drive
	 * routing.</p>
	 *
	 * @throws DslContractViolationException when the element names no routed class, or spans sources
	 */
	private String singleSourceOf(JSONObject element, String path) {
		JSONObject answer = element.getJSONObject("answer");
		JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
		if (steps == null || steps.isEmpty()) {
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					path + ".steps", "the DSL has no step to route");
		}
		JSONObject step0 = steps.getJSONObject(0);
		JSONObject graph = step0.getJSONObject("graph");
		JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");

		Map<String, String> sourceToClass = new TreeMap<>();
		List<String> unrouted = new ArrayList<>();
		if (patterns != null) {
			for (int p = 0; p < patterns.size(); p++) {
				JSONArray objects = patterns.getJSONObject(p).getJSONArray("objects");
				if (objects == null) {
					continue;
				}
				for (int o = 0; o < objects.size(); o++) {
					String className = objects.getJSONObject(o).getString("class");
					String sourceId = resolveSourceOfClass(className);
					if (sourceId == null) {
						unrouted.add(className);
					} else {
						sourceToClass.putIfAbsent(sourceId, className);
					}
				}
			}
		}

		String objectPath = path + ".steps[0].patterns[].objects[].class";
		if (!unrouted.isEmpty()) {
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT, objectPath,
					"these classes are not routed to any data source: " + String.join(", ", unrouted));
		}
		if (sourceToClass.isEmpty()) {
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT, objectPath,
					"the first step names no object class, so this query cannot be routed");
		}
		if (sourceToClass.size() > 1) {
			StringBuilder detail = new StringBuilder("a graph query may not span data sources: ");
			sourceToClass.forEach((sourceId, className) -> detail.append("`").append(className)
					.append("` is in `").append(sourceId).append("`; "));
			throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT, objectPath,
					detail.toString().trim());
		}
		return sourceToClass.keySet().iterator().next();
	}

	/**
	 * Apply one write operation to every writable source.
	 *
	 * <p>There is no cross-source transaction, so this is best-effort: every source is attempted, and a
	 * partial failure is reported afterwards rather than hiding the sources that did succeed.</p>
	 */
	private void fanOut(String operation, Consumer<DataAdapter> action) {
		List<String> failures = new ArrayList<>();
		for (DataSourceEntry source : definition.getDataSources()) {
			if (source.isReadOnly()) {
				log.info("Skipping read-only data source {} for {}", source.getId(), operation);
				continue;
			}
			try {
				action.accept(delegate(source.getId()));
			} catch (Exception e) {
				failures.add(source.getId() + ": " + e.getMessage());
				log.warn("{} failed on data source {}: {}", operation, source.getId(), e.getMessage());
			}
		}
		if (!failures.isEmpty()) {
			throw new IllegalStateException(operation + " partially failed (there is no cross-source transaction): "
					+ String.join("; ", failures));
		}
	}

	// ----------------------------------------------------------------------------------
	// DataAdapter
	// ----------------------------------------------------------------------------------

	@Override
	public Connection openConnection() throws SQLException {
		throw new UnsupportedDataAdapterOperationException("multi", "openConnection");
	}

	/** Each source is tested on its own through its type's connection test; the multi type has no connection. */
	@Override
	public JSONObject testConnection() {
		throw new UnsupportedDataAdapterOperationException("multi", "testConnection");
	}

	/**
	 * {@code false}: pass a time condition through verbatim here.
	 *
	 * <p>Each delegate re-applies the time formatting inside its own query path using its own flag, so a
	 * no-op at this level lets every source keep its own convention without a second rewrite. The flag is a
	 * per-domain scalar today, which cannot describe a domain whose sources disagree — this is the value
	 * that is safe for all of them at once.</p>
	 */
	@Override
	public boolean timeConditionsAsEpochMillis() {
		return false;
	}

	@Override
	public TimeZone timeConditionZone() {
		return null;
	}

	@Override
	public boolean resultsDependOnCaller() {
		return definition.getDataSources().stream()
				.anyMatch(source -> delegate(source.getId()).resultsDependOnCaller());
	}

	@Override
	public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls)
			throws Exception {
		return executeDsl(queryJson, sessionId, mode, generatedMqls, (AdapterQueryContext) null);
	}

	@Override
	public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls,
			DataAdapterExecutionContext context) throws Exception {
		return executeDsl(queryJson, sessionId, mode, generatedMqls,
				context == null ? null : AdapterQueryContext.forRouterContext(context));
	}

	String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls,
			AdapterQueryContext queryContext) throws Exception {
		JSONArray elements = JSON.parseArray(queryJson);
		JSONArray merged = new JSONArray();
		for (int i = 0; i < elements.size(); i++) {
			JSONObject element = elements.getJSONObject(i);
			String sourceId = singleSourceOf(element, "[" + i + "]");
			AdapterQueryContext leafContext = queryContext == null
					? null
					: queryContext.withAdapterType(definition.source(sourceId).getAdapterType());
			String result = DslAdapterExecution.execute(delegate(sourceId),
					JSONArray.of(withPhysicalEdgeNames(element)).toJSONString(Feature.WriteMapNullValue),
					sessionId, mode, generatedMqls, leafContext);
			if (result != null && !result.isBlank()) {
				merged.addAll(JSON.parseArray(result));
			}
		}
		// Projection columns stay observable even when their value is null; the permission mask
		// compares the complete row shape with the DSL output.
		return merged.toJSONString(Feature.WriteMapNullValue);
	}

	@Override
	public String getSampleDataFileName(String sampleDataDirName, String className) {
		return delegateOfClass(className).getSampleDataFileName(sampleDataDirName, className);
	}

	@Override
	public String querySampleDataByClassName(String className, List<String> attrs) {
		return delegateOfClass(className).querySampleDataByClassName(className, attrs);
	}

	@Override
	public Optional<ClassNameRejection> rejectClassName(String className) {
		return delegateOfClass(className).rejectClassName(className);
	}

	/**
	 * <p>A primary key belongs to a class, but this signature carries only the attribute name, so there is
	 * no source to pick: only the source-independent check (it must not be blank) is applied here.</p>
	 */
	@Override
	public void validatePrimaryKeyName(String attrName) throws Exception {
		if (attrName == null || attrName.isBlank()) {
			throw new IllegalArgumentException("A primary key attribute name must not be blank");
		}
	}

    @Override public void validateSandboxClasses(String namespace,List<Map<String,Object>> classes) {
      var groups=classes.stream().collect(java.util.stream.Collectors.groupingBy(cls->configSourceOfClass(classNameOf(cls))));
      groups.forEach((source,definitions)->delegate(source).validateSandboxClasses(namespace,definitions));
    }
    @Override public void createRecordedNamespaces(String namespace,List<String> classes,java.util.function.Consumer<JSONObject> save) {
      classes.stream().map(this::configSourceOfClass).distinct().forEach(source->
        delegate(source).createRecordedNamespaces(namespace,classes,resource->{resource.put("sourceId",source);save.accept(resource);}));
    }
    @Override public JSONObject createRecordedClass(String namespace,Map<String,Object> definition) {
      String source=configSourceOfClass(classNameOf(definition));
      var resource=delegate(source).createRecordedClass(namespace,definition);resource.put("sourceId",source);return resource;
    }
    @Override
    public JSONObject sandboxClassArtifact(String namespace, String name) {
      String source = configSourceOfClass(name);
      var artifact = delegate(source).sandboxClassArtifact(namespace, name);
      artifact.put("sourceId", source);
      return artifact;
    }

    @Override
    public boolean supportsSandboxRelationship(String name) {
      var relation = OntologyRelation.of(name, relationshipRule(jsonRule).get(name), name);
      return configSourceOfClass(relation.fromClass()).equals(configSourceOfClass(relation.toClass()));
    }

    @Override
    public boolean requiresSandboxEdgeResource(OntologyRelation relation) {
      if (!supportsSandboxRelationship(relation.name())) return false;
      return delegate(sourceOfRelationship(relation.name())).requiresSandboxEdgeResource(relation);
    }

    @Override
    public JSONObject sandboxEdgeArtifact(String name) {
      String source = sourceOfRelationship(name);
      var artifact = delegate(source).sandboxEdgeArtifact(name);
      if (artifact != null) artifact.put("sourceId", source);
      return artifact;
    }

    private String executionEdgeName(String name) {
      return sandboxTarget == null ? router.physicalEdgeName(name) : name;
    }

    @Override public void dropRecordedResource(JSONObject resource) {
      delegate(resource.getString("sourceId")).dropRecordedResource(resource);
    }

    private java.util.List<DataAdapter> sandboxSources(java.util.List<String> classes) {
      return classes.stream().map(this::configSourceOfClass).distinct().map(this::delegate).toList();
    }
    @Override
    public SandboxCapability probeSandboxPermission(String deployTag) {
      var details = new JSONObject();
      var outcome = SandboxCapability.unsupported();
      for (var source : definition.getDataSources()) {
        var capability = source.isReadOnly()
            ? SandboxCapability.unsupported("This data source is configured as read-only.")
            : delegate(source.getId()).probeSandboxPermission(deployTag);
        details.put(source.getId(), capability.json());
        if ("failed".equals(capability.status()) || !outcome.supported() && capability.supported()) {
          outcome = capability;
        }
      }
      return outcome.withDetails(details);
    }

    @Override
    public List<JSONObject> listSandboxArtifacts(String deploymentPrefix) {
      return definition.getDataSources().stream().filter(source -> !source.isReadOnly()).flatMap(source ->
          delegate(source.getId()).listSandboxArtifacts(deploymentPrefix).stream().peek(artifact ->
              artifact.put("sourceId", source.getId()))).toList();
    }

    @Override public boolean supportsSandbox() {
      return definition.getDataSources().stream()
          .anyMatch(source -> !source.isReadOnly() && delegate(source.getId()).supportsSandbox());
    }
    @Override public boolean supportsSandbox(java.util.List<String> classes) {
      return classes.stream().map(this::configSourceOfClass).distinct()
          .allMatch(sourceId -> !definition.source(sourceId).isReadOnly() && delegate(sourceId).supportsSandbox());
    }
    @Override public void createNamespace(String namespace, java.util.List<String> classes) {
      sandboxSources(classes).forEach(adapter -> adapter.createNamespace(namespace));
    }
    @Override public void dropNamespace(String namespace, java.util.List<String> classes) {
      sandboxSources(classes).forEach(adapter -> adapter.dropNamespace(namespace));
    }

	@Override
	public void createNamespace(String namespace) {
		fanOut("createNamespace", adapter -> adapter.createNamespace(namespace));
	}

	@Override
	public void truncateNamespace(String namespace) {
		fanOut("truncateNamespace", adapter -> adapter.truncateNamespace(namespace));
	}

	@Override
	public void dropNamespace(String namespace) {
		fanOut("dropNamespace", adapter -> adapter.dropNamespace(namespace));
	}

	@Override
	public void createClass(String namespace, Map<String, Object> classDef) {
		delegateOfClass(classNameOf(classDef)).createClass(namespace, classDef);
	}

	@Override
	public void createEdgeType(String namespace, String edgeName) {
		delegate(sourceOfRelationship(edgeName)).createEdgeType(namespace, executionEdgeName(edgeName));
	}

	@Override
	public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception {
		delegateOfClass(classNameOf(classDef)).insertObjects(namespace, classDef, objs);
	}

	@Override
	public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where)
			throws Exception {
		delegateOfClass(classNameOf(classDef)).updateObjects(namespace, classDef, setValues, where);
	}

	@Override
	public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception {
		delegateOfClass(classNameOf(classDef)).deleteObjects(namespace, classDef, where);
	}

	@Override
	public void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		delegate(sourceOfEdge(relationName, sourceClassName, targetClassName)).createEdge(namespace,
				executionEdgeName(relationName), sourceClassName, sourceObjId, targetClassName, targetObjId);
	}

	@Override
	public void deleteEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		delegate(sourceOfEdge(relationName, sourceClassName, targetClassName)).deleteEdge(namespace,
				executionEdgeName(relationName), sourceClassName, sourceObjId, targetClassName, targetObjId);
	}

	@Override
	public SchemaMaterializationResult materialize(Map<String, Object> rule,
			List<String> classNames, List<String> relationshipNames) {
		Map<String, Object> effectiveRule = rule == null ? jsonRule : rule;
		Map<String, List<String>> classesBySource = new LinkedHashMap<>();
		Map<String, List<String>> relationshipsBySource = new LinkedHashMap<>();
		if (classNames != null) {
			for (String className : classNames) {
				classesBySource.computeIfAbsent(configSourceOfClass(className), ignored -> new ArrayList<>())
						.add(className);
			}
		}
		if (relationshipNames != null) {
			for (String relationship : relationshipNames) {
				OntologyRelation relation = OntologyRelation.of(relationship,
						relationshipRule(effectiveRule).get(relationship),
						"relationship_rule[" + relationship + "]");
				String source = sourceOfEdge(relationship, relation.fromClass(), relation.toClass());
				relationshipsBySource.computeIfAbsent(source, ignored -> new ArrayList<>())
						.add(executionEdgeName(relationship));
			}
		}
		LinkedHashSet<String> sources = new LinkedHashSet<>(classesBySource.keySet());
		sources.addAll(relationshipsBySource.keySet());
		MergedMaterialization merged = new MergedMaterialization();
		for (String source : sources) {
			SchemaMaterializationResult result = delegate(source).materialize(sourceView(effectiveRule, source),
					classesBySource.getOrDefault(source, List.of()),
					relationshipsBySource.getOrDefault(source, List.of()));
			merged.add(result);
		}
		return merged.result("multi");
	}

	@Override
	public SchemaMigration.Result migrate(Map<String, Object> rule,
			List<SchemaMigration.Operation> operations) {
		if (operations == null || operations.isEmpty()) {
			return new SchemaMigration.Result("multi", List.of());
		}
		Map<String, Object> effectiveRule = rule == null ? jsonRule : rule;
		Map<String, List<SchemaMigration.Operation>> bySource = new LinkedHashMap<>();
		for (SchemaMigration.Operation operation : operations) {
			bySource.computeIfAbsent(configSourceOfClass(operation.className()), ignored -> new ArrayList<>())
					.add(operation);
		}
		List<SchemaMigration.Applied> applied = new ArrayList<>();
		for (var entry : bySource.entrySet()) {
			applied.addAll(delegate(entry.getKey())
					.migrate(sourceView(effectiveRule, entry.getKey()), entry.getValue()).applied());
		}
		return new SchemaMigration.Result("multi", applied);
	}

	@Override
	public DataBatchResult batchUpsertObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> objects) {
		return delegateOfClass(classNameOf(classDef)).batchUpsertObjects(namespace, classDef, objects);
	}

	@Override
	public DataBatchResult batchDeleteObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> keys) {
		return delegateOfClass(classNameOf(classDef)).batchDeleteObjects(namespace, classDef, keys);
	}

	@Override
	public DataBatchResult batchUpsertRelations(String namespace, Map<String, Object> rule,
			List<DataRelationEdge> edges) {
		return batchRelations(namespace, rule, edges, true);
	}

	@Override
	public DataBatchResult batchDeleteRelations(String namespace, Map<String, Object> rule,
			List<DataRelationEdge> edges) {
		return batchRelations(namespace, rule, edges, false);
	}

	private DataBatchResult batchRelations(String namespace, Map<String, Object> rule,
			List<DataRelationEdge> edges, boolean upsert) {
		List<DataRelationEdge> requested = edges == null ? List.of() : edges;
		String operation = upsert ? "upsert-relations" : "delete-relations";
		if (requested.isEmpty()) {
			return new DataBatchResult("multi", operation, 0, 0);
		}
		Map<String, Object> effectiveRule = rule == null ? jsonRule : rule;
		Map<String, List<DataRelationEdge>> bySource = new LinkedHashMap<>();
		for (DataRelationEdge edge : requested) {
			OntologyRelation relation = OntologyRelation.of(edge.relationName(),
					relationshipRule(effectiveRule).get(edge.relationName()),
					"relationship_rule[" + edge.relationName() + "]");
			String source = sourceOfEdge(edge.relationName(), relation.fromClass(), relation.toClass());
			bySource.computeIfAbsent(source, ignored -> new ArrayList<>()).add(new DataRelationEdge(
					executionEdgeName(edge.relationName()), edge.sourceClassName(), edge.sourceId(),
					edge.targetClassName(), edge.targetId()));
		}
		long affected = 0;
		for (var entry : bySource.entrySet()) {
			Map<String, Object> view = sourceView(effectiveRule, entry.getKey());
			DataBatchResult result = upsert
					? delegate(entry.getKey()).batchUpsertRelations(namespace, view, entry.getValue())
					: delegate(entry.getKey()).batchDeleteRelations(namespace, view, entry.getValue());
			affected += result.affected();
		}
		return new DataBatchResult("multi", operation, requested.size(), affected);
	}

	@SuppressWarnings("unchecked")
	private Map<String, Object> sourceView(Map<String, Object> rule, String sourceId) {
		JSONObject relationships = new JSONObject();
		relationshipRule(rule).forEach((name, value) -> {
			Map<String, Object> relationshipDef = (Map<String, Object>) value;
			if (sourceId.equals(resolveSourceOfClass((String) relationshipDef.get("fromclass")))
					&& sourceId.equals(resolveSourceOfClass((String) relationshipDef.get("toclass")))) {
				relationships.put(executionEdgeName(name), relationshipDef);
			}
		});
		JSONObject view = new JSONObject(rule);
		view.put("relationship_rule", relationships);
		if (rule.get("classDef") instanceof List<?> rawClasses) {
			view.put("classDef", rawClasses.stream().filter(Map.class::isInstance).map(Map.class::cast)
					.filter(definition -> sourceId.equals(resolveSourceOfClass(
							Objects.toString(definition.get("className"), "")))).toList());
		}
		if (rule.get(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS) instanceof List<?> rawImpls) {
			view.put(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS,
					rawImpls.stream().filter(Map.class::isInstance).map(Map.class::cast)
							.filter(implementation -> sourceId.equals(resolveSourceOfClass(
									Objects.toString(implementation.get("className"), "")))).toList());
		}
		return view;
	}

	private static final class MergedMaterialization {
		private final List<String> createdTables = new ArrayList<>();
		private final List<String> existingTables = new ArrayList<>();
		private final List<SchemaMaterializationResult.ColumnAddition> addedColumns = new ArrayList<>();
		private final List<String> createdRelationships = new ArrayList<>();
		private final List<String> existingRelationships = new ArrayList<>();

		void add(SchemaMaterializationResult result) {
			createdTables.addAll(result.createdTables());
			existingTables.addAll(result.existingTables());
			addedColumns.addAll(result.addedColumns());
			createdRelationships.addAll(result.createdRelationshipTables());
			existingRelationships.addAll(result.existingRelationshipTables());
		}

		SchemaMaterializationResult result(String adapterType) {
			return new SchemaMaterializationResult(adapterType, createdTables, existingTables, addedColumns,
					createdRelationships, existingRelationships);
		}
	}

	@Override
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId,
			VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig) throws Exception {
		return delegate(singleSourceOf(dsl, "query")).query(withPhysicalEdgeNames(dsl), sandboxId, domainId,
				vectorResourceDao, dataRagConfig);
	}

	@Override
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId,
			VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig, UserDataPermission permission) throws Exception {
		return delegate(singleSourceOf(dsl, "query")).query(withPhysicalEdgeNames(dsl), sandboxId, domainId,
				vectorResourceDao, dataRagConfig, permission);
	}

	/**
	 * Replace every relationship type with its physical edge name, on a copy.
	 *
	 * <p>The delegate's ontomap is keyed by physical names, and a graph source traverses the name the DSL
	 * carries, so the DSL has to carry the same names. The element is copied, so the caller's object is
	 * never mutated; a relationship without a configured physical name keeps its own.</p>
	 */
	private JSONObject withPhysicalEdgeNames(JSONObject element) {
		JSONObject copy = JSON.parseObject(element.toJSONString());
		JSONObject answer = copy.getJSONObject("answer");
		JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
		if (steps == null) {
			return copy;
		}
		for (int s = 0; s < steps.size(); s++) {
			JSONObject graph = steps.getJSONObject(s) == null ? null : steps.getJSONObject(s).getJSONObject("graph");
			JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
			if (patterns == null) {
				continue;
			}
			for (int p = 0; p < patterns.size(); p++) {
				JSONArray relationships = patterns.getJSONObject(p) == null ? null
						: patterns.getJSONObject(p).getJSONArray("relationship");
				if (relationships == null) {
					continue;
				}
				for (int r = 0; r < relationships.size(); r++) {
					JSONArray types = relationships.getJSONObject(r) == null ? null
							: relationships.getJSONObject(r).getJSONArray("type");
					if (types == null) {
						continue;
					}
					for (int t = 0; t < types.size(); t++) {
						types.set(t, executionEdgeName(types.getString(t)));
					}
				}
			}
		}
		return copy;
	}

	@Override
	public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception {
		String className = classNameOf(classDef);
		if (sandboxTarget != null) {
			className = sandboxTarget.classTables().keySet().stream()
				.filter(name -> sandboxClassName(sandboxTarget.namespace(), name).equals(classNameOf(classDef)))
				.findFirst().orElseThrow();
		}
		return delegateOfClass(className).queryVectorAttr(classDef, attrName, objectId);
	}

	/**
	 * <p>A blank class name yields the bare platform prefix, which is what a prefix scan over sandbox vector
	 * tables needs; a named class routes to its source so the table name stays aligned with that source's
	 * own naming.</p>
	 */
	@Override
	public String sandboxClassName(String sandboxId, String className) {
		if (className == null || className.isBlank()) {
			return sandboxId == null ? "" : sandboxId;
		}
		return delegateOfClass(className).sandboxClassName(sandboxId, className);
	}

	/**
	 * <p>Carries no class name, so no source can be picked. Every non-M3 adapter returns the id unchanged,
	 * which is what this does; an adapter that prefixes ids per source cannot be honoured through this
	 * signature (its own overload carrying the class name would be needed).</p>
	 */
	@Override
	public String sandboxObjectId(String namespace, String className, String objectId) {
		return delegateOfClass(className).sandboxObjectId(namespace, objectId);
	}

	@Override
	public String sandboxObjectId(String sandboxId, String objectId) {
		return objectId;
	}

	/**
	 * Report the ontomap shapes this routing cannot honour: a class with no source, a relationship whose
	 * two ends land in different sources, and two relationships of one source sharing a physical edge name
	 * (the source's view of the ontomap could not hold both).
	 */
	@Override
	@SuppressWarnings("unchecked")
	public List<ConfigurationProblem> validateOntoMap(Map<String, Object> jsonRule) {
		List<ConfigurationProblem> problems = new ArrayList<>();
		for (Map<String, Object> classDef : (List<Map<String, Object>>) jsonRule.get("classDef")) {
			String className = classNameOf(classDef);
			if (resolveSourceOfClass(className) == null) {
				problems.add(new ConfigurationProblem("classDef[" + className + "]",
						"the class `" + className + "` is not routed to any data source"));
			}
		}
		for (Map<String, Object> interfaceDef : OntologyInterfaceRegistry.definitions(jsonRule)) {
			String interfaceName = Objects.toString(interfaceDef.get("name"), "");
			var implementations = OntologyInterfaceRegistry.implementations(jsonRule, interfaceName);
			if (implementations.isEmpty()) continue;
			Set<String> sources = new HashSet<>();
			for (Map<String, Object> implementation : implementations) {
				String className = Objects.toString(implementation.get("className"), "");
				String sourceId = router.sourceOfClass(className);
				if (sourceId == null) sourceId = singleConfiguredSource();
				if (sourceId != null) sources.add(sourceId);
			}
			if (sources.size() > 1) {
				problems.add(new ConfigurationProblem("interfaceDefs[" + interfaceName + "]",
						"the implementations of Interface `" + interfaceName + "` span data sources "
								+ sources + ", and cross-source Interface reads are not supported"));
				continue;
			}
			if (sources.isEmpty()) continue;
			String sourceId = sources.iterator().next();
			DataSourceEntry source = definition.source(sourceId);
			if (source != null && !registry.provider(source.getAdapterType()).supportsInterfaceReads()) {
				problems.add(new ConfigurationProblem("interfaceDefs[" + interfaceName + "]",
						"the adapter `" + source.getAdapterType() + "` for source `" + sourceId
								+ "` does not support Interface reads for `" + interfaceName + "`"));
			}
		}
		Map<String, Set<String>> physicalNamesBySource = new HashMap<>();
		relationshipRule(jsonRule).forEach((name, value) -> {
			Map<String, Object> relationshipDef = (Map<String, Object>) value;
			String fromClass = (String) relationshipDef.get("fromclass");
			String toClass = (String) relationshipDef.get("toclass");
			String from = resolveSourceOfClass(fromClass);
			String to = resolveSourceOfClass(toClass);
			String path = "relationship_rule[" + name + "]";
			if (from == null || to == null) {
				return; // the unrouted end class is already reported above
			}
			if (!from.equals(to)) {
				problems.add(new ConfigurationProblem(path, "the relationship `" + name + "` crosses data sources (`"
						+ fromClass + "` is in `" + from + "`, `" + toClass + "` is in `" + to
						+ "`), and a cross-source graph query is not supported"));
			} else if (!physicalNamesBySource.computeIfAbsent(from, id -> new HashSet<>()).add(router.physicalEdgeName(name))) {
				problems.add(new ConfigurationProblem(path, "the relationship `" + name + "` uses the physical edge name `"
						+ router.physicalEdgeName(name) + "`, which another relationship in `" + from + "` already uses"));
			}
		});
		return problems;
	}
}

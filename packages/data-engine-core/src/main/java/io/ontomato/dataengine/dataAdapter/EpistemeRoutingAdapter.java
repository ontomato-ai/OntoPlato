package io.ontomato.dataengine.dataAdapter;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.episteme.EpistemeSchema;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.TimeZone;
import java.util.function.Consumer;

/**
 * Layers Episteme's internal PostgreSQL schema routing over a domain's business {@link DataAdapter}.
 *
 * <p>Classes owned by Episteme ({@link EpistemeSchema#TABLES} plus schema-proposal classes recorded in
 * {@link BusinessConfig.EpistemeStorage#getManagedClasses()}) route to the platform PostgreSQL schema
 * for this domain. Every other class — including newly created business types — and every sandbox
 * probe/lifecycle operation delegates directly to the domain's own business adapter, leaving single-
 * and multi-source business configurations intact.</p>
 */
public class EpistemeRoutingAdapter extends SandboxDataAdapter {

	private final DataAdapterRegistry registry;
	private final BusinessConfig businessConfig;
	private final DataRagConfig dataRagConfig;
	private final JdbcProps platformDatabase;
	private final Map<String, Object> jsonRule;
	private final BusinessConfig.EpistemeStorage episteme;

	private DataAdapter businessAdapter;
	private DataAdapter epistemeAdapter;

	@Override
	public boolean supportsInterfaceReads() {
		return businessAdapter().supportsInterfaceReads();
	}

	public EpistemeRoutingAdapter(DataAdapterRegistry registry, BusinessConfig businessConfig,
			DataRagConfig dataRagConfig, JdbcProps platformDatabase, Map<String, Object> jsonRule) {
		this.registry = Objects.requireNonNull(registry, "registry is required");
		this.businessConfig = Objects.requireNonNull(businessConfig, "businessConfig is required");
		this.dataRagConfig = dataRagConfig;
		this.platformDatabase = Objects.requireNonNull(platformDatabase,
				"Platform PostgreSQL configuration is required for Episteme storage");
		this.jsonRule = jsonRule;
		this.episteme = Objects.requireNonNull(businessConfig.getEpisteme(),
				"Episteme storage configuration is required");
	}

	private boolean isEpistemeClass(String className) {
		return EpistemeSchema.isManagedClass(episteme, className);
	}

	private DataAdapter businessAdapter() {
		if (businessAdapter == null) {
			businessAdapter = registry.provider(businessConfig.getDataAdapter())
					.create(businessConfig, dataRagConfig, filteredView(jsonRule, false));
		}
		return sandboxTarget == null ? businessAdapter : businessAdapter.forSandbox(sandboxTarget);
	}

	private DataAdapter epistemeAdapter() {
		if (epistemeAdapter == null) {
			DataAdapterConnection connection = EpistemeSchema.connection(platformDatabase, episteme.getSchema());
			epistemeAdapter = registry.provider("postgresql")
					.create(connection, dataRagConfig, filteredView(jsonRule, true));
		}
		return epistemeAdapter;
	}

	private DataAdapter delegateForClass(String className) {
		return isEpistemeClass(className) ? epistemeAdapter() : businessAdapter();
	}

	private DataAdapter delegateForEdge(String relationName, String fromClass, String toClass) {
		boolean fromEpisteme = isEpistemeClass(fromClass);
		boolean toEpisteme = isEpistemeClass(toClass);
		if (fromEpisteme != toEpisteme) {
			throw new IllegalArgumentException("The relationship `" + relationName
					+ "` spans Episteme and business data sources (`" + fromClass + "` and `" + toClass + "`)");
		}
		return fromEpisteme ? epistemeAdapter() : businessAdapter();
	}

	@SuppressWarnings("unchecked")
	private Map<String, Object> filteredView(Map<String, Object> rule, boolean keepEpisteme) {
		if (rule == null) {
			return null;
		}
		JSONObject view = new JSONObject(rule);
		if (rule.get("classDef") instanceof List<?> rawDefs) {
			List<Map<String, Object>> filteredDefs = new ArrayList<>();
			for (Object item : rawDefs) {
				Map<String, Object> def = (Map<String, Object>) item;
				if (isEpistemeClass((String) def.get("className")) == keepEpisteme) {
					filteredDefs.add(def);
				}
			}
			view.put("classDef", filteredDefs);
		}
		if (rule.get("classlist") instanceof List<?> rawList) {
			List<Object> filteredNames = new ArrayList<>();
			for (Object item : rawList) {
				if (isEpistemeClass(item == null ? null : item.toString()) == keepEpisteme) {
					filteredNames.add(item);
				}
			}
			view.put("classlist", filteredNames);
		}
		if (rule.get("relationship_rule") instanceof Map<?, ?> rawRels) {
			JSONObject filteredRels = new JSONObject();
			for (Map.Entry<?, ?> entry : rawRels.entrySet()) {
				Map<String, Object> rel = (Map<String, Object>) entry.getValue();
				boolean fromMatch = isEpistemeClass((String) rel.get("fromclass")) == keepEpisteme;
				boolean toMatch = isEpistemeClass((String) rel.get("toclass")) == keepEpisteme;
				if (fromMatch && toMatch) {
					filteredRels.put(String.valueOf(entry.getKey()), rel);
				}
			}
			view.put("relationship_rule", filteredRels);
		}
		return view;
	}

	private boolean isEpistemeElement(JSONObject element, String path) {
		JSONObject answer = element == null ? null : element.getJSONObject("answer");
		JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
		if (steps == null || steps.isEmpty()) {
			return false;
		}
		JSONObject graph = steps.getJSONObject(0) == null ? null : steps.getJSONObject(0).getJSONObject("graph");
		JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
		boolean hasEpisteme = false;
		boolean hasBusiness = false;
		if (patterns != null) {
			for (int p = 0; p < patterns.size(); p++) {
				JSONArray objects = patterns.getJSONObject(p) == null ? null
						: patterns.getJSONObject(p).getJSONArray("objects");
				if (objects == null) {
					continue;
				}
				for (int o = 0; o < objects.size(); o++) {
					String className = objects.getJSONObject(o).getString("class");
					if (isEpistemeClass(className)) {
						hasEpisteme = true;
					} else {
						hasBusiness = true;
					}
				}
			}
		}
		if (hasEpisteme && hasBusiness) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					path + ".steps[0].patterns[].objects[].class",
					"a single query step cannot span Episteme knowledge classes and business data sources");
		}
		return hasEpisteme;
	}

	private static String classNameOf(Map<String, Object> classDef) {
		return (String) classDef.get("className");
	}

	private void requireBusinessClasses(List<String> classes) {
		for (String className : classes) {
			if (isEpistemeClass(className)) {
				throw new UnsupportedOperationException(
						"Episteme class `" + className + "` does not support action sandboxes");
			}
		}
	}

	@Override
	public Connection openConnection() throws SQLException {
		return businessAdapter().openConnection();
	}

	@Override
	public JSONObject testConnection() throws Exception {
		return businessAdapter().testConnection();
	}

	@Override
	public boolean timeConditionsAsEpochMillis() {
		return businessAdapter().timeConditionsAsEpochMillis();
	}

	@Override
	public TimeZone timeConditionZone() {
		return businessAdapter().timeConditionZone();
	}

	@Override
	public boolean resultsDependOnCaller() {
		return businessAdapter().resultsDependOnCaller();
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
			boolean epistemeElement = isEpistemeElement(element, "[" + i + "]");
			DataAdapter target = epistemeElement ? epistemeAdapter() : businessAdapter();
			AdapterQueryContext routedContext = queryContext == null
					? null
					: queryContext.withAdapterType(epistemeElement ? "postgresql" : businessConfig.getDataAdapter());
			String result = DslAdapterExecution.execute(
					target,
					JSONArray.of(element).toJSONString(Feature.WriteMapNullValue),
					sessionId, mode, generatedMqls, routedContext);
			if (result != null && !result.isBlank()) {
				merged.addAll(JSON.parseArray(result));
			}
		}
		return merged.toJSONString(Feature.WriteMapNullValue);
	}

	@Override
	public String getSampleDataFileName(String sampleDataDirName, String className) {
		return delegateForClass(className).getSampleDataFileName(sampleDataDirName, className);
	}

	@Override
	public String querySampleDataByClassName(String className, List<String> attrs) {
		return delegateForClass(className).querySampleDataByClassName(className, attrs);
	}

	@Override
	public Optional<ClassNameRejection> rejectClassName(String className) {
		return delegateForClass(className).rejectClassName(className);
	}

	@Override
	public void validatePrimaryKeyName(String attrName) throws Exception {
		businessAdapter().validatePrimaryKeyName(attrName);
	}

	@Override
	public boolean supportsSandbox() {
		return businessAdapter().supportsSandbox();
	}

	@Override
	public boolean supportsWriteActions() {
		return businessAdapter().supportsWriteActions();
	}

	@Override
	public SandboxCapability probeSandboxPermission(String deployTag) {
		return businessAdapter().probeSandboxPermission(deployTag);
	}

	@Override
	public List<JSONObject> listSandboxArtifacts(String deploymentPrefix) {
		return businessAdapter().listSandboxArtifacts(deploymentPrefix);
	}

	@Override
	public boolean supportsSandbox(List<String> classes) {
		if (classes.stream().anyMatch(this::isEpistemeClass)) {
			return false;
		}
		return businessAdapter().supportsSandbox(classes);
	}

	@Override
	public void validateSandboxClasses(String namespace, List<Map<String, Object>> classes) {
		requireBusinessClasses(classes.stream().map(EpistemeRoutingAdapter::classNameOf).toList());
		businessAdapter().validateSandboxClasses(namespace, classes);
	}

	@Override
	public void createRecordedNamespaces(String namespace, List<String> classes, Consumer<JSONObject> save) {
		requireBusinessClasses(classes);
		businessAdapter().createRecordedNamespaces(namespace, classes, save);
	}

	@Override
	public JSONObject createRecordedClass(String namespace, Map<String, Object> definition) {
		requireBusinessClasses(List.of(classNameOf(definition)));
		return businessAdapter().createRecordedClass(namespace, definition);
	}

	@Override
	public JSONObject sandboxClassArtifact(String namespace, String name) {
		requireBusinessClasses(List.of(name));
		return businessAdapter().sandboxClassArtifact(namespace, name);
	}

	@Override
	@SuppressWarnings("unchecked")
	public boolean supportsSandboxRelationship(String name) {
		if (jsonRule != null && jsonRule.get("relationship_rule") instanceof Map<?, ?> rels) {
			Object raw = rels.get(name);
			if (raw instanceof Map<?, ?> def) {
				if (isEpistemeClass((String) def.get("fromclass")) || isEpistemeClass((String) def.get("toclass"))) {
					return false;
				}
			}
		}
		return businessAdapter().supportsSandboxRelationship(name);
	}

	@Override
	public boolean requiresSandboxEdgeResource(OntologyRelation relation) {
		if (isEpistemeClass(relation.fromClass()) || isEpistemeClass(relation.toClass())) {
			return false;
		}
		return businessAdapter().requiresSandboxEdgeResource(relation);
	}

	@Override
	public JSONObject sandboxEdgeArtifact(String name) {
		return businessAdapter().sandboxEdgeArtifact(name);
	}

	@Override
	public void dropRecordedResource(JSONObject resource) {
		businessAdapter().dropRecordedResource(resource);
	}

	@Override
	public String sandboxVectorTable(String physicalClass, String attribute) {
		return businessAdapter().sandboxVectorTable(physicalClass, attribute);
	}

	@Override
	public void createNamespace(String namespace, List<String> classes) {
		requireBusinessClasses(classes);
		businessAdapter().createNamespace(namespace, classes);
	}

	@Override
	public void dropNamespace(String namespace, List<String> classes) {
		requireBusinessClasses(classes);
		businessAdapter().dropNamespace(namespace, classes);
	}

	@Override
	public void createNamespace(String namespace) {
		businessAdapter().createNamespace(namespace);
	}

	@Override
	public void truncateNamespace(String namespace) {
		businessAdapter().truncateNamespace(namespace);
	}

	@Override
	public void dropNamespace(String namespace) {
		businessAdapter().dropNamespace(namespace);
	}

	@Override
	public void createClass(String namespace, Map<String, Object> classDef) {
		delegateForClass(classNameOf(classDef)).createClass(namespace, classDef);
	}

	@Override
	@SuppressWarnings("unchecked")
	public void createEdgeType(String namespace, String edgeName) {
		if (jsonRule == null) {
			throw new IllegalStateException("Routing the relationship `" + edgeName
					+ "` needs the domain's ontomap, and this Episteme routing adapter was built without one");
		}
		Map<String, Object> rels = (Map<String, Object>) jsonRule.get("relationship_rule");
		Map<String, Object> def = rels == null ? null : (Map<String, Object>) rels.get(edgeName);
		if (def == null) {
			throw new IllegalArgumentException("The relationship `" + edgeName + "` is not defined in the ontomap");
		}
		delegateForEdge(edgeName, (String) def.get("fromclass"), (String) def.get("toclass"))
				.createEdgeType(namespace, edgeName);
	}

	@Override
	public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception {
		delegateForClass(classNameOf(classDef)).insertObjects(namespace, classDef, objs);
	}

	@Override
	public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where)
			throws Exception {
		delegateForClass(classNameOf(classDef)).updateObjects(namespace, classDef, setValues, where);
	}

	@Override
	public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception {
		delegateForClass(classNameOf(classDef)).deleteObjects(namespace, classDef, where);
	}

	@Override
	public void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		delegateForEdge(relationName, sourceClassName, targetClassName)
				.createEdge(namespace, relationName, sourceClassName, sourceObjId, targetClassName, targetObjId);
	}

	@Override
	public void deleteEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		delegateForEdge(relationName, sourceClassName, targetClassName)
				.deleteEdge(namespace, relationName, sourceClassName, sourceObjId, targetClassName, targetObjId);
	}

	@Override
	public SchemaMaterializationResult materialize(Map<String, Object> rule,
			List<String> classNames, List<String> relationshipNames) {
		Map<String, Object> effectiveRule = rule == null ? jsonRule : rule;
		List<String> businessClasses = new ArrayList<>();
		List<String> epistemeClasses = new ArrayList<>();
		for (String className : classNames == null ? List.<String>of() : classNames) {
			(isEpistemeClass(className) ? epistemeClasses : businessClasses).add(className);
		}
		List<String> businessRelationships = new ArrayList<>();
		List<String> epistemeRelationships = new ArrayList<>();
		for (String relationName : relationshipNames == null ? List.<String>of() : relationshipNames) {
			OntologyRelation relation = relationOf(effectiveRule, relationName);
			boolean from = isEpistemeClass(relation.fromClass());
			boolean to = isEpistemeClass(relation.toClass());
			if (from != to) {
				throw new IllegalArgumentException("The relationship `" + relationName
						+ "` spans Episteme and business data sources (`" + relation.fromClass()
						+ "` and `" + relation.toClass() + "`)");
			}
			(from ? epistemeRelationships : businessRelationships).add(relationName);
		}
		MergedMaterialization merged = new MergedMaterialization();
		if (!businessClasses.isEmpty() || !businessRelationships.isEmpty()) {
			merged.add(businessAdapter().materialize(filteredView(effectiveRule, false),
					businessClasses, businessRelationships));
		}
		if (!epistemeClasses.isEmpty() || !epistemeRelationships.isEmpty()) {
			merged.add(epistemeAdapter().materialize(filteredView(effectiveRule, true),
					epistemeClasses, epistemeRelationships));
		}
		return merged.result("episteme-routing");
	}

	@Override
	public SchemaMigration.Result migrate(Map<String, Object> rule,
			List<SchemaMigration.Operation> operations) {
		if (operations == null || operations.isEmpty()) {
			return new SchemaMigration.Result("episteme-routing", List.of());
		}
		Map<String, Object> effectiveRule = rule == null ? jsonRule : rule;
		List<SchemaMigration.Operation> business = new ArrayList<>();
		List<SchemaMigration.Operation> episteme = new ArrayList<>();
		for (SchemaMigration.Operation operation : operations) {
			(isEpistemeClass(operation.className()) ? episteme : business).add(operation);
		}
		List<SchemaMigration.Applied> applied = new ArrayList<>();
		if (!business.isEmpty()) {
			applied.addAll(businessAdapter().migrate(filteredView(effectiveRule, false), business).applied());
		}
		if (!episteme.isEmpty()) {
			applied.addAll(epistemeAdapter().migrate(filteredView(effectiveRule, true), episteme).applied());
		}
		return new SchemaMigration.Result("episteme-routing", applied);
	}

	@Override
	public DataBatchResult batchUpsertObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> objects) {
		return delegateForClass(classNameOf(classDef)).batchUpsertObjects(namespace, classDef, objects);
	}

	@Override
	public DataBatchResult batchDeleteObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> keys) {
		return delegateForClass(classNameOf(classDef)).batchDeleteObjects(namespace, classDef, keys);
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
			return new DataBatchResult("episteme-routing", operation, 0, 0);
		}
		Map<String, Object> effectiveRule = rule == null ? jsonRule : rule;
		List<DataRelationEdge> business = new ArrayList<>();
		List<DataRelationEdge> episteme = new ArrayList<>();
		for (DataRelationEdge edge : requested) {
			OntologyRelation relation = relationOf(effectiveRule, edge.relationName());
			boolean from = isEpistemeClass(relation.fromClass());
			boolean to = isEpistemeClass(relation.toClass());
			if (from != to) {
				throw new IllegalArgumentException("The relationship `" + edge.relationName()
						+ "` spans Episteme and business data sources (`" + relation.fromClass()
						+ "` and `" + relation.toClass() + "`)");
			}
			(from ? episteme : business).add(edge);
		}
		long affected = 0;
		if (!business.isEmpty()) {
			DataBatchResult result = upsert
					? businessAdapter().batchUpsertRelations(namespace, filteredView(effectiveRule, false), business)
					: businessAdapter().batchDeleteRelations(namespace, filteredView(effectiveRule, false), business);
			affected += result.affected();
		}
		if (!episteme.isEmpty()) {
			DataBatchResult result = upsert
					? epistemeAdapter().batchUpsertRelations(namespace, filteredView(effectiveRule, true), episteme)
					: epistemeAdapter().batchDeleteRelations(namespace, filteredView(effectiveRule, true), episteme);
			affected += result.affected();
		}
		return new DataBatchResult("episteme-routing", operation, requested.size(), affected);
	}

	private static OntologyRelation relationOf(Map<String, Object> rule, String relationName) {
		Object raw = rule != null && rule.get("relationship_rule") instanceof Map<?, ?> relationships
				? relationships.get(relationName) : null;
		return OntologyRelation.of(relationName, raw, "relationship_rule[" + relationName + "]");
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
			VectorResourceDao vectors, DataRagConfig config, UserDataPermission permission) throws Exception {
		DataAdapter target = isEpistemeElement(dsl, "query") ? epistemeAdapter() : businessAdapter();
		return target.query(dsl, sandboxId, domainId, vectors, config, permission);
	}

	@Override
	public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception {
		String className = classNameOf(classDef);
		if (sandboxTarget != null) {
			className = sandboxTarget.classTables().keySet().stream()
					.filter(name -> sandboxClassName(sandboxTarget.namespace(), name).equals(classNameOf(classDef)))
					.findFirst().orElseThrow();
		}
		return delegateForClass(className).queryVectorAttr(classDef, attrName, objectId);
	}

	@Override
	public String sandboxClassName(String sandboxId, String className) {
		return delegateForClass(className).sandboxClassName(sandboxId, className);
	}

	@Override
	public String sandboxObjectId(String namespace, String className, String objectId) {
		return delegateForClass(className).sandboxObjectId(namespace, className, objectId);
	}

	@Override
	public String sandboxObjectId(String sandboxId, String objectId) {
		return businessAdapter().sandboxObjectId(sandboxId, objectId);
	}

	@Override
	public List<ConfigurationProblem> validateOntoMap(Map<String, Object> jsonRule) {
		return businessAdapter().validateOntoMap(filteredView(jsonRule, false));
	}
}

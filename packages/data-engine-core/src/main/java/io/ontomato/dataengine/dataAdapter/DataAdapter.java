package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TimeZone;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;

public interface DataAdapter {

	/**
	 * Open a new JDBC connection from this adapter's own connection.
	 * Driver choice and URL rewriting stay in each adapter module.
	 */
	Connection openConnection() throws SQLException;

	/**
	 * Test this adapter's connection without touching any saved configuration.
	 * DuckDB overrides it to reject a missing database file before connecting; non-JDBC adapters run their own probe instead.
	 */
	default JSONObject testConnection() throws Exception {
		return new DataAdapterConnectionTester().test(this);
	}

	/**
	 * Whether this adapter's data source expects a date/timestamp condition as epoch milliseconds
	 * instead of the literal value the DSL wrote.
	 *
	 * <p>Default {@code false}: the value is passed through verbatim and compared against the column
	 * natively, so the source's own time convention is never reinterpreted. That is the only safe
	 * default for an existing customer source whose stored time convention is unknown. M3 overrides
	 * this because its store requires epoch millis.</p>
	 */
	default boolean timeConditionsAsEpochMillis() {
		return false;
	}

	/**
	 * The time zone used to turn a literal time condition into epoch milliseconds; only consulted
	 * when {@link #timeConditionsAsEpochMillis()} is true. {@code null} means the process default
	 * (the deployment time zone).
	 */
	default TimeZone timeConditionZone() {
		return null;
	}

	/**
	 * Whether this adapter evaluates {@code conditions.text} itself using the resolved {@code fields}.
	 *
	 * <p>Default {@code false}: the engine validates {@code conditions.text} options and rewrites it into
	 * an {@code or} of {@code like} property conditions over the resolved fields before invoking
	 * {@link #executeDsl}.</p>
	 */
	default boolean handlesTextCondition() {
		return false;
	}

	/**
	 * Whether this adapter evaluates {@code conditions.timeseries} conditions.
	 *
	 * <p>Default {@code false}: the engine rejects {@code conditions.timeseries} with
	 * {@link DslContractViolationException.Code#UNSUPPORTED_CONSTRUCT} before invoking
	 * {@link #executeDsl}.</p>
	 */
	default boolean supportsTimeseriesCondition() {
		return false;
	}

	public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) throws Exception;

	/**
	 * Whether this adapter can compile Interface nodes into source-local virtual types for read DSL.
	 * Existing plugins remain source-compatible and unsupported by default.
	 */
	default boolean supportsInterfaceReads() {
		return false;
	}

	/**
	 * Execute a read DSL query with the platform-verified caller identity and, when authorized for
	 * this leaf adapter, a single upstream user credential.
	 *
	 * <p>Default delegates to {@link #executeDsl(String, String, DslExecutionMode, List)} so
	 * existing v1 adapters remain binary- and source-compatible.</p>
	 */
	default String executeDsl(
			String queryJson,
			String sessionId,
			DslExecutionMode mode,
			List<String> generatedMqls,
			DataAdapterExecutionContext context) throws Exception {
		return executeDsl(queryJson, sessionId, mode, generatedMqls);
	}

	/**
	 * Declares the single upstream credential target and exact endpoint URI this leaf adapter uses
	 * during read execution, or {@link Optional#empty()} when no upstream user credential is needed.
	 *
	 * <p>The platform evaluates this declaration against the operator-configured
	 * {@code upstreamCredentialTargets} allowlist in {@code identity-plugins.yaml} after routing
	 * and provides at most that one matched credential to the leaf adapter.</p>
	 */
	default Optional<UpstreamCredentialRequest> upstreamCredentialRequest() {
		return Optional.empty();
	}

	/**
	 * Whether read results returned by this adapter may vary by caller identity or upstream user
	 * credential even when platform data permissions are identical.
	 *
	 * <p>Defaults to {@code true} whenever {@link #upstreamCredentialRequest()} is present. Adapters
	 * that pass caller identity alongside a service credential must also override this to return
	 * {@code true} so shared cross-request read caches and concurrent query coalescing are bypassed.</p>
	 */
	default boolean resultsDependOnCaller() {
		return upstreamCredentialRequest().isPresent();
	}
	
	public String getSampleDataFileName(String sampleDataDirName, String className);
	
	public String querySampleDataByClassName(String className, List<String> attrs);
	
	/**
	 * Why this data source cannot hold a new object class named {@code className}; empty when it can. The
	 * ontology model owner asks only the adapter the new class will live in, so this is the one place a class
	 * name's format is judged.
	 *
	 * <p>Default: a plain identifier (a letter or underscore, then letters, digits and underscores), the rule
	 * table-, index-, label- and collection-backed sources keep. A source whose class names take another form
	 * (M3's {@code /namespace/name}) overrides it.</p>
	 */
	default Optional<ClassNameRejection> rejectClassName(String className) {
		return className.matches("[A-Za-z_][A-Za-z0-9_]*") ? Optional.empty() : Optional.of(ClassNameRejection.IDENTIFIER);
	}

	/** Refuse an attribute this data source cannot key a class's objects by. */
	public void validatePrimaryKeyName(String attrName) throws Exception;
	
    default JSONObject createRecordedClass(String namespace, Map<String, Object> definition) {
      String className = (String) definition.get("className");
      createClass(namespace, definition);
      String name = sandboxClassName(namespace, className);
      return listSandboxArtifacts(name).stream().filter(artifact -> name.equals(artifact.getString("name")))
          .findFirst().orElseThrow(() -> new IllegalStateException(
              "Database did not identify the sandbox table for class [" + className + "]: " + name));
    }
    default void validateSandboxClasses(String namespace, List<Map<String,Object>> classes) {}
    default void createRecordedNamespaces(String namespace, List<String> classes, java.util.function.Consumer<JSONObject> save) {
      createNamespace(namespace,classes);
    }
    default JSONObject sandboxClassArtifact(String namespace, String name) {
      return JSONObject.of("kind", "table", "name", sandboxClassName(namespace, name));
    }

    default boolean supportsSandboxRelationship(String name) { return true; }

    /** Whether this relationship needs its own physical resource in the sandbox. */
    default boolean requiresSandboxEdgeResource(OntologyRelation relation) {
      return OntologyRelation.KIND_NN.equals(relation.kind());
    }

    /** Returns the planned relationship resource to record before creation. */
    default JSONObject sandboxEdgeArtifact(String name) {
      throw new UnsupportedOperationException("This source has no relationship table");
    }

    default void dropRecordedResource(JSONObject resource) {
      if(!"table".equals(resource.getString("kind"))) throw new IllegalArgumentException("Unknown sandbox resource: "+resource);
      try(var connection=openConnection();var statement=connection.createStatement()) {
        String name=JdbcSandboxArtifacts.quote(connection, resource.getString("name"));
        String schema=resource.getString("schema"),catalog=resource.getString("catalog");
        if(schema!=null && !schema.isBlank()) name=JdbcSandboxArtifacts.quote(connection, schema)+"."+name;
        if(catalog!=null && !catalog.isBlank() && connection.getMetaData().supportsCatalogsInTableDefinitions()) name=JdbcSandboxArtifacts.quote(connection, catalog)+"."+name;
        statement.execute("DROP TABLE IF EXISTS "+name);
      } catch(java.sql.SQLException failure) { throw new IllegalStateException("Cannot drop recorded sandbox table: "+resource,failure); }
    }
    default DataAdapter forSandbox(SandboxTarget target) {
      throw new UnsupportedOperationException("This data source type does not support write actions");
    }

    default String sandboxVectorTable(String physicalClass, String attribute) { return null; }

    default String sandboxObjectId(String namespace, String className, String objectId) {
      return sandboxObjectId(namespace, objectId);
    }

    default boolean supportsSandbox() { return false; }
    default boolean supportsWriteActions() { return supportsSandbox(); }
    default SandboxCapability probeSandboxPermission(String deployTag) {
      return supportsSandbox() ? JdbcSandboxArtifacts.probe(this, deployTag) : SandboxCapability.unsupported();
    }
    default List<JSONObject> listSandboxArtifacts(String deploymentPrefix) {
      return supportsSandbox() ? JdbcSandboxArtifacts.list(this, deploymentPrefix) : List.of();
    }
    default boolean supportsSandbox(java.util.List<String> classes) { return supportsSandbox(); }
    default void createNamespace(String namespace, java.util.List<String> classes) { createNamespace(namespace); }
    default void dropNamespace(String namespace, java.util.List<String> classes) { dropNamespace(namespace); }

    public void createNamespace(String namespace);
	
	public void truncateNamespace(String namespace);
	
	public void dropNamespace(String namespace);
	
	public void createClass(String namespace, Map<String, Object> classDef);
	
	public void createEdgeType(String namespace, String edgeName);
	
	public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception;
	
	public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where) throws Exception;
	
	public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception;
	
	public void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId, String targetClassName, String targetObjId) throws Exception;
	
	public void deleteEdge(String namespace, String relationName, String sourceClassName, String sourceObjId, String targetClassName, String targetObjId) throws Exception;
	
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig) throws Exception;

    default Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId,
            VectorResourceDao vectors, DataRagConfig config, UserDataPermission permission) throws Exception {
        throw new UnsupportedOperationException("Permission-scoped sandbox queries are unsupported");
    }
	
	/**
	 * Query the current value of a single object's vector attribute.
	 *
	 * <p>A vector attribute is stored as a text column holding the JSON array string
	 * {@code [{"path":"...","text":"...","name":"..."},...]} (with {@code name} omitted when
	 * no original filename was saved). This method returns that array parsed
	 * into a {@link JSONArray} (empty array when the attribute is null/blank).
	 * If the object does not exist, an {@link IllegalArgumentException} is thrown.</p>
	 *
	 * @param classDef the class definition (used to resolve the full class/table name and primary key)
	 * @param attrName the vector attribute name
	 * @param objectId the object's stored id value (M3 uses the {@code class:id} prefixed form,
	 *                 relational adapters use the plain primary-key value) — no prefix handling is done here
	 * @return the current vector attribute value as a JSON array
	 * @throws IllegalArgumentException if the object does not exist
	 */
	public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception;

	/** Resolve a class through the bound target, or the namespace used by environment import. */
	public String sandboxClassName(String namespace, String className);

	/** Resolve the stored identifier for a sandbox object. */
	public String sandboxObjectId(String namespace, String objectId);

	/**
	 * Report the problems this adapter finds in a domain's ontomap under its own routing rules.
	 *
	 * <p>The default returns none: a single-source adapter can honour every relationship its ontomap
	 * declares. An adapter that constrains the ontomap (the multi-source adapter, whose cross-source
	 * relationships are not a graph query) returns the located problems, so the management layer can
	 * report them without knowing any adapter's constraints. Saving a multi-source configuration runs it
	 * against the domain's current ontomap.</p>
	 *
	 * @param jsonRule the domain's ontomap ({@code classDef} / {@code relationship_rule})
	 */
	default List<ConfigurationProblem> validateOntoMap(Map<String, Object> jsonRule) {
		return List.of();
	}

	/**
	 * Explicitly materialize the physical carriers for the named classes and relationships.
	 *
	 * <p>This is deliberately separate from ontology model editing. Existing adapters keep
	 * loading unchanged because the default reports the capability as unsupported; JDBC
	 * adapters can extend {@link JdbcDataAdapter} to share the platform implementation.</p>
	 */
	default SchemaMaterializationResult materialize(Map<String, Object> jsonRule,
			List<String> classNames, List<String> relationshipNames) {
		throw unsupportedDataOperation("materialize physical structures");
	}

	/**
	 * Apply explicitly named physical renames or column-type changes. Implementations must
	 * execute all operations transactionally where the database supports transactional DDL.
	 */
	default SchemaMigration.Result migrate(Map<String, Object> jsonRule,
			List<SchemaMigration.Operation> operations) {
		throw unsupportedDataOperation("migrate physical structures");
	}

	/** Upsert many objects by the class's declared primary key. */
	default DataBatchResult batchUpsertObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> objects) {
		throw unsupportedDataOperation("batch object upsert");
	}

	/** Delete objects by explicit declared-primary-key values. */
	default DataBatchResult batchDeleteObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> keys) {
		throw unsupportedDataOperation("batch object delete");
	}

	/** Upsert relationship edges in one data-ingestion batch. */
	default DataBatchResult batchUpsertRelations(String namespace, Map<String, Object> jsonRule,
			List<DataRelationEdge> edges) {
		throw unsupportedDataOperation("batch relationship upsert");
	}

	/** Delete relationship edges in one data-ingestion batch. */
	default DataBatchResult batchDeleteRelations(String namespace, Map<String, Object> jsonRule,
			List<DataRelationEdge> edges) {
		throw unsupportedDataOperation("batch relationship delete");
	}

	private UnsupportedDataAdapterOperationException unsupportedDataOperation(String operation) {
		return new UnsupportedDataAdapterOperationException(getClass().getSimpleName(), operation);
	}

}

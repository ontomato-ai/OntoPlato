package io.ontomato.dataengine.dataAdapter;

import java.util.List;
import java.util.Map;

/**
 * Shared base for JDBC-backed adapters that support explicit schema materialization and
 * data-ingestion batches.
 *
 * <p>Existing {@link DataAdapter} implementations remain valid API-v1 plugins. JDBC plugins that
 * want the platform behavior extend this class and reuse its dialect-aware table inspection,
 * DDL and prepared-statement batch writer instead of maintaining a second implementation.</p>
 */
public abstract class JdbcDataAdapter extends SandboxDataAdapter {

	@Override
	public SchemaMaterializationResult materialize(Map<String, Object> jsonRule,
			List<String> classNames, List<String> relationshipNames) {
		return JdbcDataAdapterSupport.materialize(this, jsonRule, classNames, relationshipNames);
	}

	@Override
	public SchemaMigration.Result migrate(Map<String, Object> jsonRule,
			List<SchemaMigration.Operation> operations) {
		return JdbcDataAdapterSupport.migrate(this, jsonRule, operations);
	}

	@Override
	public DataBatchResult batchUpsertObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> objects) {
		return JdbcDataAdapterSupport.batchUpsertObjects(this, namespace, classDef, objects);
	}

	@Override
	public DataBatchResult batchDeleteObjects(String namespace, Map<String, Object> classDef,
			List<Map<String, Object>> keys) {
		return JdbcDataAdapterSupport.batchDeleteObjects(this, namespace, classDef, keys);
	}

	@Override
	public DataBatchResult batchUpsertRelations(String namespace, Map<String, Object> jsonRule,
			List<DataRelationEdge> edges) {
		return JdbcDataAdapterSupport.batchUpsertRelations(this, namespace, jsonRule, edges);
	}

	@Override
	public DataBatchResult batchDeleteRelations(String namespace, Map<String, Object> jsonRule,
			List<DataRelationEdge> edges) {
		return JdbcDataAdapterSupport.batchDeleteRelations(this, namespace, jsonRule, edges);
	}
}

package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DataBatchResult;
import io.ontomato.dataengine.dataAdapter.DataRelationEdge;
import io.ontomato.dataengine.dataAdapter.SchemaMaterializationResult;
import io.ontomato.dataengine.dataAdapter.SchemaMigration;
import io.ontomato.dataengine.dataAdapter.UnsupportedDataAdapterOperationException;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.util.DslUtil;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Owns the explicitly invoked physical-schema and data-ingestion operations.
 *
 * <p>Ordinary ontology editing stays metadata-only. This service is the only caller that asks a
 * {@link DataAdapter} to materialize or migrate a physical structure, and it derives every
 * connection and target from the domain's saved business configuration and ontomap.</p>
 */
@Service
public class OntologyDataService {

	private static final Pattern IDENTIFIER = Pattern.compile("[A-Za-z_][A-Za-z0-9_]*");

	@Autowired
	private AdminService adminService;

	@Autowired
	private BusinessConfigService businessConfigService;

	@Autowired
	private DataAdapterRegistry dataAdapterRegistry;

	@Autowired
	private JSONRuleDao jsonRuleDao;

	@Autowired
	private CoreAssetProductReferences productReferences;

	@Autowired
	private AuditLogDao auditLogDao;

	@Autowired
	private TransactionTemplate transactions;

	public SchemaMaterializationResult materialize(String domainId, List<String> classNames,
			List<String> relationshipNames, User user) {
		return materialize(domainId, classNames, relationshipNames, actor(user, domainId));
	}

	public SchemaMaterializationResult materializeForService(String domainId, List<String> classNames,
			List<String> relationshipNames) {
		return materialize(domainId, classNames, relationshipNames, serviceActor());
	}

	public SchemaMaterializationResult materializeObjectType(String domainId, String className, User user) {
		return materialize(domainId, List.of(className), List.of(), user);
	}

	private SchemaMaterializationResult materialize(String domainId, List<String> classNames,
			List<String> relationshipNames, Actor actor) {
		List<String> classes = cleanNames(classNames);
		List<String> relationships = cleanNames(relationshipNames);
		if (classes.isEmpty() && relationships.isEmpty()) {
			throw badRequest("At least one className or relationshipName is required");
		}
		Map<String, Object> rule = adminService.getJSONRule(domainId);
		validateRequestedNames(rule, classes, relationships);
		try {
			DataAdapter adapter = adapter(domainId, rule);
			SchemaMaterializationResult result = adapter.materialize(rule, classes, relationships);
			audit(domainId, actor, AuditLog.OPERATION_UPD, "Materialize physical structures", Map.of(
					"classNames", classes, "relationshipNames", relationships, "result", result));
			return result;
		} catch (RuntimeException failure) {
			throw dataFailure(failure);
		}
	}

	public SchemaMigration.Result migrate(String domainId, List<SchemaMigration.Operation> operations, User user) {
		return migrate(domainId, operations, actor(user, domainId));
	}

	public SchemaMigration.Result migrateForService(String domainId, List<SchemaMigration.Operation> operations) {
		return migrate(domainId, operations, serviceActor());
	}

	private SchemaMigration.Result migrate(String domainId, List<SchemaMigration.Operation> operations, Actor actor) {
		if (operations == null || operations.size() != 1) {
			throw badRequest("operations: expected exactly one explicit rename or type migration per request");
		}
		Map<String, Object> originalRule = adminService.getJSONRule(domainId);
		OntologyRuleDraft nextRule = OntologyRuleDraft.copyForUpdate(originalRule);
		for (int i = 0; i < operations.size(); i++) {
			SchemaMigration.Operation operation = operations.get(i);
			try {
				applyModelMigration(nextRule, operation, domainId);
			} catch (OntologyModelException refusal) {
				throw refusal;
			} catch (RuntimeException failure) {
				throw badRequest("operations[" + i + "]: " + failure.getMessage());
			}
		}
		try {
			DataAdapter adapter = adapter(domainId, originalRule);
			SchemaMigration.Result result = transactions.execute(status -> {
				// Saving inside the platform transaction lets a physical DDL failure roll the model
				// change back; the adapter runs its own external database transaction before returning.
				adminService.writeJSONRule(nextRule, domainId);
				return adapter.migrate(originalRule, operations);
			});
			audit(domainId, actor, AuditLog.OPERATION_UPD, "Migrate physical structures", Map.of(
					"operations", operations, "result", result));
			return result;
		} catch (RuntimeException failure) {
			throw dataFailure(failure);
		}
	}

	public DataBatchResult upsertObjectsForService(String domainId, String className,
			List<Map<String, Object>> objects) {
		return ingestObjects(domainId, className, objects, true, serviceActor());
	}

	public DataBatchResult deleteObjectsForService(String domainId, String className,
			List<Map<String, Object>> keys) {
		return ingestObjects(domainId, className, keys, false, serviceActor());
	}

	private DataBatchResult ingestObjects(String domainId, String className,
			List<Map<String, Object>> values, boolean upsert, Actor actor) {
		String target = required(className, "className");
		if (values == null || values.isEmpty()) {
			throw badRequest((upsert ? "objects" : "keys") + ": expected a non-empty array");
		}
		Map<String, Object> rule = jsonRuleDao.adapterView(domainId);
		Map<String, Object> classDef = findClass(rule, target);
		if (classDef == null) {
			throw OntologyModelException.notFound("OBJECT_TYPE_NOT_FOUND", "Unknown object type: " + target);
		}
		try {
			DataAdapter adapter = adapter(domainId, rule);
			DataBatchResult result = upsert
					? adapter.batchUpsertObjects("", classDef, values)
					: adapter.batchDeleteObjects("", classDef, values);
			audit(domainId, actor, upsert ? AuditLog.OPERATION_UPD : AuditLog.OPERATION_DEL,
					upsert ? "Data-ingestion batch upsert" : "Data-ingestion batch delete",
					Map.of("className", target, "result", result));
			return result;
		} catch (RuntimeException failure) {
			throw dataFailure(failure);
		}
	}

	public DataBatchResult upsertRelationsForService(String domainId, List<DataRelationEdge> edges) {
		return ingestRelations(domainId, edges, true, serviceActor());
	}

	public DataBatchResult deleteRelationsForService(String domainId, List<DataRelationEdge> edges) {
		return ingestRelations(domainId, edges, false, serviceActor());
	}

	private DataBatchResult ingestRelations(String domainId, List<DataRelationEdge> edges,
			boolean upsert, Actor actor) {
		if (edges == null || edges.isEmpty()) {
			throw badRequest("relations: expected a non-empty array");
		}
		Map<String, Object> rule = jsonRuleDao.adapterView(domainId);
		try {
			DataAdapter adapter = adapter(domainId, rule);
			DataBatchResult result = upsert
					? adapter.batchUpsertRelations("", rule, edges)
					: adapter.batchDeleteRelations("", rule, edges);
			audit(domainId, actor, upsert ? AuditLog.OPERATION_UPD : AuditLog.OPERATION_DEL,
					upsert ? "Data-ingestion relationship upsert" : "Data-ingestion relationship delete",
					Map.of("relationCount", edges.size(), "result", result));
			return result;
		} catch (RuntimeException failure) {
			throw dataFailure(failure);
		}
	}

	private DataAdapter adapter(String domainId, Map<String, Object> rule) {
		var config = businessConfigService.get(domainId);
		if (config == null || config.getDataAdapter() == null || config.getDataAdapter().isBlank()) {
			throw badRequest("No data adapter is configured for domain [" + domainId + "]");
		}
		return dataAdapterRegistry.create(config, rule);
	}

	private void validateRequestedNames(Map<String, Object> rule, List<String> classes,
			List<String> relationships) {
		for (String className : classes) {
			if (findClass(rule, className) == null) {
				throw OntologyModelException.notFound("OBJECT_TYPE_NOT_FOUND", "Unknown object type: " + className);
			}
		}
		Map<String, Object> rules = relationshipRules(rule);
		for (String relationship : relationships) {
			if (!rules.containsKey(relationship)) {
				throw OntologyModelException.notFound("RELATIONSHIP_NOT_FOUND",
						"Unknown relationship: " + relationship);
			}
		}
	}

	@SuppressWarnings("unchecked")
	private void applyModelMigration(Map<String, Object> rule, SchemaMigration.Operation operation,
			String domainId) {
		Map<String, Object> classDef = findClass(rule, operation.className());
		if (classDef == null) {
			throw OntologyModelException.notFound("OBJECT_TYPE_NOT_FOUND",
					"Unknown object type: " + operation.className());
		}
		switch (operation.kind()) {
			case RENAME_TABLE -> renameClass(rule, classDef, operation.className(), operation.newName(), domainId);
			case RENAME_COLUMN -> renameAttribute(rule, classDef, operation.className(),
					operation.attributeName(), operation.newName());
			case CHANGE_COLUMN_TYPE -> changeAttributeType(classDef, operation.attributeName(), operation.newType());
		}
	}

	@SuppressWarnings("unchecked")
	private void renameClass(Map<String, Object> rule, Map<String, Object> classDef,
			String oldName, String newName, String domainId) {
		if (!IDENTIFIER.matcher(newName).matches()) {
			throw new IllegalArgumentException("newName must be a valid technical identifier");
		}
		if (oldName.equals(newName)) {
			throw new IllegalArgumentException("newName must differ from className");
		}
		if (findClass(rule, newName) != null || OntologyInterfaceRegistry.definition(rule, newName) != null) {
			throw OntologyModelException.conflict("OBJECT_TYPE_NAME_IN_USE",
					"Object type already exists: " + newName, Map.of("className", newName));
		}
		if (productReferences.isReferenced(domainId, Asset.OBJECT_TYPE, oldName)) {
			throw OntologyModelException.conflict("OBJECT_TYPE_IN_USE",
					"Object type is referenced by a product and cannot be renamed: " + oldName, Map.of());
		}
		classDef.put("className", newName);
		replaceListValue(rule.get("classlist"), oldName, newName);
		replaceListValue(rule.get("classList"), oldName, newName);
		for (Map<String, Object> relationship : relationshipRules(rule).values().stream()
				.filter(Map.class::isInstance).map(value -> (Map<String, Object>) value).toList()) {
			if (oldName.equals(relationship.get("fromclass"))) relationship.put("fromclass", newName);
			if (oldName.equals(relationship.get("toclass"))) relationship.put("toclass", newName);
		}
		for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(rule)) {
			if (!(definition.get("relationships") instanceof List<?> relationships)) continue;
			for (Object raw : relationships) {
				if (!(raw instanceof Map<?, ?> relationship)
						|| !(relationship.get("target") instanceof Map<?, ?> target)) continue;
				if ("class".equals(target.get("kind")) && oldName.equals(target.get("name"))) {
					((Map<String, Object>) relationship.get("target")).put("name", newName);
				}
			}
		}
		if (rule.get(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS) instanceof List<?> implementations) {
			for (Object raw : implementations) {
				if (!(raw instanceof Map<?, ?> implementation)) continue;
				if (oldName.equals(implementation.get("className"))) {
					((Map<String, Object>) implementation).put("className", newName);
				}
				if (implementation.get("relationships") instanceof Map<?, ?> mappings) {
					for (Object mapping : mappings.values()) {
						if (mapping instanceof Map<?, ?> values) {
							if (oldName.equals(values.get("targetClass"))) {
								((Map<String, Object>) mapping).put("targetClass", newName);
							}
						}
					}
				}
			}
		}
	}

	@SuppressWarnings("unchecked")
	private void renameAttribute(Map<String, Object> rule, Map<String, Object> classDef,
			String className, String attributeName, String newName) {
		if (!IDENTIFIER.matcher(newName).matches()) {
			throw new IllegalArgumentException("newName must be a valid technical identifier");
		}
		if (attributeName.equals(newName)) {
			throw new IllegalArgumentException("newName must differ from attributeName");
		}
		Map<String, Object> attribute = findAttribute(classDef, attributeName);
		if (attribute == null) {
			throw OntologyModelException.notFound("ATTRIBUTE_NOT_FOUND",
					"Unknown attribute: " + className + "." + attributeName);
		}
		if (findAttribute(classDef, newName) != null) {
			throw OntologyModelException.conflict("ATTRIBUTE_NAME_IN_USE",
					"Attribute already exists: " + className + "." + newName, Map.of());
		}
		attribute.put("name", newName);
		for (Map<String, Object> relationship : relationshipRules(rule).values().stream()
				.filter(Map.class::isInstance).map(value -> (Map<String, Object>) value).toList()) {
			if (className.equals(relationship.get("fromclass"))
					&& attributeName.equals(relationship.get("fromField"))) {
				relationship.put("fromField", newName);
			}
			if (className.equals(relationship.get("toclass"))
					&& attributeName.equals(relationship.get("toField"))) {
				relationship.put("toField", newName);
			}
		}
		if (rule.get(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS) instanceof List<?> implementations) {
			for (Object raw : implementations) {
				if (!(raw instanceof Map<?, ?> implementation)
						|| !className.equals(implementation.get("className"))
						|| !(implementation.get("attributes") instanceof Map<?, ?> mappings)) continue;
				Map<String, Object> concrete = (Map<String, Object>) implementation.get("attributes");
				for (String logical : new ArrayList<>(concrete.keySet())) {
					if (attributeName.equals(concrete.get(logical))) {
						concrete.put(logical, newName);
					}
				}
			}
		}
	}

	private void changeAttributeType(Map<String, Object> classDef, String attributeName, String rawType) {
		Map<String, Object> attribute = findAttribute(classDef, attributeName);
		if (attribute == null) {
			throw OntologyModelException.notFound("ATTRIBUTE_NOT_FOUND",
					"Unknown attribute: " + classDef.get("className") + "." + attributeName);
		}
		String type = OntologyModelService.normalizeAttributeType(rawType);
		if (type == null || !OntologyModelService.ATTRIBUTE_TYPES.contains(type)) {
			throw new IllegalArgumentException("Unsupported attribute type: " + rawType);
		}
		if (DslUtil.isDeclaredPrimaryKey(attribute) && !"varchar".equals(type)) {
			throw new IllegalArgumentException("Primary key must remain varchar");
		}
		attribute.put("type", type);
	}

	@SuppressWarnings("unchecked")
	private static Map<String, Object> findClass(Map<String, Object> rule, String className) {
		if (rule == null || !(rule.get("classDef") instanceof List<?> definitions)) {
			return null;
		}
		for (Object raw : definitions) {
			if (raw instanceof Map<?, ?> definition && className.equals(definition.get("className"))) {
				return (Map<String, Object>) definition;
			}
		}
		return null;
	}

	@SuppressWarnings("unchecked")
	private static Map<String, Object> findAttribute(Map<String, Object> classDef, String attributeName) {
		if (!(classDef.get("attrs") instanceof List<?> attributes)) {
			return null;
		}
		for (Object raw : attributes) {
			if (raw instanceof Map<?, ?> attribute && attributeName.equals(attribute.get("name"))) {
				return (Map<String, Object>) attribute;
			}
		}
		return null;
	}

	private static Map<String, Object> relationshipRules(Map<String, Object> rule) {
		if (rule != null && rule.get("relationship_rule") instanceof Map<?, ?> raw) {
			Map<String, Object> result = new java.util.LinkedHashMap<>();
			raw.forEach((key, value) -> {
				if (key != null) result.put(key.toString(), value);
			});
			return result;
		}
		return Map.of();
	}

	private static void replaceListValue(Object raw, String oldValue, String newValue) {
		if (!(raw instanceof List<?> values)) return;
		@SuppressWarnings("unchecked")
		List<Object> list = (List<Object>) values;
		for (int i = 0; i < list.size(); i++) {
			if (oldValue.equals(list.get(i))) {
				list.set(i, newValue);
			}
		}
	}

	private static List<String> cleanNames(List<String> values) {
		if (values == null) return List.of();
		LinkedHashSet<String> result = new LinkedHashSet<>();
		for (String value : values) {
			if (value != null && !value.isBlank()) result.add(value.trim());
		}
		return List.copyOf(result);
	}

	private static String required(String value, String field) {
		if (value == null || value.isBlank()) throw badRequest(field + " is required");
		return value.trim();
	}

	private static OntologyModelException badRequest(String message) {
		return new OntologyModelException(422, "INVALID_DATA_OPERATION", message, Map.of());
	}

	private static OntologyModelException dataFailure(RuntimeException failure) {
		if (failure instanceof OntologyModelException model) return model;
		if (failure instanceof UnsupportedDataAdapterOperationException unsupported) {
			return new OntologyModelException(422, "DATA_ADAPTER_CAPABILITY_UNSUPPORTED",
					unsupported.getMessage(), Map.of());
		}
		Throwable cause = failure;
		while (cause.getCause() != null && cause.getCause() != cause) cause = cause.getCause();
		String message = Objects.requireNonNullElse(failure.getMessage(), "Data source operation failed");
		return new OntologyModelException(409, "DATA_SOURCE_OPERATION_FAILED", message,
				Map.of("cause", Objects.requireNonNullElse(cause.getMessage(), cause.getClass().getSimpleName())));
	}

	private Actor actor(User user, String domainId) {
		if (user == null) throw new OntologyModelException(403, "FORBIDDEN", "Permission denied", Map.of());
		if (!domainId.equals(user.getDomainId())) {
			throw new OntologyModelException(403, "FORBIDDEN", "The user's business domain changed", Map.of());
		}
		return new Actor(Objects.requireNonNullElse(user.getId(), "user"),
				Objects.requireNonNullElse(user.getUserName(), "user"));
	}

	private static Actor serviceActor() {
		return new Actor("service:workbench", "workbench service");
	}

	private void audit(String domainId, Actor actor, String operation, String description, Object parameter) {
		AuditLog entry = new AuditLog();
		entry.setId(UUID.randomUUID().toString());
		entry.setBussiness(AuditLog.BUSSINESS_SCHEMA);
		entry.setByAi(false);
		entry.setUserId(actor.id());
		entry.setUserName(actor.name());
		entry.setOperation(operation);
		entry.setDescription(description);
		entry.setParamter(JSON.toJSONString(parameter));
		entry.setOperateTime(System.currentTimeMillis());
		auditLogDao.save(entry, domainId);
	}

	private record Actor(String id, String name) {
	}
}

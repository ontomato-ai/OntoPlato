package io.ontomato.dataengine.service;

import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.References;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.databind.node.ObjectNode;

import io.ontomato.dataengine.core.bean.User;

/**
 * The ontology model's owning interface: the object-type, attribute and relationship pages and the agents read and
 * write the domain's rule through this service, never by rebuilding the stored shape themselves.
 */
public interface OntologyModelService {

	/** Attribute types shared by modeling, queries and storage adapters. */
	List<String> ATTRIBUTE_TYPES = List.of(
			"varchar", "int", "float", "datetime", "boolean", "text", "long", "double", "date", "timestamp", "vector");

	static String objectTypeLabel(String className, String showName) {
		String label = Objects.toString(showName, "").strip();
		return label.isEmpty() ? className : label;
	}

	static String normalizeAttributeType(String type) {
		if (type == null) return null;
		String name = type.trim().toLowerCase(Locale.ROOT);
		return switch (name) {
			case "bigint", "int8" -> "long";
			case "integer", "int4", "smallint", "int2" -> "int";
			case "real", "float4" -> "float";
			case "double precision", "float8" -> "double";
			case "bool", "bit" -> "boolean";
			case "character varying", "nvarchar", "character", "char", "nchar" -> "varchar";
			case "datetime2" -> "datetime";
			case "timestamp without time zone", "timestamp with time zone", "timestamptz" -> "timestamp";
			default -> name;
		};
	}

	@SuppressWarnings("unchecked")
	static void normalizeRuleAttributeTypes(Map<String, Object> rule, boolean validate) {
		for (var definition : (List<Map<String, Object>>) rule.getOrDefault("classDef", List.of())) {
			for (var attribute : (List<Map<String, Object>>) definition.getOrDefault("attrs", List.of())) {
				String original = (String) attribute.get("type");
				String type = normalizeAttributeType(original);
				if (validate && (type == null || !ATTRIBUTE_TYPES.contains(type))) {
					throw new IllegalArgumentException("Unsupported attribute type for " + definition.get("className")
							+ "." + attribute.get("name") + ": " + original + ". Expected one of " + ATTRIBUTE_TYPES);
				}
				if (!Objects.equals(type, original)) attribute.put("type", type);
			}
		}
	}

	/**
	 * Reject empty or duplicate attribute names within every class of a model rule.
	 * Shared by model persistence/import and list-read validation so both report the same offending class and attribute.
	 */
	@SuppressWarnings("unchecked")
	static void validateUniqueAttributeNames(Map<String, Object> rule, LangService messages, String lang) {
		if (rule == null || !(rule.get("classDef") instanceof List<?> definitions)) {
			return;
		}
		for (Object entry : definitions) {
			if (entry instanceof Map<?, ?> classDef) {
				validateClassAttributeNames((Map<String, Object>) classDef, messages, lang);
			}
		}
	}

	/** Reject empty or duplicate attribute names within a single class definition. */
	static void validateClassAttributeNames(Map<String, Object> classDef, LangService messages, String lang) {
		if (classDef == null || !(classDef.get("attrs") instanceof List<?> attributes)) {
			return;
		}
		String className = Objects.toString(classDef.get("className"), "");
		String label = objectTypeLabel(className, (String) classDef.get("showName"));
		var seen = new java.util.HashSet<String>();
		for (Object item : attributes) {
			if (!(item instanceof Map<?, ?> attr)) {
				continue;
			}
			Object rawName = attr.get("name");
			String attrName = rawName instanceof String text ? text.trim() : null;
			if (attrName == null || attrName.isEmpty()) {
				throw new IllegalArgumentException(messages.get(lang, "Admin.model.emptyAttributeName").formatted(label, className));
			}
			if (!seen.add(attrName)) {
				throw new IllegalArgumentException(
						messages.get(lang, "Admin.model.duplicateAttribute").formatted(label, className, attrName));
			}
		}
	}

	/**
	 * Governance fields follow Ontology Data Governance Handbook V2.0. They are
	 * optional and additive; older callers keep the four/two-argument form.
	 */
	record ObjectTypeCreate(String className, String primaryKeyName, String showName, String classDesc,
			String owner, String synonyms, String modelTier, Boolean coreLocked, String capabilityTags,
			String lifecycleNotes, String designDecisions) {
		public ObjectTypeCreate(String className, String primaryKeyName, String showName, String classDesc) {
			this(className, primaryKeyName, showName, classDesc, null, null, null, null, null, null, null);
		}
	}

	record ObjectTypeUpdate(String showName, String classDesc, String owner, String synonyms, String modelTier,
			Boolean coreLocked, String capabilityTags, String lifecycleNotes, String designDecisions) {
		public ObjectTypeUpdate(String showName, String classDesc) {
			this(showName, classDesc, null, null, null, null, null, null, null);
		}
	}

	record AttributeOption(Object value, String label, @JsonInclude(JsonInclude.Include.NON_NULL) String tone) {
	}

	record AttributeCreate(String name, String showName, String type, String attrDesc, Boolean enable,
			Boolean businessKey, Boolean primaryKey, List<AttributeOption> options, String owner, String synonyms,
			String businessValue, String exposureRule, String retirementCondition, String designDecisions) {
		public AttributeCreate(String name, String showName, String type, String attrDesc, Boolean enable,
				Boolean businessKey, Boolean primaryKey) {
			this(name, showName, type, attrDesc, enable, businessKey, primaryKey, null,
					null, null, null, null, null, null);
		}

		public AttributeCreate(String name, String showName, String type, String attrDesc, Boolean enable,
				Boolean businessKey, Boolean primaryKey, List<AttributeOption> options) {
			this(name, showName, type, attrDesc, enable, businessKey, primaryKey, options,
					null, null, null, null, null, null);
		}
	}

	record AttributeUpdate(String showName, String attrDesc, Boolean enable, Boolean businessKey, Boolean primaryKey,
			List<AttributeOption> options, String owner, String synonyms, String businessValue, String exposureRule,
			String retirementCondition, String designDecisions) {
		public AttributeUpdate(String showName, String attrDesc, Boolean enable, Boolean businessKey) {
			this(showName, attrDesc, enable, businessKey, null, null, null, null, null, null, null, null);
		}

		public AttributeUpdate(String showName, String attrDesc, Boolean enable, Boolean businessKey, Boolean primaryKey) {
			this(showName, attrDesc, enable, businessKey, primaryKey, null, null, null, null, null, null, null);
		}

		public AttributeUpdate(String showName, String attrDesc, Boolean enable, Boolean businessKey, Boolean primaryKey,
				List<AttributeOption> options) {
			this(showName, attrDesc, enable, businessKey, primaryKey, options, null, null, null, null, null, null);
		}
	}

	record RelationshipCreate(String relationship, String fromclass, String toclass, String desc, String fromField,
			String toField, String owner, String synonyms, String designDecisions) {
		public RelationshipCreate(String relationship, String fromclass, String toclass, String desc, String fromField,
				String toField) {
			this(relationship, fromclass, toclass, desc, fromField, toField, null, null, null);
		}
	}

	record RelationshipUpdate(String desc, String fromField, String toField, String owner, String synonyms,
			String designDecisions) {
		public RelationshipUpdate(String desc, String fromField, String toField) {
			this(desc, fromField, toField, null, null, null);
		}
	}

	record ObjectTypeView(String className, String showName, String classDesc, int attributeCount,
			int businessKeyCount, int relationshipCount, Map<String, Object> primaryKey,
			List<String> searchableAttributes, String owner, String synonyms, String modelTier, Boolean coreLocked,
			String capabilityTags, String lifecycleNotes, String designDecisions) {
		public ObjectTypeView {
			searchableAttributes = searchableAttributes == null ? List.of() : List.copyOf(searchableAttributes);
			owner = owner == null ? "" : owner;
			synonyms = synonyms == null ? "" : synonyms;
			modelTier = modelTier == null ? "" : modelTier;
			coreLocked = Boolean.TRUE.equals(coreLocked);
			capabilityTags = capabilityTags == null ? "" : capabilityTags;
			lifecycleNotes = lifecycleNotes == null ? "" : lifecycleNotes;
			designDecisions = designDecisions == null ? "" : designDecisions;
		}

		public ObjectTypeView(String className, String showName, String classDesc, int attributeCount,
				int businessKeyCount, int relationshipCount, Map<String, Object> primaryKey,
				List<String> searchableAttributes) {
			this(className, showName, classDesc, attributeCount, businessKeyCount, relationshipCount, primaryKey,
					searchableAttributes, "", "", "", false, "", "", "");
		}

		@JsonProperty("displayLabel")
		public String displayLabel() {
			return objectTypeLabel(className, showName);
		}
	}

	record AttributeView(String className, String name, String showName, String type, String attrDesc,
			boolean enable, boolean businessKey, boolean primaryKey,
			@JsonInclude(JsonInclude.Include.NON_EMPTY) List<AttributeOption> options,
			String owner, String synonyms, String businessValue, String exposureRule, String retirementCondition,
			String designDecisions) {
		public AttributeView(String className, String name, String showName, String type, String attrDesc,
				boolean enable, boolean businessKey, boolean primaryKey) {
			this(className, name, showName, type, attrDesc, enable, businessKey, primaryKey, List.of(),
					"", "", "", "", "", "");
		}

		public AttributeView(String className, String name, String showName, String type, String attrDesc,
				boolean enable, boolean businessKey, boolean primaryKey, List<AttributeOption> options) {
			this(className, name, showName, type, attrDesc, enable, businessKey, primaryKey, options,
					"", "", "", "", "", "");
		}
	}

	record RelationshipView(String relationship, String fromclass, String toclass, String desc, String fromField,
			String toField, String fromShowName, String toShowName, String owner, String synonyms,
			String designDecisions) {
		public RelationshipView {
			fromShowName = fromShowName == null ? "" : fromShowName;
			toShowName = toShowName == null ? "" : toShowName;
			owner = owner == null ? "" : owner;
			synonyms = synonyms == null ? "" : synonyms;
			designDecisions = designDecisions == null ? "" : designDecisions;
		}

		public RelationshipView(String relationship, String fromclass, String toclass, String desc, String fromField,
				String toField, String fromShowName, String toShowName) {
			this(relationship, fromclass, toclass, desc, fromField, toField, fromShowName, toShowName,
					"", "", "");
		}
	}

	record DeletionImpact(List<RelationshipView> relationships, References productReferences) {
	}

	record ClassDeletion(List<String> relationships) {
	}

	/** A form's target as the panel contract sends it: an existing object by its primary key, or the create draft. */
	/** The owner's label of each field of the three model objects in the reader's language, by field key. */
	record FieldLabels(Map<String, String> objectType, Map<String, String> attribute,
			Map<String, String> relationship) {
	}

	record FormTarget(String kind, String objectType, String primaryKey) {
	}

	/** One form request: the target, its current values, and the field that changed (null when checking a draft). */
	record FormRequest(FormTarget target, Map<String, Object> values, String changedField) {
	}

	/** The request a form's save sends: the owner's endpoint and its body schema. */
	record FormSave(String method, String path, ObjectNode bodySchema) {
	}

	/** The whole form for one target: its fields, its current values and how a save writes them. */
	record FormDescription(List<ObjectNode> fields, Map<String, Object> values, FormSave save,
			@JsonInclude(JsonInclude.Include.NON_NULL) List<ObjectNode> errors) {
		public FormDescription(List<ObjectNode> fields, Map<String, Object> values, FormSave save) {
			this(fields, values, save, null);
		}
	}

	Map<String, Integer> countMetadata(String domainId, List<String> classScope);

	record AttributeRows(List<AttributeView> views, Map<String, String> classLabels) {}

	record AttributeRecord(AttributeView view, Map<String, String> classLabels) {}

	List<ObjectTypeView> objectTypes(String domainId, String lang);

	ObjectTypeView objectType(String className, String domainId, String lang);

	List<AttributeView> attributes(String className, String domainId, String lang);

	AttributeRows attributeRows(String className, String domainId, String lang);

	AttributeRecord attributeRecord(String primaryKey, String domainId, String lang);

	List<RelationshipView> relationships(String className, String domainId, String lang);

	static List<RelationshipView> visibleRelationships(List<RelationshipView> relationships, ExecutionTarget target) {
		if (!target.testing() && target.classNames().isEmpty()) return relationships;
		return relationships.stream().filter(relation -> target.classNames().contains(relation.fromclass())
				&& target.classNames().contains(relation.toclass())).toList();
	}

	RelationshipView relationship(String relationship, String domainId, String lang);

	DeletionImpact deletionImpact(String className, User user, String lang);

	ObjectTypeView createObjectType(ObjectTypeCreate body, User user, String lang);

	ObjectTypeView updateObjectType(String className, ObjectTypeUpdate body, User user, String lang);

	ClassDeletion deleteObjectType(String className, User user, String lang);

	AttributeView createAttribute(String className, AttributeCreate body, User user, String lang);

	AttributeView updateAttribute(String className, String name, AttributeUpdate body, User user, String lang);

	List<AttributeView> setPrimaryKey(String className, String name, User user, String lang);

	void deleteAttribute(String className, String name, User user, String lang);

	RelationshipView createRelationship(RelationshipCreate body, User user, String lang);

	RelationshipView updateRelationship(String relationship, RelationshipUpdate body, User user, String lang);

	void deleteRelationship(String relationship, User user, String lang);

	FieldLabels fieldLabels(String lang);

	FormDescription objectTypeForm(FormRequest body, String domainId, String lang);

	FormDescription objectTypeInlineForm(FormRequest body, String domainId, String lang);

	FormDescription attributeForm(FormRequest body, String domainId, String lang);

	FormDescription attributeInlineForm(FormRequest body, String domainId, String lang);

	FormDescription relationshipForm(FormRequest body, String domainId, String lang);

	FormDescription objectTypeForm(FormRequest body, String domainId, String lang, boolean inline, boolean includeErrors);

	FormDescription attributeForm(FormRequest body, String domainId, String lang, boolean inline, boolean includeErrors);

	FormDescription relationshipForm(FormRequest body, String domainId, String lang, boolean includeErrors);
}

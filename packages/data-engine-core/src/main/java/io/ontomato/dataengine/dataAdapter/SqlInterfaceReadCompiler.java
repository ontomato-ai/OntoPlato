package io.ontomato.dataengine.dataAdapter;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.util.DslUtil;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Source-side SQL compilation for Interface reads.
 *
 * <p>Each Interface is compiled into a {@code UNION ALL} of its concrete implementations.
 * Identity columns distinguish rows from different concrete classes, and row/field permissions
 * are applied inside each implementation branch before the rows participate in the enclosing
 * query.</p>
 */
public final class SqlInterfaceReadCompiler {

  private SqlInterfaceReadCompiler() {
  }

  /** Dialect-specific SQL syntax used by the shared Interface compiler. */
  public interface Dialect {
    String quoteIdentifier(String identifier);

    default String physicalIdentifier(String identifier) {
      return quoteIdentifier(identifier);
    }

    default String columnReference(String alias, String quotedColumn) {
      return quoteIdentifier(alias) + "." + quotedColumn;
    }

    String stringLiteral(String value);

    String booleanLiteral(Object value);

    default String timeLiteral(Object value) {
      return stringLiteral(String.valueOf(value));
    }

    default String tableName(String className) {
      return physicalIdentifier(className);
    }

    default String junctionTable(OntologyRelation relation) {
      return physicalIdentifier(relation.linkTable());
    }

    /**
     * Typed null for unions whose engine does not infer a common type from a bare NULL.
     * Most SQL engines can use plain {@code null}.
     */
    default String nullLiteral(String type) {
      return "null";
    }

    /**
     * Compile an escaped LIKE condition. MySQL and ClickHouse override this when their escaping
     * or {@code ESCAPE} support differs from the standard form.
     */
    default String escapedLikeCondition(String column, JSONObject condition, String operator) {
      String pattern = LikePattern.of(condition, true).sql("").replace("'", "''");
      return column + " " + operator + " '" + pattern + "' escape '!'";
    }
  }

  public static void registerLogicalTypes(
      Map<String, Object> jsonRule,
      Map<String, Map<String, String>> classAttrTypeMap) {
    for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(jsonRule)) {
      Map<String, Object> logical = OntologyInterfaceRegistry.logicalClass(definition);
      Map<String, String> attrTypeMap = new HashMap<>();
      for (Object value : (List<?>) logical.getOrDefault("attrs", List.of())) {
        if (!(value instanceof Map<?, ?> attr)) continue;
        Object name = attr.get("name");
        Object type = attr.get("type");
        if (name != null && type != null) attrTypeMap.put(name.toString(), type.toString());
      }
      classAttrTypeMap.put(Objects.toString(logical.get("className")), attrTypeMap);
    }
  }

  public static boolean usesInterfaceRelationship(
      Map<String, Object> jsonRule, JSONArray objects, JSONArray relationships) {
    if (OntologyInterfaceRegistry.definitions(jsonRule).isEmpty()) return false;
    Map<Integer, String> classes = new HashMap<>();
    for (Object value : objects) {
      JSONObject object = (JSONObject) value;
      classes.put(object.getInteger("idx"), object.getString("class"));
    }
    for (Object value : relationships) {
      JSONObject relationship = (JSONObject) value;
      if (OntologyInterfaceRegistry.isInterface(jsonRule, classes.get(relationship.getInteger("from")))
          || OntologyInterfaceRegistry.isInterface(jsonRule, classes.get(relationship.getInteger("to")))) {
        return true;
      }
    }
    return false;
  }

  public static String propertyConditionsSql(
      JSONObject condition,
      Map<String, String> attrTypeMap,
      String alias,
      Dialect dialect) {
    StringBuilder sql = new StringBuilder();
    appendPropertyCondition(condition, attrTypeMap, alias, dialect, sql);
    return sql.toString();
  }

  private static void appendPropertyCondition(
      JSONObject condition,
      Map<String, String> attrTypeMap,
      String alias,
      Dialect dialect,
      StringBuilder sql) {
    if (condition == null) return;
    if (condition.getJSONArray("and") != null && !condition.getJSONArray("and").isEmpty()) {
      appendLogicalCondition(condition.getJSONArray("and"), " and ", attrTypeMap, alias, dialect, sql);
      return;
    }
    if (condition.getJSONArray("or") != null && !condition.getJSONArray("or").isEmpty()) {
      appendLogicalCondition(condition.getJSONArray("or"), " or ", attrTypeMap, alias, dialect, sql);
      return;
    }
    if (condition.getJSONArray("not") != null && !condition.getJSONArray("not").isEmpty()) {
      sql.append("(not (");
      appendPropertyCondition(DslGrammarValidator.negated(condition), attrTypeMap, alias, dialect, sql);
      sql.append("))");
      return;
    }

    String attr = condition.getString("field");
    if (attr == null || attr.isBlank()) {
      throw new DslContractViolationException(
          DslContractViolationException.Code.INVALID_GRAMMAR,
          "conditions.properties",
          "property condition requires a non-empty field and operator");
    }
    String type = attrTypeMap == null ? null : attrTypeMap.get(attr);
    String column = dialect.columnReference(
        alias, dialect.physicalIdentifier(attr));
    String operator = condition.getString("operator");
    Object rawValue = condition.get("value");
    String sqlCondition = null;

    if ("=".equals(operator) || "!=".equals(operator)) {
      if (isStringType(type)) {
        sqlCondition = column + " " + operator + " " + dialect.stringLiteral(Objects.toString(rawValue, ""));
      } else if (isNumberType(type)) {
        sqlCondition = column + " " + operator + " " + rawValue;
      } else if ("boolean".equals(type)) {
        sqlCondition = column + " " + operator + " " + dialect.booleanLiteral(rawValue);
      } else if (isTemporalType(type)) {
        sqlCondition = column + " " + operator + " " + dialect.timeLiteral(rawValue);
      }
    } else if ("like".equals(operator) || "not like".equals(operator)) {
      if (isStringType(type)) {
        if (LikePattern.escaped(condition)) {
          sqlCondition = dialect.escapedLikeCondition(column, condition, operator);
        } else {
          String value = Objects.toString(rawValue, "").trim();
          if (!value.startsWith("%") && !value.endsWith("%")) value = "%" + value + "%";
          sqlCondition = column + " " + operator + " " + dialect.stringLiteral(value);
        }
      }
    } else if (">".equals(operator) || ">=".equals(operator)
        || "<=".equals(operator) || "<".equals(operator)) {
      if (isNumberType(type)) {
        sqlCondition = column + " " + operator + " " + rawValue;
      } else if (isTemporalType(type)) {
        sqlCondition = column + " " + operator + " " + dialect.timeLiteral(rawValue);
      } else if (isStringType(type)) {
        sqlCondition = column + " " + operator + " " + dialect.stringLiteral(Objects.toString(rawValue, ""));
      }
    } else if ("between".equals(operator)) {
      JSONArray value = condition.getJSONArray("value");
      if (isNumberType(type)) {
        sqlCondition = "(" + column + " >= " + value.get(0)
            + " and " + column + " <= " + value.get(1) + ")";
      } else if (isTemporalType(type)) {
        sqlCondition = "(" + column + " >= " + dialect.timeLiteral(value.get(0))
            + " and " + column + " <= " + dialect.timeLiteral(value.get(1)) + ")";
      } else if (isStringType(type)) {
        sqlCondition = "(" + column + " >= " + dialect.stringLiteral(Objects.toString(value.get(0)))
            + " and " + column + " <= " + dialect.stringLiteral(Objects.toString(value.get(1))) + ")";
      }
    } else if ("in".equals(operator)) {
      JSONArray value = condition.getJSONArray("value");
      List<String> literals = new ArrayList<>();
      if (isStringType(type)) {
        for (Object item : value) literals.add(dialect.stringLiteral(Objects.toString(item, "")));
      } else if (isNumberType(type)) {
        for (Object item : value) literals.add(Objects.toString(item));
      } else if ("boolean".equals(type)) {
        for (Object item : value) literals.add(dialect.booleanLiteral(item));
      } else if (isTemporalType(type)) {
        for (Object item : value) literals.add(dialect.timeLiteral(item));
      }
      if (!literals.isEmpty()) sqlCondition = column + " in (" + String.join(", ", literals) + ")";
    } else if ("is".equals(operator) || "is not".equals(operator)) {
      sqlCondition = column + " " + operator + " null";
    }

    if (sqlCondition == null) {
      throw new DslContractViolationException(
          DslContractViolationException.Code.UNSUPPORTED_OPERATOR_FOR_TYPE,
          "conditions.properties",
          "operator '" + operator + "' on field '" + attr + "' of type '" + type
              + "' is not supported by the Interface compiler");
    }
    sql.append(sqlCondition);
  }

  private static void appendLogicalCondition(
      JSONArray conditions,
      String separator,
      Map<String, String> attrTypeMap,
      String alias,
      Dialect dialect,
      StringBuilder sql) {
    sql.append("(");
    for (int i = 0; i < conditions.size(); i++) {
      if (i > 0) sql.append(separator);
      JSONObject child = conditions.getJSONObject(i);
      if (child == null) {
        throw new DslContractViolationException(
            DslContractViolationException.Code.INVALID_GRAMMAR,
            "conditions.properties",
            "Logical condition entries must be objects");
      }
      appendPropertyCondition(child, attrTypeMap, alias, dialect, sql);
    }
    sql.append(")");
  }

  public static String interfaceRelationshipFrom(
      Map<String, Object> jsonRule,
      JSONArray objects,
      JSONArray relationships,
      Map<String, Map<String, String>> classAttrTypeMap,
      Dialect dialect) {
    Map<Integer, JSONObject> objectByIdx = new HashMap<>();
    List<JSONObject> orderedObjects = new ArrayList<>();
    for (Object value : objects) {
      JSONObject object = (JSONObject) value;
      objectByIdx.put(object.getInteger("idx"), object);
      orderedObjects.add(object);
    }
    if (orderedObjects.isEmpty()) {
      throw new DslContractViolationException(
          DslContractViolationException.Code.INVALID_GRAMMAR,
          "objects",
          "An Interface graph pattern requires at least one object");
    }

    JSONObject firstObject = orderedObjects.get(0);
    StringBuilder sql = new StringBuilder(identityObjectFrom(
        jsonRule,
        firstObject.getString("class"),
        firstObject.getString("variable"),
        rowPermissions(firstObject),
        classAttrTypeMap,
        dialect));
    for (int i = 1; i < orderedObjects.size(); i++) {
      JSONObject object = orderedObjects.get(i);
      sql.append(" inner join ")
          .append(identityObjectFrom(
              jsonRule,
              object.getString("class"),
              object.getString("variable"),
              rowPermissions(object),
              classAttrTypeMap,
              dialect))
          .append(" on 1=1");
    }
    for (int i = 0; i < relationships.size(); i++) {
      JSONObject relationship = relationships.getJSONObject(i);
      JSONObject fromObject = objectByIdx.get(relationship.getInteger("from"));
      JSONObject toObject = objectByIdx.get(relationship.getInteger("to"));
      if (fromObject == null || toObject == null) {
        throw new DslContractViolationException(
            DslContractViolationException.Code.INVALID_GRAMMAR,
            "relationship[" + i + "]",
            "Relationship endpoints must identify graph objects");
      }
      String virtual = "__if_rel_" + i;
      sql.append(" inner join ")
          .append(interfaceRelationshipEdgeSql(
              jsonRule, fromObject, toObject, relationship, i, dialect))
          .append(" as ").append(dialect.quoteIdentifier(virtual))
          .append(" on ")
          .append(dialect.columnReference(
              fromObject.getString("variable"), dialect.quoteIdentifier("__ontomato_class")))
          .append(" = ").append(dialect.columnReference(
              virtual, dialect.quoteIdentifier("__from_class")))
          .append(" and ")
          .append(dialect.columnReference(
              fromObject.getString("variable"), dialect.quoteIdentifier("__ontomato_key")))
          .append(" = ").append(dialect.columnReference(
              virtual, dialect.quoteIdentifier("__from_key")))
          .append(" and ")
          .append(dialect.columnReference(
              toObject.getString("variable"), dialect.quoteIdentifier("__ontomato_class")))
          .append(" = ").append(dialect.columnReference(
              virtual, dialect.quoteIdentifier("__to_class")))
          .append(" and ")
          .append(dialect.columnReference(
              toObject.getString("variable"), dialect.quoteIdentifier("__ontomato_key")))
          .append(" = ").append(dialect.columnReference(
              virtual, dialect.quoteIdentifier("__to_key")));
    }
    return sql.toString();
  }

  public static String interfaceRelationshipEdgeSql(
      Map<String, Object> jsonRule,
      JSONObject fromObject,
      JSONObject toObject,
      JSONObject relationship,
      int relationshipIndex,
      Dialect dialect) {
    String fromClass = fromObject.getString("class");
    String toClass = toObject.getString("class");
    boolean fromIsInterface = OntologyInterfaceRegistry.isInterface(jsonRule, fromClass);
    boolean toIsInterface = OntologyInterfaceRegistry.isInterface(jsonRule, toClass);
    if (!fromIsInterface && !toIsInterface) {
      throw new DslContractViolationException(
          DslContractViolationException.Code.INVALID_GRAMMAR,
          "relationship",
          "An Interface relationship requires at least one Interface endpoint");
    }
    Map<String, Object> fromDefinition = fromIsInterface
        ? OntologyInterfaceRegistry.definition(jsonRule, fromClass) : null;
    Map<String, Object> toDefinition = toIsInterface
        ? OntologyInterfaceRegistry.definition(jsonRule, toClass) : null;

    @SuppressWarnings("unchecked")
    Map<String, Object> concreteRelationships =
        (Map<String, Object>) jsonRule.get("relationship_rule");
    List<String> branches = new ArrayList<>();
    JSONArray contractNames = relationship.getJSONArray("type");
    String lastInterfaceName = fromIsInterface ? fromClass : toClass;
    for (Object contractValue : contractNames) {
      String contractName = contractValue.toString();
      boolean declaredOnFrom =
          OntologyInterfaceRegistry.relationshipContract(fromDefinition, contractName) != null;
      boolean declaredOnTo =
          OntologyInterfaceRegistry.relationshipContract(toDefinition, contractName) != null;
      if (declaredOnFrom && declaredOnTo) {
        throw new DslContractViolationException(
            DslContractViolationException.Code.INVALID_GRAMMAR,
            "relationship.type",
            "Interface relationship [" + contractName + "] is declared on both endpoints");
      }
      if (!declaredOnFrom && !declaredOnTo) {
        throw new DslContractViolationException(
            DslContractViolationException.Code.INVALID_GRAMMAR,
            "relationship.type",
            "Unknown Interface relationship [" + contractName + "] on "
                + (fromIsInterface && toIsInterface
                    ? fromClass + " / " + toClass : lastInterfaceName));
      }
      boolean interfaceIsFrom = declaredOnFrom;
      String interfaceName = interfaceIsFrom ? fromClass : toClass;
      Map<String, Object> ownerDefinition = interfaceIsFrom ? fromDefinition : toDefinition;
      Map<String, Object> contract = OntologyInterfaceRegistry.relationshipContract(ownerDefinition, contractName);
      boolean incoming = OntologyInterfaceRegistry.relationshipIncoming(contract);
      String concreteDslClass = interfaceIsFrom ? toClass : fromClass;
      lastInterfaceName = interfaceName;
      for (Map<String, Object> implementation :
          OntologyInterfaceRegistry.implementations(jsonRule, interfaceName)) {
        Map<String, Object> mapping =
            OntologyInterfaceRegistry.relationshipMapping(implementation, contractName);
        if (mapping == null) continue;
        String concreteInterfaceClass = Objects.toString(implementation.get("className"), null);
        String concreteTargetClass = Objects.toString(mapping.get("targetClass"), null);
        if (!OntologyInterfaceRegistry.isInterface(jsonRule, concreteDslClass)
            && !Objects.equals(concreteDslClass, concreteTargetClass)) {
          continue;
        }
        String relationName = Objects.toString(mapping.get("relation"), null);
        Object raw = concreteRelationships.get(relationName);
        if (raw == null) {
          throw new IllegalStateException("Mapped Interface relationship is missing: " + relationName);
        }
        OntologyRelation relation = OntologyRelation.of(
            relationName, raw, "relationship_rule[" + relationName + "]");
        if (!relation.usesKeyFields()) {
          throw new DslContractViolationException(
              DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
              "relationship[" + relationName + "]",
              "Interface relationship [" + relationName + "] cannot be traversed by this source");
        }

        String physicalSourceClass = incoming ? concreteTargetClass : concreteInterfaceClass;
        String physicalTargetClass = incoming ? concreteInterfaceClass : concreteTargetClass;
        if (!Objects.equals(relation.fromClass(), physicalSourceClass)
            || !Objects.equals(relation.toClass(), physicalTargetClass)) {
          throw new DslContractViolationException(
              DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
              "relationship[" + relationName + "]",
              "Mapped Interface relationship endpoints do not match the declared direction");
        }

        String sourceAlias = "__if_from_" + relationshipIndex + "_" + branches.size();
        String targetAlias = "__if_to_" + relationshipIndex + "_" + branches.size();
        String sourceTable = dialect.tableName(physicalSourceClass)
            + " as " + dialect.quoteIdentifier(sourceAlias);
        String targetTable = dialect.tableName(physicalTargetClass)
            + " as " + dialect.quoteIdentifier(targetAlias);
        String sourceKey = dialect.columnReference(
            sourceAlias,
            dialect.physicalIdentifier(DslUtil.getPrimaryKey(
                classDefinition(jsonRule, physicalSourceClass))));
        String targetKey = dialect.columnReference(
            targetAlias,
            dialect.physicalIdentifier(DslUtil.getPrimaryKey(
                classDefinition(jsonRule, physicalTargetClass))));
        String interfaceKey = incoming ? targetKey : sourceKey;
        String counterpartKey = incoming ? sourceKey : targetKey;
        String fromClassExpr = interfaceIsFrom ? concreteInterfaceClass : concreteTargetClass;
        String toClassExpr = interfaceIsFrom ? concreteTargetClass : concreteInterfaceClass;
        String fromKey = interfaceIsFrom ? interfaceKey : counterpartKey;
        String toKey = interfaceIsFrom ? counterpartKey : interfaceKey;
        String select = "select " + dialect.stringLiteral(fromClassExpr) + " as "
            + dialect.quoteIdentifier("__from_class") + ", "
            + fromKey + " as " + dialect.quoteIdentifier("__from_key") + ", "
            + dialect.stringLiteral(toClassExpr) + " as "
            + dialect.quoteIdentifier("__to_class") + ", "
            + toKey + " as " + dialect.quoteIdentifier("__to_key");
        String from;
        if (relation.junction()) {
          String linkAlias = "__if_link_" + relationshipIndex + "_" + branches.size();
          from = sourceTable
              + " inner join " + dialect.junctionTable(relation) + " as "
              + dialect.quoteIdentifier(linkAlias)
              + " on " + dialect.columnReference(
                  sourceAlias, dialect.physicalIdentifier(relation.fromField()))
              + " = " + dialect.columnReference(
                  linkAlias, dialect.physicalIdentifier(relation.linkTableFromField()))
              + " inner join " + targetTable
              + " on " + dialect.columnReference(
                  targetAlias, dialect.physicalIdentifier(relation.toField()))
              + " = " + dialect.columnReference(
                  linkAlias, dialect.physicalIdentifier(relation.linkTableToField()));
        } else {
          from = sourceTable + " inner join " + targetTable
              + " on " + dialect.columnReference(
                  sourceAlias, dialect.physicalIdentifier(relation.fromField()))
              + " = " + dialect.columnReference(
                  targetAlias, dialect.physicalIdentifier(relation.toField()));
        }
        branches.add(select + " from " + from);
      }
    }
    if (branches.isEmpty()) {
      throw new DslContractViolationException(
          DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
          "relationship",
          "No concrete relationships satisfy Interface relationship on " + lastInterfaceName);
    }
    return "(\n" + String.join("\nunion all\n", branches) + "\n)";
  }

  public static String identityObjectFrom(
      Map<String, Object> jsonRule,
      String className,
      String alias,
      JSONObject rowPermissions,
      Map<String, Map<String, String>> classAttrTypeMap,
      Dialect dialect) {
    if (OntologyInterfaceRegistry.isInterface(jsonRule, className)) {
      return objectFrom(jsonRule, className, alias, rowPermissions, classAttrTypeMap, dialect);
    }
    Map<String, Object> classDef = classDefinition(jsonRule, className);
    String sourceAlias = "source_table";
    String quotedSourceAlias = dialect.quoteIdentifier(sourceAlias);
    return "(select " + dialect.stringLiteral(className) + " as "
        + dialect.quoteIdentifier("__ontomato_class") + ", "
        + dialect.columnReference(
            sourceAlias, dialect.physicalIdentifier(DslUtil.getPrimaryKey(classDef)))
        + " as " + dialect.quoteIdentifier("__ontomato_key")
        + ", " + quotedSourceAlias + ".* from "
        + dialect.tableName(className) + " as " + quotedSourceAlias + ") as "
        + dialect.quoteIdentifier(alias);
  }

  public static String objectFrom(
      Map<String, Object> jsonRule,
      String className,
      String alias,
      JSONObject rowPermissions,
      Map<String, Map<String, String>> classAttrTypeMap,
      Dialect dialect) {
    Map<String, Object> definition = OntologyInterfaceRegistry.definition(jsonRule, className);
    if (definition == null) {
      return dialect.tableName(className) + " as " + dialect.quoteIdentifier(alias);
    }
    List<Map<String, Object>> implementations =
        OntologyInterfaceRegistry.implementations(jsonRule, className);
    if (implementations.isEmpty()) {
      throw new DslContractViolationException(
          DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
          "objects[" + alias + "].class",
          "Interface [" + className + "] has no readable implementations");
    }

    Map<String, Map<String, Object>> classes = classesByName(jsonRule);
    List<String> branches = new ArrayList<>();
    int branchIndex = 0;
    for (Map<String, Object> implementation : implementations) {
      String concreteClass = Objects.toString(implementation.get("className"), null);
      Map<String, Object> classDef = classes.get(concreteClass);
      if (classDef == null) {
        throw new IllegalStateException("Interface implementation class is missing: " + concreteClass);
      }
      String branchAlias = "__if_impl_" + branchIndex++;
      @SuppressWarnings("unchecked")
      Map<String, Object> mappings = implementation.get("attributes") instanceof Map<?, ?> map
          ? (Map<String, Object>) map : Map.of();
      boolean hasDetailMetadata =
          implementation.containsKey(OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES);
      Set<String> detailAttributes = implementation.get(
          OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES) instanceof List<?> values
          ? values.stream().map(Objects::toString).collect(Collectors.toSet()) : Set.of();
      List<String> columns = new ArrayList<>();
      columns.add(dialect.stringLiteral(className) + " as "
          + dialect.quoteIdentifier("__ontomato_interface"));
      columns.add(dialect.stringLiteral(concreteClass) + " as "
          + dialect.quoteIdentifier("__ontomato_class"));
      columns.add(dialect.columnReference(
          branchAlias, dialect.physicalIdentifier(DslUtil.getPrimaryKey(classDef)))
          + " as " + dialect.quoteIdentifier("__ontomato_key"));
      for (Object value : (List<?>) definition.getOrDefault("attrs", List.of())) {
        @SuppressWarnings("unchecked")
        Map<String, Object> attr = (Map<String, Object>) value;
        String interfaceAttr = Objects.toString(attr.get("name"));
        Object mapped = mappings.get(interfaceAttr);
        String expression = mapped == null
            ? dialect.nullLiteral(Objects.toString(attr.get("type"), null))
            : dialect.columnReference(
                branchAlias, dialect.physicalIdentifier(mapped.toString()));
        columns.add(expression + " as " + dialect.quoteIdentifier(interfaceAttr));
        boolean detailVisible = !hasDetailMetadata || detailAttributes.contains(interfaceAttr);
        String visibleExpression = detailVisible
            ? expression
            : dialect.nullLiteral(Objects.toString(attr.get("type"), null));
        columns.add(visibleExpression + " as "
            + dialect.quoteIdentifier(
                OntologyInterfaceRegistry.INTERFACE_DETAIL_PREFIX + interfaceAttr));
      }

      String branch = "select " + String.join(", ", columns)
          + " from " + dialect.tableName(concreteClass) + " as "
          + dialect.quoteIdentifier(branchAlias);
      JSONObject branchRule = rowPermissions == null ? null : rowPermissions.getJSONObject(concreteClass);
      if (branchRule != null) {
        branch += " where " + propertyConditionsSql(
            branchRule, classAttrTypeMap.get(concreteClass), branchAlias, dialect);
      }
      branches.add(branch);
    }
    return "(\n" + String.join("\nunion all\n", branches) + "\n) as "
        + dialect.quoteIdentifier(alias);
  }

  public static JSONObject rowPermissions(JSONObject object) {
    JSONObject conditions = object == null ? null : object.getJSONObject("conditions");
    if (conditions == null) return null;
    Object raw = conditions.get(OntologyInterfaceRegistry.INTERFACE_ROW_PERMISSIONS);
    if (raw instanceof JSONObject json) return json;
    return raw instanceof Map<?, ?> map ? JSONObject.from(map) : null;
  }

  public static Map<String, Object> classDefinition(
      Map<String, Object> jsonRule, String className) {
    Map<String, Object> definition = classesByName(jsonRule).get(className);
    if (definition == null) throw new IllegalStateException("Unknown ontology class: " + className);
    return definition;
  }

  @SuppressWarnings("unchecked")
  public static Map<String, Map<String, Object>> classesByName(Map<String, Object> jsonRule) {
    Map<String, Map<String, Object>> classes = new HashMap<>();
    for (Object value : (List<?>) jsonRule.getOrDefault("classDef", List.of())) {
      if (!(value instanceof Map<?, ?> raw)) continue;
      Map<String, Object> definition = (Map<String, Object>) raw;
      classes.put(Objects.toString(definition.get("className")), definition);
    }
    return classes;
  }

  public static boolean isInterfaceAttribute(
      Map<String, Object> jsonRule, String className, String fieldName) {
    Map<String, Object> definition = OntologyInterfaceRegistry.definition(jsonRule, className);
    if (definition == null || !(definition.get("attrs") instanceof List<?> attrs)) return false;
    for (Object value : attrs) {
      if (value instanceof Map<?, ?> attr && fieldName.equals(attr.get("name"))) return true;
    }
    return false;
  }

  public static boolean referencesInterface(Object value, Map<String, Object> jsonRule) {
    if (value instanceof Map<?, ?> map) {
      Object className = map.get("class");
      if (className instanceof String name && OntologyInterfaceRegistry.isInterface(jsonRule, name)) {
        return true;
      }
      for (Object child : map.values()) {
        if (referencesInterface(child, jsonRule)) return true;
      }
    } else if (value instanceof Iterable<?> items) {
      for (Object child : items) {
        if (referencesInterface(child, jsonRule)) return true;
      }
    }
    return false;
  }

  private static boolean isStringType(String type) {
    return "varchar".equals(type) || "text".equals(type) || "vector".equals(type);
  }

  private static boolean isNumberType(String type) {
    return "int".equals(type) || "long".equals(type)
        || "float".equals(type) || "double".equals(type);
  }

  private static boolean isTemporalType(String type) {
    return "date".equals(type) || "timestamp".equals(type) || "datetime".equals(type);
  }
}

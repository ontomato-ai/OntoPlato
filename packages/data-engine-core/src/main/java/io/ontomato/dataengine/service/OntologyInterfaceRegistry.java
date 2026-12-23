package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Parameter;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Read-only view over Interface contracts stored in the domain ontomap.
 *
 * <p>The Interface definition is deliberately separate from {@code classDef}: concrete classes keep
 * their existing physical mapping contract, while this registry joins classes, Interface definitions,
 * and implementation mappings for the read-side compiler.</p>
 */
public final class OntologyInterfaceRegistry {

  public static final String INTERFACE_DEFS = "interfaceDefs";
  public static final String INTERFACE_IMPLEMENTATIONS = "interfaceImplementations";
  public static final String INTERFACE_LIST = "interfaceList";
  public static final String ACTION_DEFS = "actionDefs";
  public static final String ACTION_MAPPINGS = "actions";
  public static final String RELATIONSHIP_DIRECTION_OUTGOING = "outgoing";
  public static final String RELATIONSHIP_DIRECTION_INCOMING = "incoming";
  /** Internal DSL annotation carrying one row predicate per concrete Interface implementation. */
  public static final String INTERFACE_ROW_PERMISSIONS = "__ontomato_interface_rows";
  /** Per-implementation projection metadata used by adapters to mask detail values independently. */
  public static final String INTERFACE_DETAIL_ATTRIBUTES = "__ontomato_detail_attributes";
  public static final String INTERFACE_DETAIL_PREFIX = "__ontomato_visible_";
  public record ActionReference(String interfaceName, String actionName, String className) {}

  private OntologyInterfaceRegistry() {
  }

  public static boolean isInterface(Map<String, Object> rule, String name) {
    return definition(rule, name) != null;
  }

  @SuppressWarnings("unchecked")
  public static Map<String, Object> definition(Map<String, Object> rule, String name) {
    if (rule == null || name == null) return null;
    for (Map<String, Object> definition : definitions(rule)) {
      if (name.equals(definition.get("name"))) return definition;
    }
    return null;
  }

  @SuppressWarnings("unchecked")
  public static List<Map<String, Object>> definitions(Map<String, Object> rule) {
    if (rule == null || !(rule.get(INTERFACE_DEFS) instanceof List<?> values)) return List.of();
    return values.stream().filter(Map.class::isInstance).map(value -> (Map<String, Object>) value).toList();
  }

  @SuppressWarnings("unchecked")
  public static List<Map<String, Object>> implementations(Map<String, Object> rule, String interfaceName) {
    if (rule == null || interfaceName == null || !(rule.get(INTERFACE_IMPLEMENTATIONS) instanceof List<?> values)) {
      return List.of();
    }
    return values.stream()
        .filter(Map.class::isInstance)
        .map(value -> (Map<String, Object>) value)
        .filter(value -> interfaceName.equals(value.get("interface")))
        .toList();
  }

  @SuppressWarnings("unchecked")
  public static Map<String, Object> implementation(Map<String, Object> rule, String interfaceName, String className) {
    for (Map<String, Object> value : implementations(rule, interfaceName)) {
      if (className.equals(value.get("className"))) return value;
    }
    return null;
  }

  /**
   * Build the logical class shape consumed by adapter Interface union compilation.
   * Identity columns are added by the adapter compiler, not by this synthetic definition.
   */
  @SuppressWarnings("unchecked")
  public static Map<String, Object> logicalClass(Map<String, Object> definition) {
    Map<String, Object> result = new LinkedHashMap<>();
    result.put("className", definition.get("name"));
    result.put("showName", definition.get("showName"));
    result.put("classDesc", definition.get("desc"));
    result.put("interfaceName", definition.get("name"));
    result.put("interfaceRelationships", definition.getOrDefault("relationships", List.of()));
    List<Object> attrs = new ArrayList<>();
    if (definition.get("attrs") instanceof List<?> declared) attrs.addAll(declared);
    attrs.add(Map.of("name", "__ontomato_interface", "showName", "Interface",
        "attrDesc", "Interface contract", "type", "varchar", "enable", true));
    attrs.add(Map.of("name", "__ontomato_class", "showName", "Concrete class",
        "attrDesc", "Concrete implementation class", "type", "varchar", "enable", true));
    attrs.add(Map.of("name", "__ontomato_key", "showName", "Concrete key",
        "attrDesc", "Concrete implementation primary key", "type", "varchar", "enable", true));
    result.put("attrs", attrs);
    return result;
  }

  public static Map<String, Object> logicalClass(
      Map<String, Object> rule, Map<String, Object> definition) {
    Map<String, Object> result = logicalClass(definition);
    result.put("implementations", implementations(rule, text(definition.get("name"))));
    return result;
  }

  /**
   * Concrete class definitions plus logical Interface definitions for read-side validation and
   * lineage. Data adapters still receive the original concrete {@code classDef}.
   */
  @SuppressWarnings("unchecked")
  public static List<Map<String, Object>> readTypes(Map<String, Object> rule) {
    List<Map<String, Object>> result = new ArrayList<>();
    if (rule != null && rule.get("classDef") instanceof List<?> classes) {
      for (Object value : classes) {
        if (value instanceof Map<?, ?> raw) result.add(castMap(raw));
      }
    }
    for (Map<String, Object> definition : definitions(rule)) result.add(logicalClass(rule, definition));
    return result;
  }

  public static String contractHash(Map<String, Object> definition) {
    JSONObject canonical = new JSONObject();
    canonical.put("name", definition.get("name"));
    canonical.put("attrs", canonicalAttributes(definition.get("attrs")));
    canonical.put("relationships", canonicalRelationships(definition.get("relationships")));
    canonical.put("actions", canonicalActions(definition.get(ACTION_DEFS)));
    return hash(canonical);
  }

  private static String hash(JSONObject canonical) {
    try {
      byte[] digest = MessageDigest.getInstance("SHA-256")
          .digest(JSON.toJSONString(canonical).getBytes(StandardCharsets.UTF_8));
      StringBuilder result = new StringBuilder("sha256:");
      for (byte value : digest) result.append(String.format("%02x", value));
      return result.toString();
    } catch (NoSuchAlgorithmException error) {
      throw new IllegalStateException("SHA-256 is unavailable", error);
    }
  }

  @SuppressWarnings("unchecked")
  public static Map<String, Object> relationshipContract(Map<String, Object> definition, String relationshipName) {
    if (definition == null || relationshipName == null || !(definition.get("relationships") instanceof List<?> values)) {
      return null;
    }
    for (Object value : values) {
      if (!(value instanceof Map<?, ?> raw)) continue;
      Map<String, Object> relationship = castMap(raw);
      if (relationshipName.equals(relationship.get("name"))) return relationship;
    }
    return null;
  }

  public static String normalizeRelationshipDirection(String value) {
    String direction = text(value);
    if (direction == null || RELATIONSHIP_DIRECTION_OUTGOING.equalsIgnoreCase(direction)) {
      return RELATIONSHIP_DIRECTION_OUTGOING;
    }
    if (RELATIONSHIP_DIRECTION_INCOMING.equalsIgnoreCase(direction)) {
      return RELATIONSHIP_DIRECTION_INCOMING;
    }
    return null;
  }

  public static String relationshipDirection(Map<String, Object> relationship) {
    String direction = normalizeRelationshipDirection(
        relationship == null ? null : text(relationship.get("direction")));
    return direction == null ? RELATIONSHIP_DIRECTION_OUTGOING : direction;
  }

  public static boolean relationshipIncoming(Map<String, Object> relationship) {
    return RELATIONSHIP_DIRECTION_INCOMING.equals(relationshipDirection(relationship));
  }

  @SuppressWarnings("unchecked")
  public static Map<String, Object> relationshipMapping(
      Map<String, Object> implementation, String relationshipName) {
    if (implementation == null || !(implementation.get("relationships") instanceof Map<?, ?> mappings)) return null;
    Object raw = mappings.get(relationshipName);
    return raw instanceof Map<?, ?> map ? castMap(map) : null;
  }

  /**
   * Validate the model-only portion of Interface definitions. Deployment routing and adapter
   * capabilities are validated by AdminService, which owns BusinessConfig and DataAdapterRegistry.
   */
  public static void validate(Map<String, Object> rule) {
    if (rule == null) throw new IllegalArgumentException("Ontology rule is required");
    Map<String, Map<String, Object>> classes = classesByName(rule);
    Map<String, Map<String, Object>> interfaces = new LinkedHashMap<>();
    Set<String> allNames = new HashSet<>(classes.keySet());

    for (Map<String, Object> definition : definitions(rule)) {
      String name = text(definition.get("name"));
      if (name == null) throw new IllegalArgumentException("Interface name is required");
      if (!allNames.add(name)) throw new IllegalArgumentException("Duplicate type name: " + name);
      interfaces.put(name, definition);
      validateAttributes(definition, name);
    }
    for (Map<String, Object> definition : interfaces.values()) {
      String name = text(definition.get("name"));
      validateRelationships(definition, name, classes, interfaces);
      validateActionDefs(definition, name);
      definition.put("contractHash", contractHash(definition));
    }

    JSONArray interfaceList = new JSONArray();
    interfaceList.addAll(interfaces.keySet());
    rule.put(INTERFACE_LIST, interfaceList);

    Set<String> seenImplementations = new HashSet<>();
    for (Map<String, Object> implementation : rawImplementations(rule)) {
      String interfaceName = text(implementation.get("interface"));
      String className = text(implementation.get("className"));
      if (interfaceName == null || className == null) {
        throw new IllegalArgumentException("Interface implementation requires interface and className");
      }
      Map<String, Object> definition = interfaces.get(interfaceName);
      Map<String, Object> classDef = classes.get(className);
      if (definition == null) throw new IllegalArgumentException("Unknown Interface implementation: " + interfaceName);
      if (classDef == null) throw new IllegalArgumentException("Unknown Interface implementation class: " + className);
      String key = interfaceName + "\0" + className;
      if (!seenImplementations.add(key)) {
        throw new IllegalArgumentException("Duplicate Interface implementation: " + interfaceName + " <- " + className);
      }
      validateAttributeMappings(definition, classDef, implementation);
      validateRelationshipMappings(rule, definition, implementation, interfaces, classes);
      validateActionMappings(definition, implementation);
      implementation.put("contractHash", contractHash(definition));
    }
  }

  @SuppressWarnings("unchecked")
  public static List<Map<String, Object>> actionDefs(Map<String, Object> definition) {
    if (definition == null || !(definition.get(ACTION_DEFS) instanceof List<?> values)) return List.of();
    return values.stream().filter(Map.class::isInstance).map(value -> castMap((Map<?, ?>) value)).toList();
  }

  public static Map<String, Object> actionDef(Map<String, Object> definition, String actionName) {
    if (actionName == null) return null;
    for (Map<String, Object> action : actionDefs(definition)) {
      if (actionName.equals(text(action.get("name")))) return action;
    }
    return null;
  }

  @SuppressWarnings("unchecked")
  public static List<Map<String, Object>> actionParameters(Map<String, Object> actionDef) {
    if (actionDef == null || !(actionDef.get("parameters") instanceof List<?> values)) return List.of();
    return values.stream().filter(Map.class::isInstance).map(value -> castMap((Map<?, ?>) value)).toList();
  }

  public static String actionMapping(Map<String, Object> implementation, String actionName) {
    if (implementation == null || actionName == null
        || !(implementation.get(ACTION_MAPPINGS) instanceof Map<?, ?> mappings)) return null;
    Object raw = mappings.get(actionName);
    if (raw instanceof Map<?, ?> mapping) raw = mapping.get("actionId");
    return text(raw);
  }

  /** Every Interface action mapping that still points at the given concrete Action ID. */
  public static List<ActionReference> actionReferences(Map<String, Object> rule, String actionId) {
    if (rule == null || actionId == null || !(rule.get(INTERFACE_IMPLEMENTATIONS) instanceof List<?> values)) {
      return List.of();
    }
    List<ActionReference> references = new ArrayList<>();
    for (Object value : values) {
      if (!(value instanceof Map<?, ?> raw)) continue;
      Map<String, Object> implementation = castMap(raw);
      String interfaceName = text(implementation.get("interface"));
      String className = text(implementation.get("className"));
      if (interfaceName == null || className == null
          || !(implementation.get(ACTION_MAPPINGS) instanceof Map<?, ?> mappings)) continue;
      for (Object key : mappings.keySet()) {
        String actionName = text(key);
        if (actionName != null && actionId.equals(actionMapping(implementation, actionName))) {
          references.add(new ActionReference(interfaceName, actionName, className));
        }
      }
    }
    return references;
  }

  private static void validateAttributes(Map<String, Object> definition, String interfaceName) {
    if (!(definition.get("attrs") instanceof List<?> attrs) || attrs.isEmpty()) {
      throw new IllegalArgumentException("Interface requires at least one attribute: " + interfaceName);
    }
    Set<String> names = new HashSet<>();
    for (Object value : attrs) {
      if (!(value instanceof Map<?, ?> raw)) throw new IllegalArgumentException("Invalid Interface attribute: " + interfaceName);
      Map<String, Object> attr = castMap(raw);
      String name = text(attr.get("name"));
      String type = OntologyModelService.normalizeAttributeType(text(attr.get("type")));
      if (name == null || !names.add(name)) {
        throw new IllegalArgumentException("Interface attribute name is missing or duplicated: " + interfaceName + "." + name);
      }
      if (name.startsWith("__ontomato_")) {
        throw new IllegalArgumentException("Interface attribute uses a reserved name: " + interfaceName + "." + name);
      }
      if (type == null || !OntologyModelService.ATTRIBUTE_TYPES.contains(type)) {
        throw new IllegalArgumentException("Unsupported Interface attribute type: " + interfaceName + "." + name + " = " + attr.get("type"));
      }
      attr.put("type", type);
    }
  }

  private static void validateRelationships(
      Map<String, Object> definition,
      String interfaceName,
      Map<String, Map<String, Object>> classes,
      Map<String, Map<String, Object>> interfaces) {
    if (!(definition.get("relationships") instanceof List<?> relationships)) return;
    Set<String> names = new HashSet<>();
    for (Object value : relationships) {
      if (!(value instanceof Map<?, ?> raw)) throw new IllegalArgumentException("Invalid Interface relationship: " + interfaceName);
      Map<String, Object> relationship = castMap(raw);
      String name = text(relationship.get("name"));
      if (name == null || !names.add(name)) {
        throw new IllegalArgumentException("Interface relationship name is missing or duplicated: " + interfaceName + "." + name);
      }
      if (!(relationship.get("target") instanceof Map<?, ?> targetRaw)) {
        throw new IllegalArgumentException("Interface relationship target is required: " + interfaceName + "." + name);
      }
      Map<String, Object> target = castMap(targetRaw);
      String kind = text(target.get("kind"));
      String targetName = text(target.get("name"));
      if (!Set.of("class", "interface").contains(kind)) {
        throw new IllegalArgumentException("Interface relationship target kind must be class or interface: " + interfaceName + "." + name);
      }
      if ("class".equals(kind) && !classes.containsKey(targetName)
          || "interface".equals(kind) && !interfaces.containsKey(targetName)) {
        throw new IllegalArgumentException("Interface relationship target is not defined: " + interfaceName + "." + name + " -> " + targetName);
      }
      String rawDirection = text(relationship.get("direction"));
      if (rawDirection != null && normalizeRelationshipDirection(rawDirection) == null) {
        throw new IllegalArgumentException("Interface relationship direction must be outgoing or incoming: "
            + interfaceName + "." + name + " = " + rawDirection);
      }
    }
  }

  private static void validateActionDefs(Map<String, Object> definition, String interfaceName) {
    if (!(definition.get(ACTION_DEFS) instanceof List<?> actions)) return;
    Set<String> names = new HashSet<>();
    for (Object value : actions) {
      if (!(value instanceof Map<?, ?> raw)) {
        throw new IllegalArgumentException("Invalid Interface action definition: " + interfaceName);
      }
      Map<String, Object> action = castMap(raw);
      String name = text(action.get("name"));
      if (name == null || !names.add(name)) {
        throw new IllegalArgumentException("Interface action name is missing or duplicated: " + interfaceName + "." + name);
      }
      if (!(action.get("parameters") instanceof List<?> parameters) || parameters.isEmpty()) {
        throw new IllegalArgumentException("Interface action requires parameters beginning with objectKey: "
            + interfaceName + "." + name);
      }
      Set<String> parameterNames = new HashSet<>();
      for (int i = 0; i < parameters.size(); i++) {
        if (!(parameters.get(i) instanceof Map<?, ?> parameterRaw)) {
          throw new IllegalArgumentException("Invalid Interface action parameter: " + interfaceName + "." + name);
        }
        Map<String, Object> parameter = castMap(parameterRaw);
        String parameterName = text(parameter.get("name"));
        String parameterType = text(parameter.get("type"));
        if (parameterName == null || !parameterNames.add(parameterName)) {
          throw new IllegalArgumentException("Interface action parameter name is missing or duplicated: "
              + interfaceName + "." + name + "." + parameterName);
        }
        if (i == 0 && (!"objectKey".equals(parameterName) || !Parameter.TYPE_STRING.equals(parameterType))) {
          throw new IllegalArgumentException("Interface action first parameter must be objectKey of type "
              + Parameter.TYPE_STRING + ": " + interfaceName + "." + name);
        }
        if (!interfaceActionParameterType(parameterType)) {
          throw new IllegalArgumentException("Unsupported Interface action parameter type: "
              + interfaceName + "." + name + "." + parameterName + " = " + parameterType);
        }
      }
    }
  }

  private static boolean interfaceActionParameterType(String type) {
    if (type == null || Parameter.TYPE_FILE.equals(type)) return false;
    return Parameter.TYPES.contains(type);
  }

  @SuppressWarnings("unchecked")
  private static void validateAttributeMappings(
      Map<String, Object> definition,
      Map<String, Object> classDef,
      Map<String, Object> implementation) {
    Object rawMappings = implementation.get("attributes");
    Map<String, Object> mappings = rawMappings instanceof Map<?, ?> map ? castMap(map) : Map.of();
    Map<String, Map<String, Object>> classAttrs = attributesByName(classDef);
    for (Object value : (List<?>) definition.getOrDefault("attrs", List.of())) {
      Map<String, Object> attr = castMap((Map<?, ?>) value);
      String interfaceAttr = text(attr.get("name"));
      Object mapped = mappings.get(interfaceAttr);
      if (Boolean.TRUE.equals(attr.get("required")) && text(mapped) == null) {
        throw new IllegalArgumentException("Required Interface attribute is not mapped: "
            + definition.get("name") + "." + interfaceAttr + " <- " + classDef.get("className"));
      }
      if (mapped == null) continue;
      String classAttr = text(mapped);
      Map<String, Object> target = classAttrs.get(classAttr);
      if (target == null || Boolean.FALSE.equals(target.get("enable"))) {
        throw new IllegalArgumentException("Interface attribute maps to an unknown or disabled class attribute: "
            + classDef.get("className") + "." + classAttr);
      }
      String interfaceType = OntologyModelService.normalizeAttributeType(text(attr.get("type")));
      String classType = OntologyModelService.normalizeAttributeType(text(target.get("type")));
      if (!Objects.equals(interfaceType, classType)) {
        throw new IllegalArgumentException("Interface attribute type mismatch: "
            + definition.get("name") + "." + interfaceAttr + " is " + interfaceType
            + ", but " + classDef.get("className") + "." + classAttr + " is " + classType);
      }
    }
  }

  private static void validateRelationshipMappings(
      Map<String, Object> rule,
      Map<String, Object> definition,
      Map<String, Object> implementation,
      Map<String, Map<String, Object>> interfaces,
      Map<String, Map<String, Object>> classes) {
    Map<String, Object> contracts = new LinkedHashMap<>();
    if (definition.get("relationships") instanceof List<?> values) {
      for (Object value : values) {
        if (!(value instanceof Map<?, ?> raw)) continue;
        Map<String, Object> contract = castMap(raw);
        String name = text(contract.get("name"));
        if (name != null) contracts.put(name, contract);
      }
    }
    Map<String, Object> mappings = implementation.get("relationships") instanceof Map<?, ?> raw
        ? castMap(raw) : Map.of();
    for (String name : mappings.keySet()) {
      if (!contracts.containsKey(name)) {
        throw new IllegalArgumentException("Unknown Interface relationship mapping: "
            + definition.get("name") + "." + name);
      }
    }
    for (Map.Entry<String, Object> entry : contracts.entrySet()) {
      String name = entry.getKey();
      Map<String, Object> contract = castMap((Map<?, ?>) entry.getValue());
      Object rawMapping = mappings.get(name);
      if (rawMapping == null) {
        if (Boolean.TRUE.equals(contract.get("required"))) {
          throw new IllegalArgumentException("Required Interface relationship is not mapped: "
              + definition.get("name") + "." + name + " <- " + implementation.get("className"));
        }
        continue;
      }
      if (!(rawMapping instanceof Map<?, ?> mappingRaw)) {
        throw new IllegalArgumentException("Interface relationship mapping must be an object: "
            + definition.get("name") + "." + name);
      }
      Map<String, Object> mapping = castMap(mappingRaw);
      String relation = text(mapping.get("relation"));
      String targetClass = text(mapping.get("targetClass"));
      if (relation == null || targetClass == null) {
        throw new IllegalArgumentException("Interface relationship mapping requires relation and targetClass: "
            + definition.get("name") + "." + name);
      }
      if (!classes.containsKey(targetClass)) {
        throw new IllegalArgumentException("Unknown Interface relationship target class: "
            + definition.get("name") + "." + name + " -> " + targetClass);
      }
      Map<String, Object> target = castMap((Map<?, ?>) contract.get("target"));
      String targetKind = text(target.get("kind"));
      String targetName = text(target.get("name"));
      if ("class".equals(targetKind) && !targetName.equals(targetClass)) {
        throw new IllegalArgumentException("Interface relationship target class does not match its contract: "
            + definition.get("name") + "." + name + " expected " + targetName + ", got " + targetClass);
      }
      if ("interface".equals(targetKind)) {
        if (!interfaces.containsKey(targetName)) {
          throw new IllegalArgumentException("Unknown Interface relationship target: " + targetName);
        }
        String implementationTarget = text(implementation(rule, targetName, targetClass) == null
            ? null : targetClass);
        if (implementationTarget == null) {
          throw new IllegalArgumentException("Interface relationship target class does not implement " + targetName
              + ": " + definition.get("name") + "." + name + " -> " + targetClass);
        }
      }
      Object rawConcrete = rule.get("relationship_rule") instanceof Map<?, ?> relations
          ? relations.get(relation) : null;
      if (!(rawConcrete instanceof Map<?, ?> concreteRaw)) {
        throw new IllegalArgumentException("Mapped Interface relationship is missing: " + relation);
      }
      Map<String, Object> concrete = castMap(concreteRaw);
      String implementationClass = text(implementation.get("className"));
      String fromClass = text(concrete.get("fromclass"));
      String toClass = text(concrete.get("toclass"));
      boolean incoming = relationshipIncoming(contract);
      boolean matchesDirection = incoming
          ? Objects.equals(targetClass, fromClass) && Objects.equals(implementationClass, toClass)
          : Objects.equals(implementationClass, fromClass) && Objects.equals(targetClass, toClass);
      if (!matchesDirection) {
        throw new IllegalArgumentException("Concrete relationship direction does not match Interface contract: "
            + definition.get("name") + "." + name + " -> " + relation);
      }
    }
  }

  private static void validateActionMappings(
      Map<String, Object> definition, Map<String, Object> implementation) {
    Map<String, Map<String, Object>> actions = new LinkedHashMap<>();
    for (Map<String, Object> action : actionDefs(definition)) {
      actions.put(text(action.get("name")), action);
    }
    Map<?, ?> mappings = implementation.get(ACTION_MAPPINGS) instanceof Map<?, ?> raw ? raw : Map.of();
    for (Object key : mappings.keySet()) {
      String actionName = text(key);
      if (!actions.containsKey(actionName)) {
        throw new IllegalArgumentException("Unknown Interface action mapping: "
            + definition.get("name") + "." + actionName);
      }
      if (actionMapping(implementation, actionName) == null) {
        throw new IllegalArgumentException("Interface action mapping requires an actionId: "
            + definition.get("name") + "." + actionName);
      }
    }
    for (Map.Entry<String, Map<String, Object>> entry : actions.entrySet()) {
      if (Boolean.TRUE.equals(entry.getValue().get("required"))
          && actionMapping(implementation, entry.getKey()) == null) {
        throw new IllegalArgumentException("Required Interface action is not mapped: "
            + definition.get("name") + "." + entry.getKey() + " <- " + implementation.get("className"));
      }
    }
  }

  private static Map<String, Map<String, Object>> classesByName(Map<String, Object> rule) {
    Map<String, Map<String, Object>> result = new LinkedHashMap<>();
    if (!(rule.get("classDef") instanceof List<?> values)) return result;
    for (Object value : values) {
      if (!(value instanceof Map<?, ?> raw)) continue;
      Map<String, Object> definition = castMap(raw);
      String name = text(definition.get("className"));
      if (name != null) result.put(name, definition);
    }
    return result;
  }

  private static Map<String, Map<String, Object>> attributesByName(Map<String, Object> classDef) {
    Map<String, Map<String, Object>> result = new HashMap<>();
    if (!(classDef.get("attrs") instanceof List<?> attrs)) return result;
    for (Object value : attrs) {
      if (!(value instanceof Map<?, ?> raw)) continue;
      Map<String, Object> attr = castMap(raw);
      String name = text(attr.get("name"));
      if (name != null) result.put(name, attr);
    }
    return result;
  }

  private static List<Map<String, Object>> rawImplementations(Map<String, Object> rule) {
    if (!(rule.get(INTERFACE_IMPLEMENTATIONS) instanceof List<?> values)) return List.of();
    List<Map<String, Object>> result = new ArrayList<>();
    for (Object value : values) {
      if (value instanceof Map<?, ?> raw) result.add(castMap(raw));
    }
    return result;
  }

  private static List<Object> canonicalAttributes(Object raw) {
    List<Object> result = new ArrayList<>();
    if (!(raw instanceof List<?> attrs)) return result;
    for (Object value : attrs) {
      if (!(value instanceof Map<?, ?> map)) continue;
      Map<String, Object> attr = castMap(map);
      JSONObject item = new JSONObject();
      item.put("name", attr.get("name"));
      item.put("type", OntologyModelService.normalizeAttributeType(text(attr.get("type"))));
      item.put("required", Boolean.TRUE.equals(attr.get("required")));
      result.add(item);
    }
    return result;
  }

  private static List<Object> canonicalRelationships(Object raw) {
    List<Object> result = new ArrayList<>();
    if (!(raw instanceof List<?> relationships)) return result;
    for (Object value : relationships) {
      if (!(value instanceof Map<?, ?> map)) continue;
      Map<String, Object> relationship = castMap(map);
      JSONObject item = new JSONObject();
      item.put("name", relationship.get("name"));
      item.put("target", relationship.get("target"));
      if (relationshipIncoming(relationship)) {
        item.put("direction", RELATIONSHIP_DIRECTION_INCOMING);
      }
      item.put("cardinality", relationship.get("cardinality"));
      item.put("required", Boolean.TRUE.equals(relationship.get("required")));
      result.add(item);
    }
    return result;
  }

  private static List<Object> canonicalActions(Object raw) {
    List<Object> result = new ArrayList<>();
    if (!(raw instanceof List<?> actions)) return result;
    for (Object value : actions) {
      if (!(value instanceof Map<?, ?> map)) continue;
      Map<String, Object> action = castMap(map);
      JSONObject item = new JSONObject();
      item.put("name", action.get("name"));
      item.put("required", Boolean.TRUE.equals(action.get("required")));
      List<Object> parameters = new ArrayList<>();
      if (action.get("parameters") instanceof List<?> declared) {
        for (Object parameterValue : declared) {
          if (!(parameterValue instanceof Map<?, ?> parameterRaw)) continue;
          Map<String, Object> parameter = castMap(parameterRaw);
          JSONObject parameterCanonical = new JSONObject();
          parameterCanonical.put("name", parameter.get("name"));
          parameterCanonical.put("type", parameter.get("type"));
          parameters.add(parameterCanonical);
        }
      }
      item.put("parameters", parameters);
      result.add(item);
    }
    return result;
  }

  private static String text(Object value) {
    if (value == null) return null;
    String text = value.toString().trim();
    return text.isEmpty() ? null : text;
  }

  @SuppressWarnings("unchecked")
  private static Map<String, Object> castMap(Map<?, ?> value) {
    return (Map<String, Object>) value;
  }
}

package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.OrganizationScope;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectAttributeLookup;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;

import org.springframework.stereotype.Service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.db.mql.MQLQuery;
import io.ontomato.dataengine.core.db.mql.MQLQuery.LogicQuery;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeCatalog.Parameter;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * Row conditions with user parameters: an ordinary DSL condition whose string values may reference the subject
 * user's values as {@code {{account.<field>}}} or {@code {{principal.<custom attribute>}}}.
 *
 * <p>Reference syntax, owned here: an unescaped {@code {{} must open a valid reference closed by {@code }}}.
 * A backslash before {, } or \ makes that character literal (so a literal "{{" is written "\{{" and an attribute
 * name containing "}" is written with "\}"); any other backslash is ordinary text. A string that is exactly one
 * reference takes the parameter's own type (an account field is one string, a custom attribute a list of
 * strings); a reference inside longer text must be a string. Values are bound as data and never parsed again.
 * A like condition keeps the DSL meaning of its own {@code "escape"} character; one that binds parameters always
 * names one ({@code "\\"} unless the template chose another), and values are escaped with it, so a value's %, _
 * or escape character is matched literally while the template's own % and _ stay wildcards.
 *
 * <p>A user's missing value (empty account field, custom attribute not set or cleared) makes each condition that
 * uses it unknown, as SQL NULL would: the bound condition keeps exactly the rows that are true under SQL's
 * three-valued logic, so an OR keeps its other true branches, an AND fails, and a NOT never turns a missing
 * value into rows. Parts without missing values are emitted unchanged for the engine to evaluate.
 *
 * <p>Several users bind the condition one by one and their rows are united. A rule that is a single = or in
 * comparison with a single reference instead yields one in condition holding every user's values, which keeps
 * the same rows without growing a condition per user.
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ParameterizedRowPermissionSvc {

    /** A rule value read from the account profile of each subject user. */
    public static final String ACCOUNT_SOURCE = "account";
    /** A rule value read from the subject user's custom permission attributes in the rule's domain. */
    public static final String CUSTOM_SOURCE = "principal";

    /** The account profile fields a rule may reference, in display order. Credentials are not offered. */
    private static final Map<String, Function<SysUser, String>> ACCOUNT_FIELDS = accountFields();
    public static final List<String> ACCOUNT_FIELD_NAMES = List.copyOf(ACCOUNT_FIELDS.keySet());

    private static Map<String, Function<SysUser, String>> accountFields() {
        Map<String, Function<SysUser, String>> fields = new LinkedHashMap<>();
        fields.put("id", SysUser::getId);
        fields.put("loginCode", SysUser::getLoginCode);
        fields.put("userName", SysUser::getUserName);
        fields.put("mobileNumber", SysUser::getMobileNumber);
        fields.put("email", SysUser::getEmail);
        fields.put("imsAdress", SysUser::getImsAdress);
        fields.put("notes", SysUser::getNotes);
        return fields;
    }

    /** id and name stay reserved for custom attributes: they used to name the built-in account values. */
    public static boolean reservedCustomName(String name) {
        return "id".equalsIgnoreCase(name) || "name".equalsIgnoreCase(name);
    }

    /** The catalog entry of one parameter: its name, the exact reference text and its value type. */
    public static Parameter parameter(String source, String name) {
        return parameter(source, name, null);
    }

    /** The catalog entry of a custom attribute derived from an ontology class, carrying where it is read from. */
    public static Parameter parameter(String source, String name, PermissionAttributeSource derivedFrom) {
        return new Parameter(name, reference(source, name),
                ACCOUNT_SOURCE.equals(source) ? Type.STRING.label : Type.ARRAY.label, derivedFrom);
    }

    /** The reference text for a parameter, with "{", "}" and "\" in the name escaped. */
    public static String reference(String source, String name) {
        StringBuilder text = new StringBuilder("{{").append(source).append('.');
        for (char c : name.toCharArray()) {
            if (special(c)) text.append('\\');
            text.append(c);
        }
        return text.append("}}").toString();
    }

    /** Writes plain text so that it reads back unchanged: escapes "{{" and a backslash before {, } or \. */
    public static String literal(String text) {
        StringBuilder result = new StringBuilder();
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            boolean nextSpecial = i + 1 < text.length() && special(text.charAt(i + 1));
            if ((c == '\\' && nextSpecial) || (c == '{' && i + 1 < text.length() && text.charAt(i + 1) == '{')) {
                result.append('\\');
            }
            result.append(c);
        }
        return result.toString();
    }

    private static boolean special(char c) {
        return c == '{' || c == '}' || c == '\\';
    }

    private final AdminService adminService;
    private final SysUserDao userDao;
    private final DomainMembershipSvc memberships;
    private final OrganizationSvc organizations;
    private final MemberSubjectAttributeLookup subjectAttributes;

    public void validate(String className, String permission, String domainId) {
        SystemUtils.assertParamNotEmpty(className, "className");
        SystemUtils.assertParamNotEmpty(permission, "permission");
        Template template = analyze(className, permission, domainId);
        // Every reference bound to a sample of its type, so the engine's own operator and value checks run.
        toQuery(template.root().truth(reference -> reference.type() == Type.STRING ? "sample" : List.of("sample"))
                .whenTrue(), "validation", className);
    }

    public LogicQuery resolve(
            String postId,
            String className,
            String permission,
            Collection<String> subjectUserIds,
            String domainId,
            DerivedAttributeReads reads) {
        return resolve(postId, className, permission, subjectUserIds, domainId, reads,
                adminService.getJSONRule(domainId));
    }

    /**
     * Resolves a rule against the caller's request snapshot instead of rereading the
     * domain model for every row permission.
     */
    public LogicQuery resolve(
            String postId,
            String className,
            String permission,
            Collection<String> subjectUserIds,
            String domainId,
            DerivedAttributeReads reads,
            Map<String, Object> jsonRule) {
        Template template = analyze(className, permission, jsonRule);
        if (template.references().isEmpty()) {
            return toQuery(template.root().truth(reference -> {
                throw new IllegalStateException("A fixed condition has no reference");
            }).whenTrue(), postId, className);
        }
        Subjects subjects = subjects(subjectUserIds, domainId, template.references(), reads);
        // Each covered user binds the whole condition with the user's own values; the rows are their union. A
        // single comparison is bound alone, so that its users' values can be merged into one in condition.
        Logic comparisonRule = template.singleComparison();
        Node bound = comparisonRule == null ? template.root() : comparisonRule.children().getFirst();
        Map<String, JSONObject> contributions = new LinkedHashMap<>();
        Set<String> missing = new LinkedHashSet<>();
        for (SysUser user : subjects.users()) {
            JSONObject condition = bound.truth(reference -> {
                Object value = subjects.value(user, reference);
                if (value == null) missing.add(user.getId() + ":" + reference.text());
                return value;
            }).whenTrue();
            if (condition != null) contributions.putIfAbsent(condition.toJSONString(), condition);
        }
        if (!missing.isEmpty()) {
            log.warn("Row condition parameters without values are treated as unknown: postId={}, className={}, {}",
                    postId, className, missing);
        }
        if (contributions.isEmpty()) return toQuery(io.ontomato.dataengine.util.DslPermissionUtil.alwaysFalse(template.references().getFirst().field()), postId, className);
        if (comparisonRule != null) {
            // As in SQL, "x = a OR x = b OR x in (c, d)" keeps the rows of "x in (a, b, c, d)".
            Leaf comparison = (Leaf) bound;
            JSONObject merged = contributions.size() == 1 ? contributions.values().iterator().next()
                    : comparison.merge(contributions.values());
            return toQuery(logic(comparisonRule.kind(), List.of(merged)), postId, className);
        }
        JSONObject resolved = contributions.size() == 1 ? contributions.values().iterator().next()
                : logic("or", new ArrayList<>(contributions.values()));
        return toQuery(resolved, postId, className);
    }

    /** The engine's own operator and value checks run here; their failures are reported as save errors. */
    private LogicQuery toQuery(JSONObject condition, String postId, String className) {
        // A condition reduced to one comparison is wrapped, since a row condition is a logic condition.
        JSONObject root = "logic".equals(condition.getString("operator")) ? condition : logic("and", List.of(condition));
        try {
            return LogicQuery.parse(JSON.toJSONString(root));
        } catch (IllegalArgumentException error) {
            throw new ServiceException("Row condition is not a valid query condition (postId=" + postId
                    + ", className=" + className + "): " + error.getMessage(), error);
        }
    }

    // ---------------------------------------------------------------------------------------------
    // Analysis: the condition's structure, references and types, checked before any value is bound
    // ---------------------------------------------------------------------------------------------

    private enum Type {
        STRING("string"), ARRAY("array");

        final String label;

        Type(String label) {
            this.label = label;
        }
    }

    private record Reference(String source, String name, Type type, String text, String field) {}

    private record Template(Node root, List<Reference> references) {
        /**
         * The rule when it is a single = (with one value) or in comparison under and/or, using a single reference;
         * otherwise null.
         */
        Logic singleComparison() {
            if (references.size() != 1 || !(root instanceof Logic logic) || "not".equals(logic.kind())
                    || logic.children().size() != 1 || !(logic.children().getFirst() instanceof Leaf leaf)) {
                return null;
            }
            boolean mergeable = "in".equals(leaf.operator())
                    || ("=".equals(leaf.operator()) && !(leaf.value() instanceof Items));
            return mergeable ? logic : null;
        }
    }

    private Template analyze(String className, String permission, String domainId) {
        return analyze(className, permission, adminService.getJSONRule(domainId));
    }

    private Template analyze(String className, String permission, Map<String, Object> jsonRule) {
        JSONObject root;
        try {
            root = JSON.parseObject(permission);
        } catch (Exception error) {
            throw new ServiceException("Row permission is not valid DSL condition JSON", error);
        }
        if (root == null) throw new ServiceException("Row permission is not valid DSL condition JSON");
        if (!"logic".equals(root.getString("operator"))) {
            throw failure("", null, "the top level must be a logic condition with and, or or not");
        }
        Analysis analysis = new Analysis(fields(className, jsonRule));
        Node node = analysis.node(root, "");
        return new Template(node, analysis.references);
    }

    private static final class Analysis {
        private final Map<String, Map<String, Object>> fields;
        private final List<Reference> references = new ArrayList<>();

        private Analysis(Map<String, Map<String, Object>> fields) {
            this.fields = fields;
        }

        private Node node(JSONObject node, String path) {
            String operator = node.getString("operator");
            if (operator == null || operator.isBlank()) throw failure(path, null, "operator is missing");
            if ("logic".equals(operator)) {
                List<String> branches = List.of("and", "or", "not").stream().filter(node::containsKey).toList();
                if (branches.size() != 1) throw failure(path, null, "a logic condition needs exactly one of and, or, not");
                String kind = branches.getFirst();
                if (!(node.get(kind) instanceof JSONArray children) || children.isEmpty()) {
                    throw failure(path, null, kind + " needs a non-empty list of conditions");
                }
                if ("not".equals(kind) && children.size() != 1) {
                    throw failure(path, null, "not takes exactly one condition; combine several with and/or inside it");
                }
                List<Node> result = new ArrayList<>();
                for (int i = 0; i < children.size(); i++) {
                    String childPath = (path.isEmpty() ? "" : path + ".") + kind + "[" + i + "]";
                    if (!(children.get(i) instanceof JSONObject child)) throw failure(childPath, null, "a condition must be an object");
                    result.add(node(child, childPath));
                }
                return new Logic(kind, result);
            }
            String field = node.getString("field");
            if (field == null || field.isBlank()) throw failure(path, null, "field is missing");
            if (!MQLQuery.PROPERTY_SUPPORTED_OPERATORS.contains(operator)) {
                throw failure(path, field, "unsupported operator " + operator);
            }
            int before = references.size();
            Value value = value(node.get("value"), path, field, false);
            String escape = likeEscape(node, path, field, operator);
            if (references.size() > before) checkTyped(path, field, operator, value, escape == null ? LIKE_ESCAPE : escape);
            return new Leaf(field, operator, value, escape);
        }

        /** A like condition's own escape character, as the DSL defines it: one character, on a text value. */
        private static String likeEscape(JSONObject node, String path, String field, String operator) {
            Object escape = node.get("escape");
            if (escape == null) return null;
            if (!(escape instanceof String text) || text.length() != 1 || !"like".equals(operator)
                    || !(node.get("value") instanceof String)) {
                throw failure(path, field, "escape is one character of a like condition with a text value");
            }
            return text;
        }

        private Value value(Object value, String path, String field, boolean element) {
            if (value instanceof JSONObject) {
                throw failure(path, field, "a condition value cannot be an object; reference user parameters as "
                        + "\"{{account.<field>}}\" or \"{{principal.<attribute>}}\"");
            }
            if (value instanceof JSONArray items && !element) {
                List<Value> result = new ArrayList<>();
                for (Object item : items) result.add(value(item, path, field, true));
                return new Items(result);
            }
            if (!(value instanceof String text)) return new Fixed(value);
            List<Object> parts = parse(text, path, field);
            if (parts.size() == 1 && parts.getFirst() instanceof Reference reference) return new Whole(reference);
            if (parts.stream().noneMatch(Reference.class::isInstance)) {
                return new Fixed(parts.stream().map(String.class::cast).collect(Collectors.joining()));
            }
            for (Object part : parts) {
                if (part instanceof Reference reference && reference.type() == Type.ARRAY) {
                    throw failure(path, field, reference.text() + " is an array and cannot be placed inside text; "
                            + "use it alone as the whole value of an in condition");
                }
            }
            return new Text(parts);
        }

        /** Literal text and references, in order; adjacent literal characters are joined. */
        private List<Object> parse(String text, String path, String field) {
            List<Object> parts = new ArrayList<>();
            StringBuilder literal = new StringBuilder();
            int i = 0;
            while (i < text.length()) {
                char c = text.charAt(i);
                if (c == '\\' && i + 1 < text.length() && special(text.charAt(i + 1))) {
                    literal.append(text.charAt(i + 1));
                    i += 2;
                } else if (c == '{' && i + 1 < text.length() && text.charAt(i + 1) == '{') {
                    StringBuilder content = new StringBuilder();
                    int j = i + 2;
                    while (j < text.length() && !(text.charAt(j) == '}' && j + 1 < text.length() && text.charAt(j + 1) == '}')) {
                        if (text.charAt(j) == '\\' && j + 1 < text.length() && special(text.charAt(j + 1))) j++;
                        content.append(text.charAt(j));
                        j++;
                    }
                    if (j >= text.length()) {
                        throw failure(path, field, "\"" + text.substring(i) + "\" opens a parameter with {{ but has no }}; "
                                + "write \\{{ for a literal {{");
                    }
                    if (!literal.isEmpty()) {
                        parts.add(literal.toString());
                        literal.setLength(0);
                    }
                    parts.add(reference(content.toString(), text.substring(i, j + 2), path, field));
                    i = j + 2;
                } else {
                    literal.append(c);
                    i++;
                }
            }
            if (!literal.isEmpty()) parts.add(literal.toString());
            return parts;
        }

        private Reference reference(String content, String text, String path, String field) {
            int dot = content.indexOf('.');
            String source = dot < 0 ? content : content.substring(0, dot);
            String name = dot < 0 ? "" : content.substring(dot + 1);
            Reference reference;
            if (ACCOUNT_SOURCE.equals(source)) {
                if (!ACCOUNT_FIELDS.containsKey(name)) {
                    throw failure(path, field, text + " is not an account field; available: " + ACCOUNT_FIELD_NAMES);
                }
                reference = new Reference(source, name, Type.STRING, text, field);
            } else if (MemberSubjectAttributeLookup.ORG.equals(source)) {
                OrganizationScope.fromAttribute(name);
                reference = new Reference(source, name, Type.ARRAY, text, field);
            } else if (CUSTOM_SOURCE.equals(source)) {
                if (name.isEmpty()) throw failure(path, field, text + " names no custom attribute");
                if (reservedCustomName(name)) {
                    throw failure(path, field, text + ": user ID and name are account fields; use {{account.id}} or "
                            + "{{account.userName}}");
                }
                reference = new Reference(source, name, Type.ARRAY, text, field);
            } else {
                throw failure(path, field, text + " is not a parameter; write {{account.<field>}} or "
                        + "{{principal.<attribute>}}, or \\{{ for a literal {{");
            }
            references.add(reference);
            return reference;
        }

        /** A condition that binds parameters compares a string field, and each parameter fits its position. */
        private void checkTyped(String path, String field, String operator, Value value, String likeEscape) {
            Map<String, Object> fieldDef = fields.get(field);
            if (fieldDef == null) throw failure(path, field, "the field does not exist in this data class");
            String type = String.valueOf(fieldDef.get("type"));
            if (!"varchar".equals(type) && !"text".equals(type)) {
                throw failure(path, field, "parameters can only be compared with a string (varchar/text) field, "
                        + "this field is " + type);
            }
            boolean list = "in".equals(operator) || "between".equals(operator);
            if (value instanceof Whole whole) {
                Reference reference = whole.reference();
                if (reference.type() == Type.ARRAY && !"in".equals(operator)) {
                    throw failure(path, field, reference.text() + " is an array and can only be the whole value of "
                            + "an in condition, not " + operator);
                }
                if (reference.type() == Type.STRING && list) {
                    throw failure(path, field, reference.text() + " is a single value; " + operator
                            + " needs a list such as [\"" + reference.text() + "\"]");
                }
            } else if (value instanceof Text text && "like".equals(operator)) {
                // The escape character escapes the next pattern character; one left dangling before a value or at
                // the end would pair with the value's own escaping and turn its % or _ back into a wildcard.
                for (Object part : text.parts()) {
                    if (part instanceof String literal && danglingLikeEscape(literal, likeEscape.charAt(0))) {
                        throw failure(path, field, "the like text \"" + literal + "\" ends with an unpaired escape "
                                + "character " + likeEscape + "; write it twice for the literal character");
                    }
                }
            } else if (value instanceof Items items) {
                for (Value item : items.items()) {
                    if (item instanceof Whole whole && whole.reference().type() == Type.ARRAY) {
                        throw failure(path, field, whole.reference().text() + " is an array and cannot be a list "
                                + "element; use it alone as the whole value of the in condition");
                    }
                }
            }
        }
    }

    private static boolean danglingLikeEscape(String literal, char escape) {
        boolean escaped = false;
        for (char c : literal.toCharArray()) escaped = !escaped && c == escape;
        return escaped;
    }

    private static ServiceException failure(String path, String field, String message) {
        String where = path.isEmpty() ? "Row condition" : "Row condition " + path;
        return new ServiceException(where + (field == null ? "" : " (field " + field + ")") + ": " + message);
    }

    // ---------------------------------------------------------------------------------------------
    // Binding: one user's values, evaluated under SQL's three-valued logic
    // ---------------------------------------------------------------------------------------------

    /**
     * When a bound condition is true and when it is false; null means never. Exact when no value below was
     * missing: then whenFalse is simply the negation of whenTrue and the condition is emitted unchanged.
     */
    private record Truth(JSONObject whenTrue, JSONObject whenFalse, boolean exact) {
        static final Truth UNKNOWN = new Truth(null, null, false);

        static Truth known(JSONObject condition) {
            return new Truth(condition, logic("not", List.of(condition)), true);
        }
    }

    private sealed interface Node permits Logic, Leaf {
        /** Missing values are returned as null by {@code values}. */
        Truth truth(Function<Reference, Object> values);
    }

    private record Logic(String kind, List<Node> children) implements Node {
        @Override
        public Truth truth(Function<Reference, Object> values) {
            List<Truth> parts = children.stream().map(child -> child.truth(values)).toList();
            if (parts.stream().allMatch(Truth::exact)) {
                return Truth.known(logic(kind, parts.stream().map(Truth::whenTrue).toList()));
            }
            return switch (kind) {
                case "and" -> new Truth(all(parts, Truth::whenTrue, "and"), any(parts, Truth::whenFalse, "or"), false);
                case "or" -> new Truth(any(parts, Truth::whenTrue, "or"), all(parts, Truth::whenFalse, "and"), false);
                default -> new Truth(parts.getFirst().whenFalse(), parts.getFirst().whenTrue(), false);
            };
        }

        /** Combines the conditions when every part has one; otherwise never. */
        private static JSONObject all(List<Truth> parts, Function<Truth, JSONObject> side, String kind) {
            List<JSONObject> conditions = parts.stream().map(side).toList();
            return conditions.contains(null) ? null : logic(kind, conditions);
        }

        /** Combines the parts that can hold; never when none can. */
        private static JSONObject any(List<Truth> parts, Function<Truth, JSONObject> side, String kind) {
            List<JSONObject> conditions = parts.stream().map(side).filter(Objects::nonNull).toList();
            if (conditions.isEmpty()) return null;
            return conditions.size() == 1 ? conditions.getFirst() : logic(kind, conditions);
        }
    }

    /** {@code escape} is the condition's own like escape character, null when it has none. */
    private record Leaf(String field, String operator, Value value, String escape) implements Node {
        @Override
        public Truth truth(Function<Reference, Object> values) {
            if (value instanceof Items items) {
                JSONArray bound = new JSONArray();
                boolean missing = false;
                for (Value item : items.items()) {
                    Object one = item.bind(values);
                    if (one == null && !(item instanceof Fixed)) missing = true;
                    else bound.add(one);
                }
                if (!missing) return Truth.known(condition(bound));
                // As in SQL, "x in (a, NULL)" is true where x = a and never false.
                return "in".equals(operator) && !bound.isEmpty()
                        ? new Truth(condition(bound), null, false) : Truth.UNKNOWN;
            }
            boolean pattern = "like".equals(operator) && !(value instanceof Fixed);
            String patternEscape = escape != null ? escape : LIKE_ESCAPE;
            Object bound = value.bind(pattern ? reference -> likeData(values.apply(reference), patternEscape) : values);
            if (bound == null && !(value instanceof Fixed)) return Truth.UNKNOWN;
            JSONObject condition = condition(bound);
            if (pattern || escape != null) condition.put("escape", patternEscape);
            return Truth.known(condition);
        }

        /** One in condition with every value of the given bound conditions of this = or in comparison, once each. */
        JSONObject merge(Collection<JSONObject> bound) {
            Set<Object> values = new LinkedHashSet<>();
            for (JSONObject condition : bound) {
                if ("in".equals(operator)) values.addAll((Collection<?>) condition.get("value"));
                else values.add(condition.get("value"));
            }
            JSONObject in = new JSONObject();
            in.put("field", field);
            in.put("operator", "in");
            in.put("value", new JSONArray(new ArrayList<>(values)));
            return in;
        }

        private JSONObject condition(Object bound) {
            JSONObject condition = new JSONObject();
            condition.put("field", field);
            condition.put("operator", operator);
            condition.put("value", bound);
            return condition;
        }
    }

    private static final String LIKE_ESCAPE = "\\";

    /** A string parameter value as literal text of a like pattern with this escape; a missing value stays missing. */
    private static Object likeData(Object value, String escape) {
        if (value == null) return null;
        StringBuilder text = new StringBuilder();
        for (char c : ((String) value).toCharArray()) {
            if (c == '%' || c == '_' || c == escape.charAt(0)) text.append(escape);
            text.append(c);
        }
        return text.toString();
    }

    private sealed interface Value permits Fixed, Whole, Text, Items {
        /** The bound value; null for a missing parameter. */
        default Object bind(Function<Reference, Object> values) {
            throw new IllegalStateException("A list is bound element by element");
        }
    }

    private record Fixed(Object value) implements Value {
        @Override
        public Object bind(Function<Reference, Object> values) {
            return value;
        }
    }

    private record Whole(Reference reference) implements Value {
        @Override
        public Object bind(Function<Reference, Object> values) {
            return values.apply(reference);
        }
    }

    private record Text(List<Object> parts) implements Value {
        @Override
        public Object bind(Function<Reference, Object> values) {
            StringBuilder text = new StringBuilder();
            for (Object part : parts) {
                if (part instanceof Reference reference) {
                    Object value = values.apply(reference);
                    if (value == null) return null;
                    text.append(value);
                } else {
                    text.append(part);
                }
            }
            return text.toString();
        }
    }

    private record Items(List<Value> items) implements Value {}

    private static JSONObject logic(String kind, List<JSONObject> children) {
        JSONObject logic = new JSONObject();
        logic.put("operator", "logic");
        logic.put(kind, new JSONArray(children));
        return logic;
    }

    Set<String> classNames(String domainId) {
        return classNames(adminService.getJSONRule(domainId));
    }

    Set<String> classNames(Map<String, Object> jsonRule) {
        return classDefinitions(jsonRule).stream().map(classDef -> classDef.get("className"))
                .filter(String.class::isInstance).map(String.class::cast).collect(Collectors.toSet());
    }

    Map<String, Object> jsonRule(String domainId) {
        return adminService.getJSONRule(domainId);
    }

    @SuppressWarnings("unchecked")
    static List<Map<String, Object>> classDefinitions(Map<String, Object> jsonRule) {
        Object classDefsValue = jsonRule.get("classDef");
        if (!(classDefsValue instanceof List<?> classDefs)) {
            throw new ServiceException("The current domain has no available data class metadata");
        }
        return classDefs.stream().filter(Map.class::isInstance)
                .map(classDef -> (Map<String, Object>) classDef).toList();
    }

    private Map<String, Map<String, Object>> fields(String className, String domainId) {
        return fields(className, adminService.getJSONRule(domainId));
    }

    private Map<String, Map<String, Object>> fields(String className, Map<String, Object> jsonRule) {
        return classFields(jsonRule, className);
    }

    /** The attribute definitions of one class of a domain's ontology rule, by name; fails for an unknown class. */
    @SuppressWarnings("unchecked")
    private static Map<String, Map<String, Object>> classFields(Map<String, Object> jsonRule, String className) {
        for (Map<String, Object> classDef : classDefinitions(jsonRule)) {
            if (!Objects.equals(className, classDef.get("className"))) continue;
            Object attrsValue = classDef.get("attrs");
            if (!(attrsValue instanceof List<?> attrs)) return Map.of();
            Map<String, Map<String, Object>> result = new LinkedHashMap<>();
            for (Object attrValue : attrs) {
                if (!(attrValue instanceof Map<?, ?> rawAttr)) continue;
                Map<String, Object> attr = (Map<String, Object>) rawAttr;
                Object name = attr.get("name");
                if (name instanceof String fieldName) result.put(fieldName, attr);
            }
            return result;
        }
        throw new ServiceException("Data class not found: " + className);
    }

    // ---------------------------------------------------------------------------------------------
    // Values: the subject users' own account fields and custom attributes in the rule's domain
    // ---------------------------------------------------------------------------------------------

    private Subjects subjects(Collection<String> subjectUserIds, String domainId, List<Reference> references,
            DerivedAttributeReads reads) {
        Set<String> ids = subjectUserIds == null ? Set.of() : subjectUserIds.stream()
                .filter(Objects::nonNull).collect(Collectors.toCollection(LinkedHashSet::new));
        List<SysUser> users = new ArrayList<>(userDao.getByIds(ids).stream()
                .filter(user -> DomainMembershipSvc.active(user) && memberships.get(user.getId(), domainId) != null).toList());

        if (users.size() != ids.size()) {
            throw new ServiceException("Parameterized organization authorization contains non-existent or cross-domain users");
        }
        var scopes = references.stream().filter(r -> MemberSubjectAttributeLookup.ORG.equals(r.source()))
                .map(r -> OrganizationScope.fromAttribute(r.name())).collect(Collectors.toSet());
        Set<String> memberIds=ids;
        Set<String> customNames = references.stream().filter(r -> CUSTOM_SOURCE.equals(r.source()))
                .map(Reference::name).collect(Collectors.toSet());
        var custom = subjectAttributes.principalValues(users, domainId, customNames, reads);
        Map<String,Map<OrganizationScope,List<String>>> orgCodes=new LinkedHashMap<>();
        if(!scopes.isEmpty()&&!memberIds.isEmpty())orgCodes.putAll(organizations.memberCodes(memberIds,scopes,domainId));
        return new Subjects(users,custom,orgCodes);
    }

    private record Subjects(List<SysUser> users, Map<String, Map<String, List<String>>> custom,
            Map<String, Map<OrganizationScope, List<String>>> orgCodes) {
        /** A trimmed account value, the organization codes or the custom values; null when there is none. */
        Object value(SysUser user, Reference reference) {
            if (ACCOUNT_SOURCE.equals(reference.source())) {
                String value = ACCOUNT_FIELDS.get(reference.name()).apply(user);
                return value == null || value.isBlank() ? null : value.trim();
            }
            if (MemberSubjectAttributeLookup.ORG.equals(reference.source())) {
                var codes = orgCodes.get(user.getId()).get(OrganizationScope.fromAttribute(reference.name()));
                return codes.isEmpty() ? null : codes;
            }
            return custom.getOrDefault(user.getId(), Map.of()).get(reference.name());
        }
    }
}

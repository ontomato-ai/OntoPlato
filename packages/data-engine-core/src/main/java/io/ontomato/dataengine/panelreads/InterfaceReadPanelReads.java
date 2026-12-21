package io.ontomato.dataengine.panelreads;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryAccessService.Access;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

/** Routes Interface list queries through the source-level union compiler. */
@Configuration(proxyBeanMethods = false)
class InterfaceReadPanelReads {
    private static final String TYPE = "internal:InterfaceRead";
    private static final String NAME = "resolve";

    @Bean
    DynamicWorkbenchRead interfacePanelReads(
            AdminService admin,
            OntologyQueryService ontology) {
        return new DynamicWorkbenchRead() {
            @Override
            public String type() {
                return TYPE;
            }

            @Override
            public String name() {
                return NAME;
            }

            @Override
            public WorkbenchReadRegistration resolve(
                    SubjectContext subject, String interfaceName, String methodName) {
                if (interfaceName == null || interfaceName.isBlank()
                        || methodName == null || methodName.isBlank()
                        || interfaceName.startsWith("platform:")
                        || interfaceName.startsWith("internal:")) return null;
                if (!OntologyInterfaceRegistry.isInterface(
                        admin.getJSONRule(subject.identity().domainId()), interfaceName)) return null;
                if (!"query".equals(methodName)) return null;
                return WorkbenchPanelRead.Query.callerScoped(
                        interfaceName,
                        methodName,
                        WorkbenchPanelRead.QueryExecution.REQUEST_THREAD,
                        (access, parameters, language) -> query(ontology, access, interfaceName, parameters));
            }
        };
    }

    private static WorkbenchPanelRead.ValueResult query(
            OntologyQueryService ontology,
            Access access,
            String interfaceName,
            Map<String, Object> params) throws Exception {
        if (access.expiresAt() != null && access.expiresAt() <= System.currentTimeMillis()) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "The user credential expired");
        }
        Map<String, Object> rule = ontology.rule(access);
        Map<String, Object> definition = OntologyInterfaceRegistry.definition(rule, interfaceName);
        if (definition == null) {
            throw new OwnerRefusal("INTERFACE_NOT_FOUND", "Interface not found: " + interfaceName);
        }
        var implementations = OntologyInterfaceRegistry.implementations(rule, interfaceName);
        if (implementations.isEmpty()) {
            throw new OwnerRefusal("INTERFACE_READ_NO_IMPLEMENTATIONS",
                    "Interface has no readable implementations: " + interfaceName);
        }

        InterfaceQueryRequest request = queryRequest(rule, definition, access.permission(), params);
        JSONObject dsl = request.query;
        JSONObject result = JSONObject.from(ontology.execute(dsl, access));
        JSONArray data = result.getJSONArray("data");
        if (data == null || data.isEmpty()) {
            throw new IllegalStateException("Interface query did not return a data item");
        }
        JSONArray rawRows = data.getJSONObject(0).getJSONArray("answer");
        if (rawRows == null) rawRows = new JSONArray();

        int pageSize = request.pageSize;
        boolean hasMore = rawRows.size() > pageSize;
        JSONArray records = new JSONArray();
        for (int i = 0; i < Math.min(rawRows.size(), pageSize); i++) {
            records.add(record(interfaceName, rawRows.getJSONObject(i), request.attributes));
        }
        JSONObject page = JSONObject.of(
                "rows", records,
                "fieldLabels", request.fieldLabels,
                "hasMore", hasMore);
        var sourceObjectTypes = implementations.stream()
                .map(implementation -> Objects.toString(implementation.get("className"), ""))
                .filter(name -> !name.isBlank())
                .sorted()
                .toList();
        return new WorkbenchPanelRead.ValueResult(page, null, sourceObjectTypes);
    }

    private record InterfaceQueryRequest(
            JSONObject query, int pageSize, java.util.List<Map<String, Object>> attributes, Map<String, String> fieldLabels) {}

    private static InterfaceQueryRequest queryRequest(
            Map<String, Object> rule,
            Map<String, Object> definition,
            UserDataPermission permission,
            Map<String, Object> params) {
        if (!(definition.get("attrs") instanceof java.util.List<?> attrs) || attrs.isEmpty()) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "No readable Interface fields");
        }
        var definitions = OntologyInterfaceRegistry.readTypes(rule);
        String interfaceName = Objects.toString(definition.get("name"), "");
        java.util.List<Map<String, Object>> attributes = new java.util.ArrayList<>();
        Map<String, String> fieldLabels = new LinkedHashMap<>();
        for (Object value : attrs) {
            if (!(value instanceof Map<?, ?> raw)) continue;
            Map<String, Object> attribute = JSONObject.from(raw);
            String name = Objects.toString(attribute.get("name"), "");
            if (name.isBlank() || !QueryPermissions.allowed(
                    permission, interfaceName, name, QueryPermissions.Use.DETAIL, definitions)) continue;
            attributes.add(attribute);
            fieldLabels.put(name, Objects.toString(attribute.get("showName"), name));
        }
        if (attributes.isEmpty()) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "No readable Interface fields");
        }

        Paging paging = paging(params);
        JSONObject query = buildQuery(definition, attributes, params, paging);
        return new InterfaceQueryRequest(query, paging.pageSize(), attributes, fieldLabels);
    }

    private static JSONObject buildQuery(
            Map<String, Object> definition,
            java.util.List<Map<String, Object>> attributes,
            Map<String, Object> params,
            Paging paging) {
        String interfaceName = Objects.toString(definition.get("name"), "");
        JSONObject object = JSONObject.of(
                "idx", 0,
                "variable", "facility",
                "class", interfaceName);
        JSONArray clauses = new JSONArray();
        if (params.get("search") instanceof String rawSearch && !rawSearch.isBlank()) {
            String search = rawSearch.trim();
            JSONArray candidates = new JSONArray();
            for (Map<String, Object> attribute : attributes) {
                String type = Objects.toString(attribute.get("type"), "");
                if (!"varchar".equals(type) && !"text".equals(type)) continue;
                candidates.add(JSONObject.of(
                        "field", attribute.get("name"),
                        "operator", "like",
                        "value", "%" + escapeLike(search) + "%",
                        "escape", "!"));
            }
            if (candidates.isEmpty()) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Interface has no searchable text attribute: " + interfaceName);
            }
            clauses.add(JSONObject.of("operator", "logic", "or", candidates));
        }
        if (params.containsKey("filters")) {
            if (!(params.get("filters") instanceof java.util.List<?> filters)) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a filters array");
            }
            for (Object item : filters) {
                if (!(item instanceof Map<?, ?> filter)) {
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a filter object");
                }
                clauses.add(filterCondition(filter, attributes));
            }
        }
        if (!clauses.isEmpty()) {
            JSONObject conditions = new JSONObject();
            conditions.put("properties", JSONObject.of("operator", "logic", "and", clauses));
            object.put("conditions", conditions);
        }

        JSONArray outputFields = new JSONArray();
        outputFields.add(field("facility", "__ontomato_interface", "__ontomato_interface"));
        outputFields.add(field("facility", "__ontomato_class", "__ontomato_class"));
        outputFields.add(field("facility", "__ontomato_key", "__ontomato_key"));
        for (Map<String, Object> attribute : attributes) {
            String name = Objects.toString(attribute.get("name"), "");
            outputFields.add(field("facility", name, name));
        }

        JSONArray sortFields = new JSONArray();
        if (params.get("sort") instanceof Map<?, ?> sort) {
            String fieldName = Objects.toString(sort.get("field"), "");
            if (attributes.stream().noneMatch(attribute -> fieldName.equals(attribute.get("name")))) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Unknown Interface sort field: " + fieldName);
            }
            String order = Objects.toString(sort.get("order"), "asc");
            if (!"asc".equals(order) && !"desc".equals(order)) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected sort order asc or desc");
            }
            sortFields.add(JSONObject.of("variable", "facility", "field", fieldName, "order", order));
        } else if (params.get("sort") != null) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a sort object");
        }
        if (sortFields.stream().noneMatch(value -> "__ontomato_class".equals(((JSONObject) value).getString("field")))) {
            sortFields.add(JSONObject.of("variable", "facility", "field", "__ontomato_class", "order", "asc"));
        }
        if (sortFields.stream().noneMatch(value -> "__ontomato_key".equals(((JSONObject) value).getString("field")))) {
            sortFields.add(JSONObject.of("variable", "facility", "field", "__ontomato_key", "order", "asc"));
        }

        JSONObject output = JSONObject.of(
                "to_user", true,
                "fields", outputFields,
                "sort", JSONObject.of("fields", sortFields),
                "limit", JSONObject.of("count", paging.pageSize() + 1, "offset", paging.offset()));
        JSONObject step = JSONObject.of(
                "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
                "output", output);
        return JSONObject.of(
                "problem", "",
                "answer", JSONObject.of("steps", JSONArray.of(step)));
    }

    private static JSONObject filterCondition(
            Map<?, ?> filter,
            java.util.List<Map<String, Object>> attributes) {
        String fieldName = Objects.toString(filter.get("field"), "");
        Map<String, Object> attribute = attributes.stream()
                .filter(value -> fieldName.equals(value.get("name")))
                .findFirst()
                .orElseThrow(() -> new ResponseStatusException(
                        HttpStatus.BAD_REQUEST, "Unknown Interface filter field: " + fieldName));
        String operator = Objects.toString(filter.get("operator"), "");
        String dslOperator = switch (operator) {
            case "eq" -> "=";
            case "ne" -> "!=";
            case "contains" -> "like";
            case "gt" -> ">";
            case "lt" -> "<";
            case "gte" -> ">=";
            case "lte" -> "<=";
            case "null" -> "is";
            case "notnull" -> "is not";
            default -> throw new ResponseStatusException(
                    HttpStatus.BAD_REQUEST, "Unknown filter operator: " + operator);
        };
        if ("is".equals(dslOperator) || "is not".equals(dslOperator)) {
            if (filter.containsKey("value")) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Null filters do not take a value");
            }
            return JSONObject.of("field", fieldName, "operator", dslOperator, "value", null);
        }
        Object value = filter.get("value");
        if (!(value instanceof String || value instanceof Number || value instanceof Boolean)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "Expected a scalar filter value for " + fieldName);
        }
        if ("like".equals(dslOperator)) {
            if (!(value instanceof String text)) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Contains requires a text value");
            }
            return JSONObject.of(
                    "field", fieldName,
                    "operator", "like",
                    "value", "%" + escapeLike(text) + "%",
                    "escape", "!");
        }
        if (!(attribute.get("type") instanceof String type)
                || !java.util.Set.of("int", "long", "double", "float").contains(type)
                || value instanceof Number) {
            return JSONObject.of("field", fieldName, "operator", dslOperator, "value", value);
        }
        if (!(value instanceof String text)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a numeric value for " + fieldName);
        }
        try {
            return JSONObject.of("field", fieldName, "operator", dslOperator, "value", new java.math.BigDecimal(text));
        } catch (NumberFormatException notNumber) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a numeric value for " + fieldName);
        }
    }

    private static JSONObject field(String variable, String field, String alias) {
        return JSONObject.of("variable", variable, "field", field, "as", alias);
    }

    private static String escapeLike(String value) {
        return value.replace("!", "!!").replace("%", "!%").replace("_", "!_");
    }

    private record Paging(int pageSize, int offset) {}

    private static Paging paging(Map<String, Object> params) {
        int number = 1;
        int size = 20;
        Object page = params.get("page");
        if (page instanceof Map<?, ?> values) {
            number = positiveInt(values.get("number"), "page.number");
            if (values.get("size") != null) size = positiveInt(values.get("size"), "page.size");
        } else if (page != null) {
            number = positiveInt(page, "page");
        }
        if (params.get("size") != null) size = positiveInt(params.get("size"), "size");
        if (params.get("pagenum") != null) number = positiveInt(params.get("pagenum"), "pagenum");
        if (params.get("pagecount") != null) size = positiveInt(params.get("pagecount"), "pagecount");
        int offset = Math.multiplyExact(number - 1, size);
        return new Paging(size, offset);
    }

    private static int positiveInt(Object value, String name) {
        if (value instanceof Number number && number.longValue() > 0 && number.doubleValue() == number.longValue()) {
            return Math.toIntExact(number.longValue());
        }
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a positive integer for " + name);
    }

    private static JSONObject record(
            String interfaceName,
            JSONObject row,
            java.util.List<Map<String, Object>> attributes) {
        String concreteClass = Objects.toString(row.get("__ontomato_class"), "");
        String concreteKey = Objects.toString(row.get("__ontomato_key"), "");
        JSONObject fields = new JSONObject(new LinkedHashMap<>());
        JSONObject fieldLabels = new JSONObject(new LinkedHashMap<>());
        String label = null;
        for (Map<String, Object> attribute : attributes) {
            String name = Objects.toString(attribute.get("name"), "");
            Object value = panelValue(row.get(name));
            fields.put(name, value);
            fieldLabels.put(name, Objects.toString(attribute.get("showName"), name));
            if (label == null && value instanceof String text && !text.isBlank()) label = text;
        }
        JSONObject record = JSONObject.of(
                "className", concreteClass,
                "primaryKey", concreteKey,
                "interfaceName", interfaceName,
                "label", label == null || label.isBlank() ? concreteClass + ":" + concreteKey : label,
                "fields", fields,
                "fieldLabels", fieldLabels);
        return record;
    }

    private static Object panelValue(Object value) {
        if (value == null) return "";
        if (value instanceof Map<?, ?> || value instanceof java.util.List<?>) {
            return JSON.toJSONString(value);
        }
        if (value instanceof Number number) {
            return new java.math.BigDecimal(number.toString()).stripTrailingZeros().toPlainString();
        }
        return value instanceof Boolean || value instanceof String ? value : value.toString();
    }
}

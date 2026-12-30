package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.SecretMask;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnectionField;
import io.ontomato.dataengine.dataAdapter.DataAdapterProvider;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.episteme.EpistemeSchema;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import io.ontomato.dataengine.service.PanelFormFields;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.ResourceBundle;
import java.util.function.Predicate;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.springframework.context.i18n.LocaleContextHolder;

final class DataAdapterPanelOperations {
    static final String BUNDLE = "data_adapter_panel";
    static final String MULTI = "multi";
    static final String SAVE_PATH = "/businessConfig/panel/saveDataAdapter";
    static final String ROUTING_PATH = "/businessConfig/panel/saveDataAdapterRouting";
    static final String TEST_PATH = "/businessConfig/panel/testDataAdapter";
    static final String PROBE_PATH = "/businessConfig/checkSandboxPermission";
    private static final String COPY = "panels.dataAdapters.";
    private static final String OBJECT_TYPE = "platform:DataAdapterConfig";
    private static final List<String> AFFECTED_TYPES = List.of(OBJECT_TYPE, "platform:Action");
    private static final String SCHEMA_VERSION = "http://json-schema.org/draft-07/schema#";
    private static final Pattern SOURCE_PROBLEM = Pattern.compile("^dataSources\\[(.+)]$");
    private static final Pattern CLASS_PROBLEM = Pattern.compile("^(?:classDef|classes)\\[(.+)]$");
    private static final Pattern RELATIONSHIP_PROBLEM = Pattern.compile("^(?:relationshipDef|relationship_rule|relationships)\\[(.+)]$");

    static List<Declaration> declarations() {
        var target = JSONObject.of("const", "domain");
        var probe = JSONObject.of(
                "id", "dataAdapters.checkSandboxPermission", "objectType", OBJECT_TYPE,
                "labelKey", COPY + "operations.checkSandboxPermission", "kind", "action", "effect", "write", "batch", false,
                "target", JSONObject.of("source", "input", "input", "config"), "targetKey", target,
                "targetLabelKey", COPY + "sandbox.title", "requiredManagement", BusinessConfigController.CONNECTIONS_PROBE,
                "inputSchema", schema(new JSONObject(), List.of()), "resultSchema", sandboxResultSchema(),
                "request", JSONObject.of("path", PROBE_PATH, "body", "input", "response", "ownerReceipt"),
                "result", JSONObject.of("objects", List.of(), "objectTypes", AFFECTED_TYPES));
        var test = JSONObject.of(
                "id", "dataAdapters.testConnection", "objectType", OBJECT_TYPE,
                "labelKey", COPY + "operations.testConnection", "kind", "action", "effect", "read", "batch", false,
                "target", JSONObject.of("source", "draft"), "targetKey", target, "readTarget", "optionalObject",
                "requiredManagement", List.of(BusinessConfigController.CONNECTIONS_READ, BusinessConfigController.CONNECTIONS_TEST),
                "inputSchema", schema(JSONObject.of(
                        "draft", PanelOperationSchemas.runtimeObject("#/properties/draft/additionalProperties"),
                        "parameters", JSONObject.of("$ref", "#/properties/draft"),
                        "bindingId", JSONObject.of("type", "string", "minLength", 1)), List.of("draft", "parameters")),
                "resultSchema", JSON.parseObject(DataAdapterPanelOperations.class.getResource("/paneloperations/data-adapter-test-result.json")),
                "resultSections", List.of(JSONObject.of("id", "summary", "kind", "fields", "labelKey", COPY + "record.summary"),
                        JSONObject.of("id", "objects", "kind", "records", "labelKey", COPY + "test.colName")),
                "request", JSONObject.of("path", TEST_PATH, "body", "input", "response", "ownerReceipt"));
        return List.of(saveDeclaration("save", SAVE_PATH, target, List.of(
                        BusinessConfigController.CONNECTIONS_READ, BusinessConfigController.CONNECTIONS_CHANGE)),
                saveDeclaration("saveRouting", ROUTING_PATH, target, List.of(BusinessConfigController.CONNECTIONS_READ,
                        OntologyModelController.Operations.READ, BusinessConfigController.CONNECTIONS_CHANGE)),
                new Declaration(probe, new LabelSource(BUNDLE, COPY)), new Declaration(test));
    }

    private static Declaration saveDeclaration(String name, String path, JSONObject target, List<String> permission) {
        return new Declaration(JSONObject.of(
                "id", OBJECT_TYPE + "." + name, "objectType", OBJECT_TYPE, "labelKey", COPY + "operations." + name,
                "kind", "form.save", "effect", "write", "batch", false, "target", JSONObject.of("source", "draft"),
                "targetKey", target, "requiredManagement", permission, "inputSchema", PanelOperationSchemas.formSaveInput(),
                "resultSchema", schema(JSONObject.of("sandboxCapability", sandboxCapabilitySchema(),
                        "adapterMode", JSONObject.of("type", "string")), List.of("adapterMode")),
                "request", JSONObject.of("path", path, "body", "input", "response", "ownerReceipt", "authErrors", "forbiddenHttpError"),
                "result", JSONObject.of("objects", List.of(JSONObject.of("from", "target")), "objectTypes", AFFECTED_TYPES)));
    }

    static JSONObject sandboxResultSchema() {
        return schema(JSONObject.of("sandboxCapability", sandboxCapabilitySchema()), List.of("sandboxCapability"));
    }

    private static JSONObject sandboxCapabilitySchema() {
        var properties = JSONObject.of(
                "status", JSONObject.of("type", "string", "enum", List.of("passed", "failed", "unsupported", "unchecked")),
                "supported", JSONObject.of("type", "boolean"),
                "canCreateAndDrop", JSONObject.of("type", "boolean"),
                "reason", JSONObject.of("type", "string"),
                "probeNote", JSONObject.of("type", "string"),
                "details", PanelOperationSchemas.runtimeObject("#/properties/sandboxCapability/properties/details/additionalProperties"));
        return JSONObject.of("type", "object", "properties", properties, "required", List.copyOf(properties.keySet()),
                "additionalProperties", false);
    }

    private static JSONObject schema(JSONObject properties, List<String> required) {
        var schema = JSONObject.of("type", "object", "properties", properties);
        if (!required.isEmpty()) schema.put("required", required);
        schema.put("additionalProperties", false);
        schema.put("$schema", SCHEMA_VERSION);
        return schema;
    }

    private final DataAdapterRegistry registry;
    private final ResourceBundle copy;

    DataAdapterPanelOperations(DataAdapterRegistry registry) {
        this.registry = registry;
        copy = PanelOperationBundles.bundle(BUNDLE, LocaleContextHolder.getLocale());
    }

    static String text(Locale locale, String key) {
        return PanelOperationBundles.text(BUNDLE, locale, COPY + key);
    }

    record TestOutcome(int status, JSONObject receipt) {}

    record Prepared(String mode, JSONObject payload, JSONObject refusal, TestOutcome testError, JSONArray rows,
            List<String> classes, List<String> relationships) {}

    private static Prepared rejected(String code, JSONArray errors) {
        return rejected(code, errors.getJSONObject(0).getString("message"), errors);
    }

    private static Prepared rejected(String code, String message, JSONArray errors) {
        return new Prepared(null, null, refusal(code, message, errors), null, null, List.of(), List.of());
    }

    private static JSONObject refusal(String code, String message, JSONArray errors) {
        return JSONObject.of("kind", "refusal", "code", code, "message", message, "errors", errors);
    }

    private static JSONObject fieldError(String field, String code, String message) {
        return JSONObject.of("field", field, "code", code, "message", message);
    }

    String text(String key) {
        return copy.getString(COPY + key);
    }

    private String text(String key, String argument, String value) {
        return text(key).replace("{" + argument + "}", value);
    }

    private String adapterUnavailable(String type) {
        return text("errors.adapterNotInstalled", "type", type.isEmpty() ? "—" : type);
    }

    private static String string(JSONObject values, String key) {
        return values.get(key) instanceof String value ? value : "";
    }

    private static JSONObject object(JSONObject values, String key) {
        return values.get(key) instanceof JSONObject value ? value : new JSONObject();
    }

    private static JSONArray array(JSONObject values, String key) {
        return values.get(key) instanceof JSONArray value ? value : new JSONArray();
    }

    private static JSONObject merge(JSONObject base, JSONObject values, List<String> submittedFields) {
        return submittedFields == null ? values : PanelFormFields.withSubmitted(base, values, submittedFields);
    }

    private String fieldLabel(DataAdapterConnectionField field) {
        if (field.label() != null && !field.label().isEmpty()) return field.label();
        String known = switch (field.name()) {
            case "jdbcUrl" -> "url";
            case "token" -> "accessToken";
            default -> field.name();
        };
        String key = "connectionFields." + known;
        if (copy.containsKey(COPY + key)) return text(key);
        String label = field.name().replaceAll("([a-z0-9])([A-Z])", "$1 $2")
                .replaceAll("[_-]+", " ").replaceAll("\\s+", " ").trim();
        return label.isEmpty() ? label : label.substring(0, 1).toUpperCase(Locale.ROOT) + label.substring(1);
    }

    private JSONObject connection(DataAdapterProvider provider, JSONObject incoming, DataAdapterConnection stored,
            String path, JSONArray errors, boolean keepBlankSecrets) {
        return connection(provider, incoming, stored, path, errors, name -> keepBlankSecrets);
    }

    private JSONObject connection(DataAdapterProvider provider, JSONObject incoming, DataAdapterConnection stored,
            String path, JSONArray errors, Predicate<String> keepBlankSecret) {
        var connection = new JSONObject();
        for (var field : provider.connectionFieldDefinitions()) {
            String name = field.name();
            String value = string(incoming, name);
            boolean secret = field.secret() || DataAdapterConnectionField.isSecretName(name);
            if (secret && value.isEmpty() && keepBlankSecret.test(name)
                    && stored != null && stringValuePresent(stored.get(name))) {
                connection.put(name, SecretMask.PREFIX);
            } else if (field.required() && (secret ? value.isEmpty() : value.isBlank())) {
                errors.add(fieldError(path + "/" + PanelFormFields.pointer(name), "required",
                        text("errors.fieldRequired", "field", fieldLabel(field))));
            } else if (!value.isEmpty()) {
                connection.put(name, value);
            }
        }
        return connection;
    }

    private static boolean stringValuePresent(String value) {
        return value != null && !value.isEmpty();
    }

    private static List<DataSourceEntry> sources(MultiDataSourceDefinition multi) {
        return multi == null ? List.of() : multi.getDataSources();
    }

    private static JSONArray editableRows(List<DataSourceEntry> sources) {
        return new JSONArray(sources.stream().filter(source -> !source.isBuiltin())
                .map(source -> JSONObject.of("id", source.getId(), "label", source.getLabel(), "readOnly", source.isReadOnly(),
                        "adapter", JSONObject.of("adapterType", source.getAdapterType(), "connection", source.getConnection())))
                .toList());
    }

    private static JSONObject adapterDraft(JSONObject row) {
        return row.get("adapter") instanceof JSONObject adapter ? adapter : row;
    }

    private static LinkedHashMap<String, String> routeValues(JSONArray rows, String name, String value) {
        var routes = new LinkedHashMap<String, String>();
        for (Object item : rows) {
            if (item instanceof JSONObject row && !string(row, name).isEmpty()) {
                routes.put(string(row, name), string(row, value).trim());
            }
        }
        return routes;
    }

    private static JSONArray routes(Map<String, String> values, String field) {
        var routes = new JSONArray();
        values.forEach((name, value) -> {
            if (!value.isEmpty()) routes.add(JSONObject.of("forOntoMap", name, field, value));
        });
        return routes;
    }

    private static JSONArray classRows(MultiDataSourceDefinition multi) {
        return multi == null ? new JSONArray() : new JSONArray(multi.getClasses().stream()
                .map(route -> JSONObject.of("className", route.getForOntoMap(), "sourceId", route.getSourceId())).toList());
    }

    private static JSONArray relationshipRows(MultiDataSourceDefinition multi) {
        return multi == null ? new JSONArray() : new JSONArray(multi.getRelationships().stream()
                .map(route -> JSONObject.of("relationship", route.getForOntoMap(), "realEdge", route.getRealEdge())).toList());
    }

    Prepared prepareSave(BusinessConfig stored, JSONObject values, List<String> submitted) {
        String current = Objects.requireNonNullElse(stored.getDataAdapter(), "");
        String mode = string(merge(JSONObject.of("adapterMode", current), values, submitted), "adapterMode").trim();
        if (!registry.isAvailableForConfiguration(mode)) {
            String message = registry.isPendingRemoval(mode)
                    ? registry.pendingRemovalMessage(mode) : adapterUnavailable(mode);
            return rejected("INVALID_DATA_ADAPTER", JSONArray.of(fieldError("/adapterMode", "invalid_option", message)));
        }
        var multi = stored.getMultiDataSource();
        var errors = new JSONArray();
        if (!MULTI.equals(mode)) {
            var previous = stored.getDataAdapterConnections().get(mode);
            JSONObject merged = merge(JSONObject.of("connection", previous), values, submitted);
            JSONObject connection = connection(registry.provider(mode), object(merged, "connection"), previous,
                    "/connection", errors, submitted == null);
            if (!errors.isEmpty()) return rejected("INVALID_DATA_ADAPTER", errors);
            return new Prepared(mode, JSONObject.of("type", mode, "properties", connection), null, null, null, List.of(), List.of());
        }

        var storedSources = sources(multi);
        var merged = merge(JSONObject.of("dataSources", editableRows(storedSources), "classRoutes", classRows(multi),
                "relationshipRoutes", relationshipRows(multi)), values, submitted);
        var rows = array(merged, "dataSources");
        if (rows.isEmpty()) errors.add(fieldError("/dataSources", "required", text("errors.noDataSources")));

        var builtin = storedSources.stream().filter(DataSourceEntry::isBuiltin).toList();
        var builtinIds = builtin.stream().map(DataSourceEntry::getId).collect(Collectors.toSet());
        var seen = new HashSet<String>();
        var result = new JSONArray();
        for (int i = 0; i < rows.size(); i++) {
            var row = rows.get(i) instanceof JSONObject value ? value : new JSONObject();
            String path = "/dataSources/" + i;
            String id = string(row, "id").trim();
            if (id.isEmpty()) {
                errors.add(fieldError(path + "/id", "required", text("errors.sourceIdRequired")));
            } else if (builtinIds.contains(id)) {
                errors.add(fieldError(path + "/id", "already_exists", text("errors.builtinSourceIdReserved", "id", id)));
            } else if (!seen.add(id)) {
                errors.add(fieldError(path + "/id", "already_exists", text("errors.duplicateSourceId", "id", id)));
            }

            JSONObject adapter = adapterDraft(row);
            String type = string(adapter, "adapterType");
            if (MULTI.equals(type) || !registry.isAvailableForConfiguration(type)) {
                String message = registry.isPendingRemoval(type)
                        ? registry.pendingRemovalMessage(type) : adapterUnavailable(type);
                errors.add(fieldError(path + "/adapter/adapterType", "invalid_option", message));
                continue;
            }
            Predicate<String> keepBlankSecret = name -> submitted == null
                    || !submitted.contains(path + "/adapter/connection/" + PanelFormFields.pointer(name));
            JSONObject connection = connection(registry.provider(type), object(adapter, "connection"),
                    storedSourceConnection(multi, id, type), path + "/adapter/connection", errors, keepBlankSecret);
            result.add(JSONObject.of("id", id, "label", string(row, "label"), "readOnly", Boolean.TRUE.equals(row.get("readOnly")),
                    "adapterType", type, "connection", connection));
        }
        if (!errors.isEmpty()) return rejected("INVALID_MULTI_DATA_SOURCE", errors);
        result.addAll(builtin);
        var classRows = submitted == null && !(values.get("classRoutes") instanceof JSONArray)
                ? classRows(multi) : array(merged, "classRoutes");
        var relationshipRows = submitted == null && !(values.get("relationshipRoutes") instanceof JSONArray)
                ? relationshipRows(multi) : array(merged, "relationshipRoutes");
        var definition = JSONObject.of("dataSources", result,
                "classes", routes(routeValues(classRows, "className", "sourceId"), "sourceId"),
                "relationships", routes(routeValues(relationshipRows, "relationship", "realEdge"), "realEdge"));
        return new Prepared(MULTI, definition, null, null, rows, List.of(), List.of());
    }

    private static DataAdapterConnection storedSourceConnection(MultiDataSourceDefinition multi, String id, String type) {
        DataSourceEntry source = multi == null ? null : multi.source(id);
        return source != null && source.getAdapterType().equals(type) ? source.getConnection() : null;
    }

    Prepared prepareRouting(BusinessConfig stored, JSONObject outline, JSONObject values, List<String> submitted) {
        var multi = stored.getMultiDataSource();
        var storedSources = sources(multi);
        if (storedSources.isEmpty()) {
            return rejected("INVALID_MULTI_DATA_SOURCE", text("multiSourceSaveSourcesFirst"), new JSONArray());
        }

        var classNames = outline.getJSONArray("classDefs").stream().map(item -> ((JSONObject) item).getString("name")).toList();
        var relationshipNames = List.copyOf(outline.getJSONObject("relationshipDefs").keySet());
        var oldClasses = routeValues(classRows(multi), "className", "sourceId");
        var oldRelationships = routeValues(relationshipRows(multi), "relationship", "realEdge");
        var classRows = new JSONArray(classNames.stream().map(name ->
                JSONObject.of("className", name, "sourceId", oldClasses.getOrDefault(name, ""))).toList());
        var relationshipRows = new JSONArray(relationshipNames.stream().map(name ->
                JSONObject.of("relationship", name, "realEdge", oldRelationships.getOrDefault(name, ""))).toList());
        var merged = merge(JSONObject.of("classRoutes", classRows, "relationshipRoutes", relationshipRows), values, submitted);
        var classes = routeValues(array(merged, "classRoutes"), "className", "sourceId");
        var relationships = routeValues(array(merged, "relationshipRoutes"), "relationship", "realEdge");
        // The form omits managed classes, but explicit attempts to route them must reach the owner's validator.
        classes.keySet().removeIf(name -> !classNames.contains(name) && !EpistemeSchema.isManagedClass(stored.getEpisteme(), name));
        relationships.keySet().retainAll(relationshipNames);
        if (submitted != null && !submitted.contains("/classRoutes")) oldClasses.forEach(classes::putIfAbsent);
        if (submitted != null && !submitted.contains("/relationshipRoutes")) oldRelationships.forEach(relationships::putIfAbsent);
        var definition = JSONObject.of("dataSources", storedSources,
                "classes", routes(classes, "sourceId"), "relationships", routes(relationships, "realEdge"));
        return new Prepared(MULTI, definition, null, null, editableRows(storedSources), classNames, relationshipNames);
    }


    Prepared prepareTest(BusinessConfig stored, JSONObject draft, Object sourceParameter) {
        if (sourceParameter != null && !(sourceParameter instanceof String)) {
            return new Prepared(null, null, null, testOutcome(400, "refusal", "INVALID_REQUEST", text("test.selectSource")),
                    null, List.of(), List.of());
        }
        String mode = string(draft, "adapterMode").trim();
        if (mode.isEmpty()) mode = Objects.requireNonNullElse(stored.getDataAdapter(), "");
        JSONObject candidate = object(draft, "connection");
        DataAdapterConnection saved = stored.getDataAdapterConnections().get(mode);
        String sourceId = "";
        if (MULTI.equals(mode)) {
            var rows = array(draft, "dataSources");
            String requested = sourceParameter instanceof String value ? value.trim() : "";
            JSONObject chosen = null;
            if (!requested.isEmpty()) {
                for (Object item : rows) {
                    if (item instanceof JSONObject row && requested.equals(string(row, "id").trim())) {
                        chosen = row;
                        break;
                    }
                }
                if (chosen == null) return testRejected("DATA_SOURCE_NOT_FOUND", text("errors.unknownSource", "id", requested));
            } else if (rows.size() == 1 && rows.get(0) instanceof JSONObject row && !string(row, "id").isBlank()) {
                chosen = row;
            } else {
                return testRejected("DATA_SOURCE_REQUIRED", text("test.selectSource"));
            }
            sourceId = string(chosen, "id").trim();
            var adapter = adapterDraft(chosen);
            mode = string(adapter, "adapterType");
            candidate = object(adapter, "connection");
            saved = storedSourceConnection(stored.getMultiDataSource(), sourceId, mode);
        }
        if (MULTI.equals(mode) || !registry.isInstalled(mode)) {
            return testRejected("INVALID_DATA_ADAPTER", adapterUnavailable(mode));
        }
        var errors = new JSONArray();
        var properties = connection(registry.provider(mode), candidate, saved, "/connection", errors, true);
        if (!errors.isEmpty()) return testRejected("INVALID_DATA_ADAPTER", errors.getJSONObject(0).getString("message"));
        var payload = JSONObject.of("type", mode, "properties", properties);
        if (!sourceId.isEmpty()) payload.put("sourceId", sourceId);
        return new Prepared(mode, payload, null, null, null, List.of(), List.of());
    }

    private static Prepared testRejected(String code, String message) {
        return new Prepared(null, null, null, testOutcome(422, "refusal", code, message), null, List.of(), List.of());
    }

    private static TestOutcome testOutcome(int status, String kind, String code, String message) {
        return new TestOutcome(status, JSONObject.of("kind", kind, "code", code, "message", message));
    }

    TestOutcome testReceipt(JSONObject envelope) {
        if (!envelope.getBooleanValue("success")) {
            return testOutcome(422, "refusal", "DATA_ADAPTER_TEST_FAILED", envelope.getString("message") == null
                    ? text("test.failed") : envelope.getString("message"));
        }
        var report = envelope.getJSONObject("data");
        String kind = report.getString("kind");
        if (!validReport(report, kind)) return testOutcome(502, "failure", "INVALID_TEST_REPORT", text("test.invalidReport"));
        boolean catalog = "catalog".equals(kind);
        var summary = new JSONArray();
        summary.add(item("test.duration", report.getString("elapsedMs") + " ms"));
        String product = report.getString("databaseProduct");
        String version = Objects.requireNonNullElse(report.getString("databaseVersion"), "");
        summary.add(item(catalog ? "test.database" : "test.searchEngine", (product + " " + version).trim()));
        var columns = JSONArray.of(JSONObject.of("key", "name", "label", text("test.colName")));
        var rows = new JSONArray();
        if (catalog) {
            summary.add(item("test.driver", (report.getString("driverName") + " " + report.getString("driverVersion")).trim()));
            if (report.get("catalog") != null) summary.add(item("test.catalog", report.getString("catalog")));
            if (report.get("schema") != null) summary.add(item("test.schema", report.getString("schema")));
            columns.add(JSONObject.of("key", "type", "label", text("test.colType")));
            for (Object value : report.getJSONArray("tables")) {
                var table = (Map<?, ?>) value;
                rows.add(JSONObject.of("name", table.get("name"), "type", table.get("type")));
            }
        } else {
            if (report.get("clusterName") != null) summary.add(item("test.cluster", report.getString("clusterName")));
            for (Object name : report.getJSONArray("indices")) rows.add(JSONObject.of("name", name));
        }
        return new TestOutcome(200, JSONObject.of("kind", "success", "data", JSONObject.of("kind", "sections",
                "banner", JSONObject.of("tone", "success", "title", text("test.succeeded")),
                "sections", JSONArray.of(
                        JSONObject.of("id", "summary", "label", text("record.summary"), "kind", "fields", "items", summary),
                        JSONObject.of("id", "objects", "kind", "records", "columns", columns, "rows", rows,
                                "label", text(catalog ? "test.tablesHeading" : "test.indicesHeading", "count", Integer.toString(rows.size())),
                                "emptyText", text(catalog ? "test.noTables" : "test.noIndices"))))));
    }

    private JSONObject item(String key, String value) {
        return JSONObject.of("label", text(key), "value", value);
    }

    private static boolean validReport(JSONObject report, String kind) {
        if (!(report.get("elapsedMs") instanceof Number) || !(report.get("databaseProduct") instanceof String)) return false;
        if ("catalog".equals(kind)) {
            return report.get("databaseVersion") instanceof String && report.get("driverName") instanceof String
                    && report.get("driverVersion") instanceof String && nullableString(report, "catalog")
                    && nullableString(report, "schema") && report.get("tables") instanceof List<?> tables
                    && tables.stream().allMatch(table -> table instanceof Map<?, ?> row && row.get("name") instanceof String
                    && row.get("type") instanceof String type && List.of("TABLE", "VIEW", "COLLECTION").contains(type));
        }
        return "search".equals(kind) && nullableString(report, "databaseVersion") && nullableString(report, "clusterName")
                && report.get("indices") instanceof List<?> indices && indices.stream().allMatch(String.class::isInstance);
    }

    private static boolean nullableString(JSONObject report, String key) {
        return report.containsKey(key) && (report.get(key) == null || report.get(key) instanceof String);
    }

    JSONObject saveReceipt(Prepared prepared, JSONObject envelope) {
        if (envelope.getBooleanValue("success")) {
            var data = envelope.getJSONObject("data");
            data.put("adapterMode", prepared.mode());
            var receipt = JSONObject.of("kind", "success", "data", data);
            var capability = data.getJSONObject("sandboxCapability");
            String status = capability == null ? null : capability.getString("status");
            if ("failed".equals(status)) {
                String reason = Objects.requireNonNullElse(capability.getString("reason"), "").trim();
                receipt.put("tone", "warning");
                receipt.put("message", text("sandbox.savedFailed", "reason", reason).trim());
            } else if ("unsupported".equals(status)) {
                receipt.put("tone", "info");
                receipt.put("message", text("sandbox.savedUnsupported"));
            } else {
                receipt.put("message", text("saved"));
            }
            return receipt;
        }
        var data = envelope.getJSONObject("data");
        if (data != null && !data.getJSONArray("problems").isEmpty()) {
            var errors = new JSONArray();
            var details = new JSONArray();
            for (Object item : data.getJSONArray("problems")) {
                var problem = JSONObject.from(item);
                String path = problem.getString("path");
                String detail = problem.getString("detail");
                errors.add(problemField(prepared, path, detail));
                details.add(JSONObject.of("path", path, "message", detail));
            }
            String summary = errors.stream().map(item -> ((JSONObject) item).getString("message")).collect(Collectors.joining("; "));
            var refusal = refusal("MULTI_DATA_SOURCE_REJECTED", text("errors.multiSourceRejected", "details", summary), errors);
            refusal.put("details", JSONObject.of("problems", details));
            return refusal;
        }
        String code = MULTI.equals(prepared.mode()) ? "MULTI_DATA_SOURCE_SAVE_FAILED" : "DATA_ADAPTER_SAVE_FAILED";
        String message = Objects.requireNonNullElse(envelope.getString("message"), text("errors.saveFailed"));
        return JSONObject.of("kind", "failure", "code", code, "message", message);
    }

    private static JSONObject problemField(Prepared prepared, String path, String detail) {
        String message = path + ": " + detail;
        String lower = detail.toLowerCase(Locale.ROOT);
        if ("dataSources".equals(path)) return fieldError("/dataSources", "invalid_array", message);
        var source = SOURCE_PROBLEM.matcher(path);
        if (source.matches()) {
            String id = source.group(1);
            for (int i = 0; i < prepared.rows().size(); i++) {
                if (id.equals(Integer.toString(i)) || id.equals(string(prepared.rows().getJSONObject(i), "id").trim())) {
                    String field = "/dataSources/" + i;
                    if (lower.contains("adapter") || lower.contains("multi source") || lower.contains("installed"))
                        return fieldError(field + "/adapter/adapterType", "invalid_option", message);
                    if (lower.contains("id"))
                        return fieldError(field + "/id", lower.contains("duplicate") ? "already_exists" : "invalid_format", message);
                    return fieldError(field, "invalid_object", message);
                }
            }
            return fieldError("/dataSources", "invalid_array", message);
        }
        var clazz = CLASS_PROBLEM.matcher(path);
        if (clazz.matches()) {
            int i = prepared.classes().indexOf(clazz.group(1));
            return fieldError(i < 0 ? "/adapterMode" : "/classRoutes/" + i + "/sourceId", "invalid_option", message);
        }
        var relationship = RELATIONSHIP_PROBLEM.matcher(path);
        if (relationship.matches()) {
            int i = prepared.relationships().indexOf(relationship.group(1));
            if (path.startsWith("relationship_rule[")) {
                return fieldError(i < 0 ? "/adapterMode" : "/relationshipRoutes/" + i, "invalid_format", message);
            }
            if (i < 0) return fieldError("/relationshipRoutes", "invalid_array", message);
            return fieldError("/relationshipRoutes/" + i + (lower.contains("edge") ? "/realEdge" : ""), "invalid_format", message);
        }
        return fieldError("/adapterMode", "invalid_format", message);
    }
}

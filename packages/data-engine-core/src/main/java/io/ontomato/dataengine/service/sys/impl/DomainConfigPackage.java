package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.DomainDataTable.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.MapperFeature;
import com.fasterxml.jackson.databind.cfg.CoercionAction;
import com.fasterxml.jackson.databind.cfg.CoercionInputShape;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.type.LogicalType;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.metricView.OriginCheckResult;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.OwnerRefusal;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Date;
import java.util.EnumMap;
import java.util.HashSet;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;
import java.util.regex.Pattern;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

public record DomainConfigPackage(
        String sourceDomain,
        boolean backup,
        List<Member> members,
        Map<DomainDataTable, List<Row>> tables,
        List<LegacyManagementOperationRow> legacyManagementOperations) {
    static final String FORMAT = "ontomato-domain-config";
    static final int VERSION = 4;
    /** 5.0 packages: everything of the current format except derived user attribute definitions, which 5.0 had none of. */
    static final int VERSION_WITHOUT_ATTRIBUTE_SOURCES = 3;
    static final String LEGACY_MANAGEMENT_OPERATION_TABLE = "management_policy_operation";
    static final String RETAINED_TARGET = "retained_asset_target";
    private static final Pattern VERSION_419 = Pattern.compile("^[vV]?4\\.1\\.9(?:[-+].*)?$");

    private static final JsonMapper INPUT_JSON = JsonMapper.builder()
            .disable(MapperFeature.ALLOW_COERCION_OF_SCALARS)
            .disable(DeserializationFeature.ACCEPT_FLOAT_AS_INT)
            .enable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, DeserializationFeature.FAIL_ON_NUMBERS_FOR_ENUMS,
                    DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .withCoercionConfig(LogicalType.Textual, coercions -> coercions
                    .setCoercion(CoercionInputShape.Integer, CoercionAction.Fail)
                    .setCoercion(CoercionInputShape.Float, CoercionAction.Fail)
                    .setCoercion(CoercionInputShape.Boolean, CoercionAction.Fail))
            .build();
    private static final TypeReference<List<String>> STRINGS = new TypeReference<>() {};
    private static final TypeReference<Map<String, Object>> RULE = new TypeReference<>() {};

    public static final class Refusal extends IllegalArgumentException {
        Refusal(String message) { super(message); }
    }

    record Member(int number, String id, String loginCode, String userName, boolean administrator) {}

    record LegacyManagementOperationRow(int number, String policyId, String operationId) {
        IllegalArgumentException invalid(String reason) {
            return new Refusal(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": " + reason);
        }

        <T> T save(Supplier<T> owner) {
            return runBoundaryCheck(owner, this::invalid);
        }
    }

    static void requireVersion(JsonNode bundle, Locale locale) {
        if (bundle == null || !FORMAT.equals(bundle.path("format").textValue()))
            throw invalid("Unsupported configuration package");
        var version = bundle.path("formatVersion");
        var source = bundle.path("sourceProductVersion");
        if (integerEquals(version, 1) || (source.isTextual() && VERSION_419.matcher(source.textValue()).matches())) {
            throw invalid("en".equals(locale.getLanguage())
                    ? "Configuration packages from 4.1.9 cannot be imported. Upgrade to 5.0 and export again."
                    : "不支持导入 4.1.9 导出的配置包。请先升级到 5.0，再重新导出。");
        }
        if (integerEquals(version, 2))
            throw invalid("en".equals(locale.getLanguage())
                    ? "Version 2 configuration packages must be exported again with the new version."
                    : "不支持导入 v2 配置包，请用新版重新导出。");
        if (!integerEquals(version, VERSION) && !integerEquals(version, VERSION_WITHOUT_ATTRIBUTE_SOURCES))
            throw invalid("Unsupported configuration package format version");
        if (!source.isMissingNode() && (!source.isTextual() || source.textValue().isBlank()))
            throw invalid("Invalid sourceProductVersion");
    }

    static boolean backup(String kind) {
        if ("backup".equals(kind)) return true;
        if ("release".equals(kind)) return false;
        throw invalid("Unknown package kind");
    }

    static DomainConfigPackage parse(JsonNode bundle, JsonNode expectedTables, String target, Locale locale) {
        requireVersion(bundle, locale);
        String source = bundle.path("domain").path("id").textValue();
        if (source == null || source.isEmpty()) throw invalid("Invalid package domain.id");
        boolean backup = backup(bundle.path("kind").textValue());
        if (backup && !source.equals(target)) throw invalid("A backup can only be restored to its original domain");
        Set<DomainDataTable> absent = integerEquals(bundle.path("formatVersion"), VERSION_WITHOUT_ATTRIBUTE_SOURCES)
                ? Set.of(SYS_PERMISSION_ATTR_SOURCE) : Set.of();
        JsonNode bundleTables = bundle.path("tables");
        boolean legacyManagement = bundleTables.isObject()
                && bundleTables.has(LEGACY_MANAGEMENT_OPERATION_TABLE)
                && !bundleTables.has(MANAGEMENT_POLICY_GROUP.key());
        Set<DomainDataTable> absentWithLegacy = legacyManagement
                ? union(absent, MANAGEMENT_POLICY_GROUP) : absent;
        var tables = parseTables(bundleTables, source, backup, absentWithLegacy, legacyManagement);
        var legacyManagementOperations = legacyManagement
                ? parseLegacyManagementOperations(bundleTables.path(LEGACY_MANAGEMENT_OPERATION_TABLE), source)
                : List.<LegacyManagementOperationRow>of();
        requireTableSet(expectedTables, Set.of(), false);
        var members = parseMembers(bundle.path("users"));
        return new DomainConfigPackage(source, backup, members, tables, legacyManagementOperations);
    }

    private static Set<DomainDataTable> union(Set<DomainDataTable> base, DomainDataTable extra) {
        Set<DomainDataTable> copy = new HashSet<>(base);
        copy.add(extra);
        return Set.copyOf(copy);
    }

    /** The input holds exactly the package tables except the {@code absent} ones of an older format. */
    private static void requireTableSet(JsonNode input, Set<DomainDataTable> absent, boolean legacyManagement) {
        int expectedCount = DomainDataTable.CONFIG_PACKAGE_TABLES.size() - absent.size() + (legacyManagement ? 1 : 0);
        if (input == null || !input.isObject() || input.size() != expectedCount)
            throw invalid("Incomplete or unknown table set");
        for (DomainDataTable table : DomainDataTable.CONFIG_PACKAGE_TABLES)
            if (!absent.contains(table) && !input.path(table.key()).isArray()) throw invalid("Missing table " + table.key());
        if (legacyManagement && !input.path(LEGACY_MANAGEMENT_OPERATION_TABLE).isArray())
            throw invalid("Missing table " + LEGACY_MANAGEMENT_OPERATION_TABLE);
    }

    private static List<LegacyManagementOperationRow> parseLegacyManagementOperations(JsonNode input, String domain) {
        List<LegacyManagementOperationRow> rows = new ArrayList<>();
        Set<List<String>> keys = new HashSet<>();
        for (JsonNode inputRow : input) {
            int number = rows.size() + 1;
            if (!(inputRow instanceof ObjectNode object))
                throw invalid(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": expected an object");
            String rowDomain = null;
            String policyId = null;
            String operationId = null;
            var fields = object.fields();
            while (fields.hasNext()) {
                var entry = fields.next();
                String column = entry.getKey();
                JsonNode value = entry.getValue();
                if (!Set.of("domain_id", "policy_id", "operation_id").contains(column))
                    throw new Refusal(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": unknown column " + column);
                if (!value.isTextual())
                    throw new Refusal(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": invalid JSON type for column " + column);
                switch (column) {
                    case "domain_id" -> rowDomain = value.textValue();
                    case "policy_id" -> policyId = value.textValue();
                    case "operation_id" -> operationId = value.textValue();
                    default -> { }
                }
            }
            if (policyId == null || policyId.isEmpty())
                throw new Refusal(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": missing or empty policy_id");
            if (operationId == null || operationId.isEmpty())
                throw new Refusal(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": missing or empty operation_id");
            if (!domain.equals(rowDomain))
                throw new Refusal(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": foreign or missing domain_id");
            if (!keys.add(List.of(policyId, operationId)))
                throw new Refusal(LEGACY_MANAGEMENT_OPERATION_TABLE + " row " + number + ": duplicate package key");
            rows.add(new LegacyManagementOperationRow(number, policyId, operationId));
        }
        return List.copyOf(rows);
    }

    /** Tables an older format does not carry are read as empty: that format had no rows of them. */
    private static Map<DomainDataTable, List<Row>> parseTables(
            JsonNode input, String domain, boolean backup, Set<DomainDataTable> absent, boolean legacyManagement) {
        requireTableSet(input, absent, legacyManagement);
        Map<DomainDataTable, List<Row>> tables = new EnumMap<>(DomainDataTable.class);
        for (DomainDataTable table : DomainDataTable.CONFIG_PACKAGE_TABLES) {
            List<Row> rows = new ArrayList<>();
            Set<List<JsonNode>> keys = new HashSet<>();
            for (JsonNode inputRow : input.path(table.key())) {
                int number = rows.size() + 1;
                if (!(inputRow instanceof ObjectNode object))
                    throw invalid(table.key() + " row " + number + ": expected an object");
                Row row = new Row(table, number, new LinkedHashMap<>(), new HashMap<>());
                object.fields().forEachRemaining(entry -> {
                    String column = entry.getKey();
                    JsonNode value = entry.getValue();
                    if (table == OBJECT_POLICY_GRANT && RETAINED_TARGET.equals(column)) {
                        if (!backup || !value.isBoolean() || !value.booleanValue())
                            throw row.invalid(column + " is only allowed as true in a same-domain backup");
                        row.values().put(column, true);
                        return;
                    }
                    Class<?> type = table.columns.get(column);
                    if (type == null) throw row.invalid("unknown column " + column);
                    row.values().put(column, row.value(column, type, value));
                });
                for (String key : table.keys()) {
                    if ("scope".equals(key)) continue;
                    if ("target_key".equals(key)) {
                        if (row.text(key) == null) throw row.invalid("missing " + key);
                    } else row.required(key);
                }
                if (!keys.add(table.keys().stream().map(key -> object.path(key).isMissingNode()
                        ? com.fasterxml.jackson.databind.node.NullNode.getInstance() : object.path(key)).toList()))
                    throw row.invalid("duplicate package key");
                if (table.domainColumn() != null && !domain.equals(row.text(table.domainColumn())))
                    throw row.invalid("foreign or missing " + table.domainColumn());
                parsePayloads(row);
                rows.add(row);
            }
            tables.put(table, rows);
        }
        return tables;
    }

    private static List<Member> parseMembers(JsonNode input) {
        if (!input.isArray()) throw invalid("Invalid package users");
        Set<String> ids = new HashSet<>();
        Set<String> logins = new HashSet<>();
        List<Member> members = new ArrayList<>();
        for (JsonNode row : input) {
            int number = members.size() + 1;
            String id = row.path("id").textValue();
            String login = row.path("loginCode").textValue();
            var name = row.path("userName");
            if (id == null || id.isEmpty() || login == null || login.isEmpty()
                    || !(name.isTextual() || name.isNull() || name.isMissingNode())
                    || !(integerEquals(row.path("isAdmin"), 0) || integerEquals(row.path("isAdmin"), 1)))
                throw invalid("users row " + number + ": invalid id, loginCode, userName or isAdmin");
            if (!ids.add(id) || !logins.add(login)) throw invalid("users row " + number + ": duplicate id or loginCode");
            members.add(new Member(number, id, login, name.textValue(), integerEquals(row.path("isAdmin"), 1)));
        }
        if (members.stream().filter(Member::administrator).count() != 1)
            throw invalid("The package must contain exactly one built-in domain administrator");
        return members;
    }

    static Map<String, Class<?>> columns(TableDesc entity) {
        Map<String, Class<?>> types = new LinkedHashMap<>();
        for (var column : entity.columns) types.put(column.columnName(), column.field().getType());
        return types;
    }

    private static void parsePayloads(Row row) {
        switch (row.table()) {
            case JSON_RULE -> {
                Map<String, Object> rule = row.parse("content", INPUT_JSON.readerFor(RULE));
                requireRuleShape(row, rule);
            }
            case FUNCTION -> {
                row.parse("files", INPUT_JSON.readerFor(List.class));
                row.parse("parameters", INPUT_JSON.readerFor(List.class));
                row.parse("return_def", INPUT_JSON.readerFor(Map.class));
                row.parse("source_artifact", INPUT_JSON.readerFor(Map.class));
                row.parse("code_segments", INPUT_JSON.readerFor(List.class));
                row.parse("business_meaning", INPUT_JSON.readerFor(BusinessMeaning.class));
                row.parse("frozen_write_classes", INPUT_JSON.readerFor(STRINGS));
            }
            case ACTION -> {
                row.parse("submission_criteria", INPUT_JSON.readerFor(JSONObject.class));
                row.parse("target", INPUT_JSON.readerFor(ActionTarget.class));
                row.parse("coauthor_ids", INPUT_JSON.readerFor(STRINGS));
            }
            case METRIC_VIEW -> {
                row.parse("match_questions", INPUT_JSON.readerFor(STRINGS));
                row.parse("origin_check_result", INPUT_JSON.readerFor(OriginCheckResult.class));
                row.parse("workflow_source", INPUT_JSON.readerFor(MetricView.WorkflowSource.class));
            }
            case METRIC_VIEW_BINDING -> {
                row.parse("parameters", INPUT_JSON.readerFor(JSONObject.class));
                row.parse("match_questions", INPUT_JSON.readerFor(STRINGS));
            }
            case KNOWLEDGEINDEX -> row.parse("knowledge_tags", INPUT_JSON.readerFor(STRINGS));
            case OBJECT_POLICY_GRANT -> row.parse("scope", INPUT_JSON.readerFor(GrantScope.class));
            default -> { }
        }
    }

    private static void requireRuleShape(Row row, Map<String, Object> rule) {
        if (rule == null || !(rule.get("classDef") instanceof List<?> definitions))
            throw row.invalid("content requires a classDef array");
        for (Object entry : definitions) {
            if (!(entry instanceof Map<?, ?> definition) || invalidType(definition.get("className"), String.class)
                    || !(definition.get("attrs") instanceof List<?> attributes))
                throw row.invalid("content requires classes with a className and attrs array");
            for (Object raw : attributes) {
                if (!(raw instanceof Map<?, ?> attr) || invalidType(attr.get("name"), String.class)
                        || invalidType(attr.get("enable"), Boolean.class) || invalidType(attr.get("primaryKey"), Boolean.class)
                        || invalidType(attr.get("type"), String.class))
                    throw row.invalid("content contains an attribute with invalid name, type, enable or primaryKey");
            }
        }
    }

    private static boolean invalidType(Object value, Class<?> type) {
        return value != null && !type.isInstance(value);
    }
    record Row(DomainDataTable table, int number, Map<String, Object> values, Map<String, Object> payloads) {
        String text(String field) { return (String) values.get(field); }
        Long longValue(String field) { return (Long) values.get(field); }
        Integer intValue(String field) { return (Integer) values.get(field); }
        boolean flag(String field) { return Boolean.TRUE.equals(values.get(field)); }
        Timestamp timestamp(String field) { return (Timestamp) values.get(field); }
        JsonNode node(String field) {
            return values.get(field) instanceof JsonNode node ? node : com.fasterxml.jackson.databind.node.NullNode.getInstance();
        }

        @SuppressWarnings("unchecked")
        <T> T payload(String field) { return (T) payloads.get(field); }

        String required(String field) {
            String value = text(field);
            if (value == null || value.isEmpty()) throw invalid("missing or empty " + field);
            return value;
        }

        IllegalArgumentException invalid(String reason) {
            return new Refusal(table.key() + " row " + number + ": " + reason);
        }

        <T> T parse(String field, ObjectReader reader) {
            try {
                Object value = values.get(field);
                T result = value == null ? null
                        : value instanceof String text ? reader.readValue(text) : reader.readValue((JsonNode) value);
                payloads.put(field, result);
                return result;
            } catch (JsonProcessingException error) {
                throw invalid(field + ": " + error.getOriginalMessage());
            } catch (java.io.IOException error) {
                throw new IllegalStateException(error);
            }
        }

        <T extends Entity> T entity(Class<T> type) {
            try {
                T entity = type.getDeclaredConstructor().newInstance();
                for (var column : table.entity.columns)
                    column.field().set(entity, values.get(column.columnName()));
                return entity;
            } catch (ReflectiveOperationException error) {
                throw new IllegalStateException("Cannot bind " + table.key(), error);
            }
        }

        private Object value(String field, Class<?> type, JsonNode node) {
            if (node.isNull() || node.isMissingNode()) return null;
            if (type == String.class && node.isTextual()) return node.textValue();
            if (type == Integer.class && node.isIntegralNumber() && node.canConvertToInt()) return node.intValue();
            if (type == Long.class && node.isIntegralNumber() && node.canConvertToLong()) return node.longValue();
            if (type == Boolean.class && node.isBoolean()) return node.booleanValue();
            if (type == JsonNode.class && node.isObject()) return node;
            if (type == Date.class && node.isTextual()) {
                try {
                    return Timestamp.valueOf(LocalDateTime.parse(node.textValue()));
                } catch (IllegalArgumentException | DateTimeParseException error) {
                    throw invalid("invalid timestamp in " + field);
                }
            }
            throw invalid("invalid JSON type for column " + field);
        }

        <T> T save(Supplier<T> owner) {
            return runBoundaryCheck(owner, this::invalid);
        }
    }

    private static <T> T runBoundaryCheck(
            Supplier<T> owner,
            java.util.function.Function<String, IllegalArgumentException> invalidFactory) {
        try {
            return owner.get();
        } catch (ResponseStatusException refusal) {
            if (refusal.getStatusCode().equals(HttpStatus.BAD_REQUEST)) throw invalidFactory.apply(refusal.getReason());
            throw refusal;
        } catch (ServiceException refusal) {
            if (refusal.getCause() != null) throw refusal;
            throw invalidFactory.apply(refusal.getMessage());
        } catch (DataIntegrityViolationException error) {
            if (error.getMostSpecificCause() instanceof SQLException sql && sql.getSQLState() != null
                    && (sql.getSQLState().startsWith("22") || Set.of("23502", "23514").contains(sql.getSQLState())))
                throw invalidFactory.apply(sql.getMessage());
            throw error;
        } catch (OwnerRefusal refusal) {
            throw invalidFactory.apply(refusal.code() + ": " + refusal.getMessage());
        } catch (IllegalArgumentException refusal) {
            if (refusal instanceof Refusal) throw refusal;
            throw invalidFactory.apply(refusal.getMessage());
        }
    }

    static boolean integerEquals(JsonNode value, int number) {
        return value.isIntegralNumber() && value.canConvertToInt() && value.intValue() == number;
    }

    static IllegalArgumentException invalid(String message) {
        return new Refusal(message);
    }
}

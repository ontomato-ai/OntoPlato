package io.ontomato.dataengine.fusion;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Table and column listing for one platform data source.
 *
 * <p>The engine's own classes are compiled for a newer Java than the compiler
 * available here, so this helper reaches them through reflection instead of
 * imports. It is called from a generated controller that owns the request
 * mapping and the platform's access rule.</p>
 */
public final class FusionTables {

    /** Adapter whose connection fields this helper understands. */
    private static final String POSTGRESQL = "postgresql";
    private static final int DEFAULT_LIMIT = 100;
    private static final int MAX_LIMIT = 500;
    private static final int MAX_COLUMNS = 500;

    public static Map<String, Object> tables(Object businessConfigService, String schema, Integer limit, String cursor, String datasourceId) {
        if (businessConfigService == null) return error(503, "config service unavailable");
        try {
            Object user = Class.forName("io.ontomato.dataengine.util.SystemUtils")
                    .getMethod("getCurUser").invoke(null);
            String domainId = String.valueOf(user.getClass().getMethod("getDomainId").invoke(user));
            Object config = businessConfigService.getClass().getMethod("get", String.class)
                    .invoke(businessConfigService, domainId);
            if (config == null) return error(503, "domain configuration unavailable");

            String adapter = String.valueOf(config.getClass().getMethod("getDataAdapter").invoke(config));
            Map<String, String> connection;
            if ("multi".equals(adapter)) {
                connection = multiSourceConnection(config, datasourceId);
                if (connection == null)
                    return error(501, "the requested source uses an adapter this endpoint cannot read");
            } else {
                if (!POSTGRESQL.equals(adapter))
                    return error(501, "adapter not supported by this endpoint: " + adapter);
                @SuppressWarnings("unchecked")
                Map<String, Map<String, String>> connections =
                        (Map<String, Map<String, String>>) config.getClass()
                                .getMethod("getDataAdapterConnections").invoke(config);
                connection = connections == null ? null : connections.get(POSTGRESQL);
                if (connection == null || connection.get("url") == null)
                    return error(503, "no postgresql connection is configured for this domain");
            }

            String url = jdbcUrl(connection.get("url"));
            int requested = limit == null ? 0 : limit;
            int effective = requested <= 0 ? DEFAULT_LIMIT : Math.min(requested, MAX_LIMIT);
            try (Connection jdbc = DriverManager.getConnection(url, connection.get("user"), connection.get("password"))) {
                return read(jdbc, schema, effective, cursor);
            }
        } catch (IllegalArgumentException missing) {
            return error(404, missing.getMessage());
        } catch (ClassNotFoundException | NoSuchMethodException e) {
            return error(503, "platform configuration API not available");
        } catch (Exception e) {
            return error(502, "source unreachable: " + e.getMessage());
        }
    }

    /**
     * The requested source of a multi-source domain, or its first source when no
     * id is given. Only PostgreSQL sources are understood here; any other type
     * leaves the caller to report it.
     */
    private static Map<String, String> multiSourceConnection(Object config, String datasourceId) throws ReflectiveOperationException {
        Object definition = config.getClass().getMethod("getMultiDataSource").invoke(config);
        if (definition == null) return null;
        Object sources = definition.getClass().getMethod("getDataSources").invoke(definition);
        if (!(sources instanceof java.util.List<?> list) || list.isEmpty()) return null;
        Object chosen = null;
        for (Object entry : list) {
            String id = String.valueOf(entry.getClass().getMethod("getId").invoke(entry));
            if (datasourceId == null || datasourceId.isBlank() || datasourceId.equals(id)) { chosen = entry; break; }
        }
        if (chosen == null) {
            if (datasourceId != null && !datasourceId.isBlank())
                throw new IllegalArgumentException("source not found: " + datasourceId);
            return null;
        }
        String type = String.valueOf(chosen.getClass().getMethod("getAdapterType").invoke(chosen));
        if (!POSTGRESQL.equals(type)) return null;
        Object raw = chosen.getClass().getMethod("getConnection").invoke(chosen);
        if (!(raw instanceof Map<?, ?> map)) return null;
        @SuppressWarnings("unchecked")
        Map<String, String> connection = (Map<String, String>) map;
        return connection.get("url") == null ? null : connection;
    }

    /** {@code jdbc:postgresql://host:port/db} → {@code jdbc:postgresql://host:port/db} (driver accepts both). */
    private static String jdbcUrl(String raw) {
        return raw.startsWith("jdbc:") ? raw : "jdbc:postgresql://" + raw;
    }

    private static Map<String, Object> read(Connection jdbc, String schema, int limit, String cursor) throws Exception {
        DatabaseMetaData meta = jdbc.getMetaData();
        String effectiveSchema = schema == null || schema.isBlank() ? jdbc.getSchema() : schema;
        if (effectiveSchema == null || effectiveSchema.isBlank()) effectiveSchema = "public";

        Map<String, Map<String, Object>> tables = new LinkedHashMap<>();
        try (ResultSet rows = meta.getTables(null, effectiveSchema, "%", new String[]{"TABLE", "VIEW"})) {
            while (rows.next() && tables.size() < limit) {
                String name = rows.getString("TABLE_NAME");
                // Opaque enough for a stable listing: names sort deterministically.
                if (cursor != null && !cursor.isBlank() && name.compareTo(cursor) <= 0) continue;
                Map<String, Object> table = new LinkedHashMap<>();
                table.put("name", name);
                table.put("comment", rows.getString("REMARKS"));
                table.put("columns", new ArrayList<Map<String, Object>>());
                tables.put(name, table);
            }
        }
        for (Map.Entry<String, Map<String, Object>> entry : tables.entrySet()) {
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> columns = (List<Map<String, Object>>) entry.getValue().get("columns");
            boolean truncated = false;
            try (ResultSet rows = meta.getColumns(null, effectiveSchema, entry.getKey(), "%")) {
                while (rows.next()) {
                    if (columns.size() >= MAX_COLUMNS) {
                        truncated = true;
                        break;
                    }
                    Map<String, Object> column = new LinkedHashMap<>();
                    column.put("name", rows.getString("COLUMN_NAME"));
                    String type = rows.getString("TYPE_NAME");
                    int size = rows.getInt("COLUMN_SIZE");
                    // Unbounded types report a sentinel size; printing it adds noise.
                    boolean bounded = size > 0 && size < 1_000_000;
                    column.put("type", bounded ? type + "(" + size + ")" : type);
                    column.put("nullable", rows.getInt("NULLABLE") != DatabaseMetaData.columnNoNulls);
                    column.put("ordinal", rows.getInt("ORDINAL_POSITION"));
                    columns.add(column);
                }
            }
            if (truncated) entry.getValue().put("columnsTruncated", true);
        }

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("success", true);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("schema", effectiveSchema);
        data.put("tables", new ArrayList<>(tables.values()));
        String nextCursor = null;
        if (tables.size() >= limit) nextCursor = tables.keySet().stream().reduce((a, b) -> b).orElse(null);
        data.put("nextCursor", nextCursor);
        data.put("asOf", Instant.now().toString());
        body.put("data", data);
        return body;
    }

    /**
     * Answer with a real HTTP status instead of a 200 carrying a failure body, so
     * a caller can tell "not allowed" from "source unreachable".
     */
    private static Map<String, Object> error(int status, String message) {
        try {
            Class<?> httpStatus = Class.forName("org.springframework.http.HttpStatus");
            Object code = httpStatus.getMethod("valueOf", int.class).invoke(null, status);
            Class<?> exception = Class.forName("org.springframework.web.server.ResponseStatusException");
            Object instance = exception.getConstructor(httpStatus, String.class).newInstance(code, message);
            throw (RuntimeException) instance;
        } catch (RuntimeException e) {
            throw e;
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(message, e);
        }
    }

    private FusionTables() {
    }
}

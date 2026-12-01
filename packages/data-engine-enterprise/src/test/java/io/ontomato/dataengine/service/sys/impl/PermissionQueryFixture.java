package io.ontomato.dataengine.service.sys.impl;

import java.nio.file.Files;
import java.sql.DriverManager;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DuckDBAdapter;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslPermissionUtil;

/** Executes granted Order rows against independent data; this does not test HTTP admission without a grant. */
final class PermissionQueryFixture {
    static Set<String> rows(UserDataPermission permission, String field, List<String> candidates) {
        boolean full = permission.isFullData() || permission.getFullRowPermissions().contains("*")
                || permission.getFullRowPermissions().contains("Order");
        if (!full && permission.getRowPermissionByClassName("Order").isEmpty()) return Set.of();
        UserDataPermission queryPermission = new UserDataPermission();
        queryPermission.setFullData(full);
        // The historical fixture calls its class Order, a SQL keyword. Its conditions execute unchanged on orders.
        permission.getRowPermissionByClassName("Order").forEach(row -> queryPermission.addRowPermission(
                row.getPostId(), "orders", row.getCustomMqlFragment()));
        try {
            var dir = Files.createTempDirectory("order-permissions-");
            var file = dir.resolve("orders.duckdb");
            try {
                DataAdapterConnection connection = new DataAdapterConnection();
                connection.put("url", "jdbc:duckdb:" + file);
                try (var db = DriverManager.getConnection(connection.get("url"))) {
                    db.createStatement().execute("CREATE TABLE orders (id VARCHAR, region VARCHAR, owner VARCHAR, amount INTEGER)");
                    try (var insert = db.prepareStatement("INSERT INTO orders VALUES (?, ?, ?, ?)")) {
                        for (String value : candidates) {
                            insert.setString(1, value);
                            insert.setString(2, field.equals("region") ? value : "unrelated-region");
                            insert.setString(3, field.equals("owner") ? value : "unrelated-owner");
                            insert.setInt(4, 1);
                            insert.executeUpdate();
                        }
                    }
                }
                Map<String, Object> definition = Map.of("className", "orders", "attrs", List.of(
                        Map.of("name", "id", "type", "varchar", "primaryKey", true),
                        Map.of("name", "region", "type", "varchar"), Map.of("name", "owner", "type", "text"),
                        Map.of("name", "amount", "type", "int")));
                var adapter = new DuckDBAdapter(connection, Map.of("classDef", List.of(definition), "relationship_rule", Map.of()));
                JSONObject object = JSONObject.of("class", "orders", "variable", "o", "idx", 0);
                JSONObject step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(
                        JSONObject.of("objects", JSONArray.of(object)))), "output", JSONObject.of("fields", JSONArray.of(
                        JSONObject.of("variable", "o", "field", "id", "as", "id"))));
                JSONObject dsl = JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)));
                Object[] injected = DslPermissionUtil.addRowPermission(JSONArray.of(dsl).toJSONString(), List.of(definition), queryPermission);
                String response = adapter.executeDsl(JSONArray.of(injected[0]).toJSONString(), "permissions", null, new ArrayList<>());
                Set<String> visible = new TreeSet<>();
                for (Object row : JSON.parseArray(response).getJSONObject(0).getJSONArray("answer")) {
                    visible.add(((JSONObject) row).getString("id"));
                }
                return visible;
            } finally {
                Files.deleteIfExists(file);
                Files.deleteIfExists(dir);
            }
        } catch (Exception failure) {
            throw new AssertionError("Failed to execute the granted row conditions", failure);
        }
    }
}

package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.impl.LiveInstanceGraph;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

final class InstanceGraphPanelResult {
    private static final String OBJECT_TYPE = "platform:ObjectType";
    private static final Map<String, String> RELATION_REASONS = Map.ofEntries(
            Map.entry("RELATION_MISSING_JOIN_FIELDS", "relationMissingJoinFields"),
            Map.entry("RELATION_GRAPH_TYPE_UNSUPPORTED", "relationGraphTypeUnsupported"),
            Map.entry("RELATION_CROSS_SOURCE_UNSUPPORTED", "relationCrossSourceUnsupported"),
            Map.entry("RELATION_SOURCE_UNSUPPORTED", "relationSourceUnsupported"),
            Map.entry("RELATION_FORBIDDEN", "relationForbidden"),
            Map.entry("RELATION_READ_FAILED", "relationReadFailed"),
            Map.entry("UPSTREAM_CREDENTIAL_REQUIRED", "upstreamCredentialRequired"),
            Map.entry("UPSTREAM_CREDENTIAL_EXPIRED", "upstreamCredentialExpired"),
            Map.entry("UPSTREAM_AUTH_REJECTED", "upstreamAuthRejected"),
            Map.entry("UPSTREAM_ACCESS_DENIED", "upstreamAccessDenied"),
            Map.entry("UPSTREAM_SERVICE_UNAVAILABLE", "upstreamServiceUnavailable"));

    private final LangService messages;
    private final String language;

    InstanceGraphPanelResult(LangService messages, String language) {
        this.messages = messages;
        this.language = language;
    }

    Object answer(String read, JSONObject request, JSONObject reply) {
        if (!reply.getBooleanValue("success")) {
            String code = reply.getString("code");
            if ("GRAPH_VERSION_CHANGED".equals(code)) throw new OwnerRefusal(code, text("graphVersionChanged"));
            if ("GRAPH_SAMPLE_EXPIRED".equals(code)) throw new OwnerRefusal(null, text("graphSampleExpired"));
            if (LiveInstanceGraph.isClassFailureCode(code)) {
                String status = LiveInstanceGraph.classStatusForReasonCode(code);
                String replyMessage = reply.getString("message");
                String message = LiveInstanceGraph.isUpstreamAuthCode(code)
                        && replyMessage != null && !replyMessage.isBlank()
                        ? replyMessage
                        : LiveInstanceGraph.classFailureReason(messages, language, status, code);
                throw new OwnerRefusal(code, message);
            }
            throw new OwnerRefusal(null, text("graphReadFailed"));
        }
        String status = reply.getString("status");
        if (!"READY".equals(status)) {
            return switch (read) {
                case "instanceGraphOverview" -> Map.of("status", status, "groups", List.of(), "nodes", List.of());
                case "instanceGraphClasses" -> List.of();
                default -> throw new OwnerRefusal(null, text("graphUnavailable"));
            };
        }
        var data = reply.getJSONObject("data");
        return switch (read) {
            case "instanceGraphOverview" -> overview(data);
            case "instanceGraphConnections" -> connections(data);
            case "instanceGraphStatistics" -> statistics(data);
            case "instanceGraphClasses" -> classes(data);
            case "instanceGraphSearch" -> search(data);
            case "instanceNeighbors" -> neighbors(data, request.getJSONObject("node"));
            default -> throw new IllegalArgumentException("Unknown instance graph read: " + read);
        };
    }

    private JSONObject overview(JSONObject data) {
        var result = JSONObject.of("status", "READY", "version", data.getString("version"),
                "sampleToken", data.getString("sampleToken"), "nodeCount", data.getLongValue("nodeCount"),
                "relationTypes", data.getJSONArray("relationTypes"), "nodes", nodes(data.getJSONArray("overviewNodes")));
        if (data.containsKey("edgeCount")) result.put("edgeCount", data.get("edgeCount"));
        List<Map<String, Object>> groups = new ArrayList<>();
        List<String> failures = new ArrayList<>();
        for (JSONObject group : data.getJSONArray("classes").toJavaList(JSONObject.class)) {
            String className = group.getString("class");
            String label = Objects.requireNonNullElse(group.getString("classLabel"), className);
            String status = Objects.requireNonNullElse(group.getString("status"), "ok");
            var entry = new LinkedHashMap<String, Object>();
            entry.put("id", className);
            entry.put("label", label);
            entry.put("status", status);
            entry.put("sampleCount", group.getLongValue("sampleCount"));
            if ("ok".equals(status)) {
                entry.put("totalCount", group.getLongValue("instanceCount"));
            } else {
                String reasonCode = group.getString("reasonCode");
                String reason = LiveInstanceGraph.classFailureReason(messages, language, status, reasonCode);
                if (reason != null && !reason.isBlank()) entry.put("reason", reason);
                failures.add(LiveInstanceGraph.formatClassFailure(messages, language, className, label, status, reasonCode));
            }
            groups.add(entry);
        }
        result.put("groups", groups);
        boolean complete = failures.isEmpty() && (!data.containsKey("complete") || data.getBooleanValue("complete"));
        result.put("complete", complete);
        if (!failures.isEmpty()) result.put("failures", failures);
        return withRelations(result, data);
    }

    private JSONObject connections(JSONObject data) {
        return withRelations(JSONObject.of("version", data.getString("version"),
                "edges", edges(data.getJSONArray("overviewEdges"), null),
                "truncated", data.getBooleanValue("overviewEdgesTruncated")), data);
    }

    private Map<String, ?> statistics(JSONObject data) {
        List<Map<String, Object>> counts = new ArrayList<>();
        for (JSONObject group : data.getJSONArray("classes").toJavaList(JSONObject.class)) {
            String status = Objects.requireNonNullElse(group.getString("status"), "ok");
            var entry = new LinkedHashMap<String, Object>();
            entry.put("type", group.getString("class"));
            entry.put("layer", "fact");
            entry.put("status", status);
            if ("ok".equals(status)) {
                entry.put("count", group.getLongValue("instanceCount"));
            } else {
                String reason = LiveInstanceGraph.classFailureReason(messages, language, status, group.getString("reasonCode"));
                if (reason != null && !reason.isBlank()) entry.put("reason", reason);
            }
            counts.add(entry);
        }
        return Map.of("counts", counts);
    }

    private List<JSONObject> classes(JSONObject data) {
        var labels = labels("className", "classLabel", "instanceCount", "countDisplay", "countStatusLabel", "countReason", "sampleCount");
        return data.getJSONArray("classes").toJavaList(JSONObject.class).stream().map(group -> {
            String className = group.getString("class");
            String label = Objects.requireNonNullElse(group.getString("classLabel"), className);
            String status = Objects.requireNonNullElse(group.getString("status"), "ok");
            String statusLabel = Objects.requireNonNullElse(
                    LiveInstanceGraph.classStatusLabel(messages, language, status), status);
            String tone = switch (status) {
                case "ok" -> "success";
                case "refused" -> "warning";
                case "unavailable" -> "info";
                default -> "danger";
            };
            var fields = new LinkedHashMap<String, Object>();
            fields.put("className", className);
            fields.put("classLabel", label);
            fields.put("countStatus", status);
            fields.put("countStatusLabel", statusLabel);
            fields.put("sampleCount", group.getLongValue("sampleCount"));
            var record = JSONObject.of("className", OBJECT_TYPE, "primaryKey", className, "label", label,
                    "fieldLabels", labels, "fields", fields,
                    "tones", Map.of("countStatus", tone, "countStatusLabel", tone, "countDisplay", tone));
            if ("ok".equals(status)) {
                long count = group.getLongValue("instanceCount");
                fields.put("instanceCount", count);
                fields.put("countDisplay", String.valueOf(count));
            } else {
                String reason = LiveInstanceGraph.classFailureReason(messages, language, status, group.getString("reasonCode"));
                fields.put("countDisplay", statusLabel);
                if (reason != null && !reason.isBlank()) {
                    fields.put("countReason", reason);
                    record.put("subtitle", reason);
                }
            }
            return record;
        }).toList();
    }

    private JSONObject search(JSONObject data) {
        var labels = labels("className", "classLabel", "primaryKey");
        var rows = nodes(data.getJSONArray("nodes")).stream().map(node -> {
            String className = node.getString("className");
            String primaryKey = node.getString("primaryKey");
            return JSONObject.of("className", className, "primaryKey", primaryKey, "label", node.getString("label"),
                    "fields", Map.of("className", className, "classLabel", node.getString("typeLabel"), "primaryKey", primaryKey),
                    "fieldLabels", labels);
        }).toList();
        return JSONObject.of("rows", rows, "fieldLabels", labels, "total", data.getLongValue("total"),
                "hasMore", data.getBooleanValue("hasMore"));
    }

    private JSONObject neighbors(JSONObject data, JSONObject anchor) {
        var nodes = nodes(data.getJSONArray("nodes"));
        var edges = edges(data.getJSONArray("edges"), anchor);
        var relationFacts = data.getJSONArray("relations");
        List<JSONObject> relations;
        if (relationFacts != null) {
            relations = relationFacts.toJavaList(JSONObject.class).stream().map(fact -> {
                var result = relation(fact);
                if (fact.containsKey("truncated")) result.put("truncated", fact.get("truncated"));
                return result;
            }).toList();
        } else {
            var counts = new LinkedHashMap<String, Integer>();
            edges.forEach(edge -> counts.merge(edge.getString("relationKind"), 1, Integer::sum));
            relations = counts.entrySet().stream().map(entry -> JSONObject.of("relationKind", entry.getKey(),
                    "edgeCount", entry.getValue(), "status", "ok", "truncated", data.get("nextOffset") != null)).toList();
        }
        return JSONObject.of("node", nodes.getFirst(), "neighbors", nodes.subList(1, nodes.size()), "edges", edges,
                "relations", relations, "nextOffset", data.get("nextOffset"), "total", data.get("total"),
                "version", data.getString("version"));
    }

    private static List<JSONObject> nodes(JSONArray nodes) {
        return nodes.toJavaList(JSONObject.class).stream().map(node -> {
            String className = node.getString("class");
            String primaryKey = node.getString("primaryKey");
            return JSONObject.of("className", className, "primaryKey", primaryKey, "layer", "fact",
                    "label", Objects.requireNonNullElse(node.getString("name"), primaryKey),
                    "typeLabel", Objects.requireNonNullElse(node.getString("classLabel"), className));
        }).toList();
    }

    private static List<JSONObject> edges(JSONArray edges, JSONObject anchor) {
        return edges.toJavaList(JSONObject.class).stream().map(edge -> {
            var from = edge.getJSONObject("from");
            var to = edge.getJSONObject("to");
            String kind = edge.getString("type");
            String direction = anchor == null || sameNode(from, anchor) ? "outgoing" : "incoming";
            String id = JSONArray.of(kind, from.getString("className"), from.getString("primaryKey"),
                    to.getString("className"), to.getString("primaryKey"), direction).toJSONString();
            return JSONObject.of("id", id, "from", from, "to", to, "relationKind", kind,
                    "direction", direction, "derived", false);
        }).toList();
    }

    private static boolean sameNode(JSONObject a, JSONObject b) {
        return a.getString("className").equals(b.getString("className")) && a.getString("primaryKey").equals(b.getString("primaryKey"));
    }

    private JSONObject withRelations(JSONObject result, JSONObject data) {
        var facts = data.getJSONArray("relations");
        if (facts != null) result.put("relations", facts.toJavaList(JSONObject.class).stream().map(this::relation).toList());
        return result;
    }

    private JSONObject relation(JSONObject fact) {
        String status = fact.getString("status");
        var result = JSONObject.of("relationKind", fact.getString("relationKind"), "status", status,
                "edgeCount", fact.getLongValue("edgeCount"));
        String label = fact.getString("label");
        if (label != null && !label.isEmpty()) result.put("label", label);
        if (!"ok".equals(status)) {
            String code = fact.getString("reasonCode");
            String key = code == null ? null : RELATION_REASONS.get(code);
            if (key == null) key = switch (status) {
                case "refused" -> "relationForbidden";
                case "unavailable" -> "relationSourceUnsupported";
                default -> "relationReadFailed";
            };
            String fullKey = "panels.objectDetail." + key;
            String reason = text(key);
            if (reason == null || reason.isBlank() || fullKey.equals(reason)) {
                reason = LiveInstanceGraph.upstreamFailureFallback(code);
            }
            result.put("reason", reason != null ? reason : text("relationReadFailed"));
        }
        return result;
    }

    private Map<String, String> labels(String... fields) {
        var labels = new LinkedHashMap<String, String>();
        for (String field : fields) labels.put(field, text(field));
        return labels;
    }

    private String text(String field) {
        return messages.get(language, "panels.objectDetail." + field);
    }
}

package io.ontomato.dataengine.service.impl;

import java.net.ConnectException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.Semaphore;
import java.util.function.Supplier;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DslAdapterExecution;
import io.ontomato.dataengine.dataAdapter.DslContractViolationException;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.DataAdapterQueryContexts;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OntologyModelLayer;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.QuerySourceAnalysis;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslPermissionUtil;
import io.ontomato.dataengine.util.DslUtil;

/**
 * Bounded, read-only exploration of the current datasource, expressed as graph-pattern DSL queries
 * run through the domain's {@link DataAdapter}. Every operation is on demand and bounded, so the
 * feature works across every installed adapter instead of a single database.
 */
@Service
public class LiveInstanceGraph {
    private static final Logger LOG = LoggerFactory.getLogger(LiveInstanceGraph.class);
    private final AdminService admin;
    private final BusinessConfigService configs;
    private final DataAdapterRegistry adapters;
    private final Semaphore permits = new Semaphore(4);
    private static final int PAGE_SIZE = 100;
    private static final int MAX_OVERVIEW_EDGES = 2000;
    private static final int PARALLEL_THRESHOLD = 2;
    private static final long SCHEMA_TTL_MS = 5_000;
    private static final long STATISTICS_TTL_MS = 60_000;
    private static final long OVERVIEW_TTL_MS = 30_000;
    private static final ExecutorService QUERY_POOL = Executors.newFixedThreadPool(4, runnable -> {
        Thread thread = new Thread(runnable, "instance-graph-query");
        thread.setDaemon(true);
        return thread;
    });
    private record CachedStatistics(long expiresAt, JSONObject data) {}
    private record CachedOverview(long expiresAt, JSONObject data) {}
    private record CallerSample(long expiresAt, CacheKey cacheKey, String callerUserId, String originSessionToken, JSONObject data) {}
    private record CacheKey(String domainId, String version, int connections, String permission, Set<String> classScope, OntologyModelLayer modelLayer, boolean nodesOnly) {}
    private record Reader(DataAdapter adapter, Map<String, Object> schema, UserDataPermission permission, AdapterQueryContext queryContext) {}
    private record SchemaSnapshot(String version, Map<String, Object> schema,
            Map<String, ObjectType> types, long expiresAt) {}
    private final Map<CacheKey, CachedStatistics> statisticsCache = new ConcurrentHashMap<>();
    private final Map<CacheKey, CachedOverview> overviewCache = new ConcurrentHashMap<>();
    private final Map<String, CallerSample> callerSamples = new ConcurrentHashMap<>();
    private final Map<String, SchemaSnapshot> schemaSnapshots = new ConcurrentHashMap<>();
    private final Map<CacheKey, CompletableFuture<JSONObject>> overviewBuilds = new ConcurrentHashMap<>();

    /**
     * Bounded lease pool: each parallel task borrows one adapter instance, so per-adapter caches stay
     * useful while no adapter is ever used by two threads at once.
     */
    private final class AdapterPool {
        private final Supplier<Reader> factory;
        private final BlockingQueue<Reader> idle = new LinkedBlockingQueue<>();
        private int created;

        AdapterPool(Supplier<Reader> factory) {
            this.factory = factory;
        }

        Reader acquire() throws InterruptedException {
            Reader adapter = idle.poll();
            if (adapter != null) return adapter;
            synchronized (this) {
                if (created < PARALLEL_THRESHOLD) {
                    created++;
                    try {
                        return factory.get();
                    } catch (RuntimeException error) {
                        created--;
                        throw error;
                    }
                }
            }
            return idle.take();
        }

        void release(Reader adapter) {
            idle.offer(adapter);
        }
    }

    @FunctionalInterface
    private interface AdapterTask<T> {
        T run(Reader adapter) throws Exception;
    }

    public LiveInstanceGraph(AdminService admin, BusinessConfigService configs, DataAdapterRegistry adapters) {
        this.admin = admin;
        this.configs = configs;
        this.adapters = adapters;
    }

    /** Evict all cached schema, statistics, and overview entries belonging to a deleted domain. */
    public void evictDomain(String domainId) {
        if (domainId == null || domainId.isBlank()) return;
        schemaSnapshots.remove(domainId);
        statisticsCache.keySet().removeIf(k -> domainId.equals(k.domainId()));
        overviewCache.keySet().removeIf(k -> domainId.equals(k.domainId()));
        callerSamples.values().removeIf(sample -> domainId.equals(sample.cacheKey.domainId()));
        overviewBuilds.entrySet().removeIf(entry -> {
            if (!domainId.equals(entry.getKey().domainId())) return false;
            entry.getValue().cancel(true);
            return true;
        });
    }

    public record ClassFailure(String status, String reasonCode) {}
    private record ClassCountOutcome(ObjectType type, Long count, ClassFailure failure) {}
    private record ClassSampleOutcome(List<JSONObject> rows, ClassFailure failure) {}
    private static final class ClassReadException extends RuntimeException {
        final ClassFailure failure;
        ClassReadException(ClassFailure failure, Throwable cause) {
            super(cause.getMessage(), cause);
            this.failure = failure;
        }
    }
    private record ObjectType(String name, String showName, String pk, String label, List<String> searchFields, boolean hasBusinessName) {}
    private record Relation(
            String type,
            String label,
            ObjectType from,
            ObjectType to,
            String declaredType,
            boolean hasJoinFields,
            boolean hasLinkTable) {}
    private record RelationFailure(String status, String reasonCode) {}
    private record OverviewRelationResult(List<JSONObject> rows, RelationFailure failure) {}

    static String identifier(String value) {
        if (value == null || !value.matches("[A-Za-z_][A-Za-z0-9_]*"))
            throw new IllegalArgumentException("Unsupported SQL identifier in ontology: " + value);
        return value;
    }

    public JSONObject query(String operation, JSONObject request, UserDataPermission permission, String domainId, ExecutionTarget target) {
        return query(operation, request, permission, domainId, target, null);
    }

    @SuppressWarnings("unchecked")
    public JSONObject query(String operation, JSONObject request, UserDataPermission permission, String domainId,
            ExecutionTarget target, AdapterQueryContext queryContext) {
        if (!permits.tryAcquire()) throw new IllegalStateException("Graph queries are busy. Please retry.");
        try {
            var config = configs.get(domainId);
            SchemaSnapshot snapshot = schema(domainId);
            String version = snapshot.version;
            if (request.getString("version") != null && !version.equals(request.getString("version")))
                return JSONObject.of("success", false, "code", "GRAPH_VERSION_CHANGED", "message", "Ontology changed. Reload the overview.");
            // Discovery scope is independent of authorization; neighborhoods still follow every permitted edge.
            OntologyModelLayer modelLayer = "neighborhood".equals(operation)
                    ? OntologyModelLayer.ALL : OntologyModelLayer.from(request);
            // Samples and counts also depend on the caller's class scope and selected model layer.
            CacheKey cacheKey = new CacheKey(domainId, version, config.getDataAdapterConnections().hashCode(),
                    JSON.toJSONString(permission), Set.copyOf(target.classNames()), modelLayer, "nodes".equals(operation) || "connections".equals(operation));
            AdapterQueryContext effectiveContext = DataAdapterQueryContexts.forDomainOrFallback(
                    queryContext, domainId, config.getDataAdapter());
            Supplier<Reader> adapterFactory = () -> new Reader(
                    adapters.create(config, snapshot.schema), snapshot.schema, permission, effectiveContext);
            Reader adapter = adapterFactory.get();
            boolean callerDependent = adapter.adapter.resultsDependOnCaller();
            if (!callerDependent) {
                if ("statistics".equals(operation)) {
                    CachedStatistics cached = statisticsCache.get(cacheKey);
                    if (cached != null && cached.expiresAt > System.currentTimeMillis())
                        return ready(cached.data);
                }
                if ("summary".equals(operation) || "nodes".equals(operation)) {
                    CachedOverview cached = overviewCache.get(cacheKey);
                    if (cached != null && cached.expiresAt > System.currentTimeMillis())
                        return ready(cached.data);
                }
            }
            Map<String, ObjectType> types = visibleTypes(snapshot.types, permission, target);
            types.keySet().removeIf(name -> !modelLayer.includes(name));
            Map<String, ObjectType> nodeTypes = new LinkedHashMap<>();
            types.forEach((name, type) -> {
                if (QueryPermissions.allowed(permission, name, type.pk, QueryPermissions.Use.DETAIL)) nodeTypes.put(name, type);
            });
            List<Relation> relations = relations(snapshot.schema, nodeTypes);
            AdapterPool pool = new AdapterPool(adapterFactory);
            JSONObject data = switch (operation) {
                case "summary" -> callerDependent
                        ? overview(adapter, pool, types, relations, version, cacheKey, true)
                        : cachedOverview(adapter, pool, types, relations, version, cacheKey);
                case "nodes" -> {
                    if (!callerDependent) {
                        yield cachedOverview(adapter, pool, types, relations, version, cacheKey);
                    }
                    JSONObject sampled = overview(adapter, pool, types, relations, version, cacheKey, true);
                    recordCallerSample(sampled, cacheKey, effectiveContext);
                    yield sampled;
                }
                case "connections" -> {
                    JSONObject sampled = callerDependent
                            ? requireCallerSample(request.getString("sampleToken"), cacheKey, effectiveContext)
                            : requireSharedSample(request.getString("sampleToken"), cacheKey);
                    Map<String, List<String>> ids = new LinkedHashMap<>();
                    types.keySet().forEach(name -> ids.put(name, new ArrayList<>()));
                    for (Object raw : sampled.getJSONArray("overviewNodes")) {
                        JSONObject node = (JSONObject) raw;
                        String type = node.getString("class");
                        ids.get(type).add(node.getString("primaryKey"));
                    }
                    JSONObject connected = overviewConnections(adapter, pool, relations, ids);
                    connected.put("version", version);
                    yield connected;
                }
                case "statistics" -> callerDependent
                        ? statistics(adapter, pool, types)
                        : cachedStatistics(adapter, pool, types, cacheKey);
                case "search" -> search(adapter, nodeTypes, request, version);
                case "neighborhood" -> neighborhood(adapter, nodeTypes, relations, request, version);
                default -> throw new IllegalArgumentException("Unknown graph operation");
            };
            return ready(data);
        } catch (CompletionException e) {
            Throwable cause = unwrap(e);
            LOG.warn("Instance graph operation '{}' failed: {}", operation, cause.getMessage(), cause);
            return errorReply(cause);
        } catch (Exception e) {
            Throwable cause = unwrap(e);
            LOG.warn("Instance graph operation '{}' failed: {}", operation, cause.getMessage(), cause);
            return errorReply(cause);
        } finally {
            permits.release();
        }
    }

    private JSONObject requireSharedSample(String sampleToken, CacheKey cacheKey) {
        CachedOverview cached = overviewCache.get(cacheKey);
        if (cached == null || cached.expiresAt <= System.currentTimeMillis()
                || (sampleToken != null && !cached.data.getString("sampleToken").equals(sampleToken))) {
            throw new IllegalStateException("Graph sample expired. Reload the overview.");
        }
        return cached.data;
    }

    private void recordCallerSample(JSONObject sampled, CacheKey cacheKey, AdapterQueryContext queryContext) {
        String sampleToken = sampled == null ? null : sampled.getString("sampleToken");
        if (sampleToken == null || sampleToken.isBlank()) {
            return;
        }
        long now = System.currentTimeMillis();
        callerSamples.values().removeIf(entry -> entry.expiresAt <= now);
        callerSamples.put(sampleToken, new CallerSample(
                now + OVERVIEW_TTL_MS,
                cacheKey,
                callerUserId(queryContext),
                queryContext.originSessionToken(),
                sampled));
    }

    private JSONObject requireCallerSample(String sampleToken, CacheKey cacheKey, AdapterQueryContext queryContext) {
        if (sampleToken == null || sampleToken.isBlank()) {
            throw new IllegalStateException("Graph sample expired. Reload the overview.");
        }
        CallerSample sample = callerSamples.get(sampleToken);
        long now = System.currentTimeMillis();
        String callerUserId = callerUserId(queryContext);
        if (sample == null || sample.expiresAt <= now
                || !sample.cacheKey.equals(cacheKey)
                || !Objects.equals(sample.callerUserId, callerUserId)
                || !Objects.equals(sample.originSessionToken, queryContext.originSessionToken())
                || !queryContext.isOriginSessionActive()) {
            if (sample != null && (sample.expiresAt <= now || !queryContext.isOriginSessionActive())) {
                callerSamples.remove(sampleToken, sample);
            }
            throw new IllegalStateException("Graph sample expired. Reload the overview.");
        }
        return sample.data;
    }

    private static String callerUserId(AdapterQueryContext queryContext) {
        if (queryContext == null || queryContext.baseContext().caller().isEmpty()) {
            return null;
        }
        return queryContext.baseContext().caller().get().userId();
    }

    private static JSONObject errorReply(Throwable cause) {
        DataAdapterUpstreamAuthException auth = findUpstreamAuthException(cause);
        if (auth != null) {
            JSONObject reply = JSONObject.of("success", false, "code", auth.code(), "message", auth.getMessage());
            if (auth.pluginId() != null) reply.put("pluginId", auth.pluginId());
            if (auth.target() != null) reply.put("target", auth.target());
            return reply;
        }
        if (cause instanceof ClassReadException classError) {
            String message = cause.getMessage() == null ? "Failed to read object type." : cause.getMessage();
            return JSONObject.of("success", false, "code", classError.failure.reasonCode(), "message", message);
        }
        String code = "INSTANCE_GRAPH_READ_FAILED";
        String message = cause.getMessage() == null ? "Instance graph query failed." : cause.getMessage();
        if (cause instanceof IllegalStateException && message.startsWith("Graph sample expired")) {
            code = "GRAPH_SAMPLE_EXPIRED";
        } else if (cause instanceof IllegalArgumentException) {
            code = "INSTANCE_GRAPH_INVALID_REQUEST";
        }
        return JSONObject.of("success", false, "code", code, "message", message);
    }

    private static DataAdapterUpstreamAuthException findUpstreamAuthException(Throwable error) {
        Throwable root = unwrap(error);
        var seen = Collections.newSetFromMap(new IdentityHashMap<Throwable, Boolean>());
        for (Throwable current = root; current != null && seen.add(current); current = current.getCause()) {
            if (current instanceof DataAdapterUpstreamAuthException auth) {
                return auth;
            }
        }
        return null;
    }

    /**
     * Classifies a per-class read failure by exception type and SQL state (never exposing raw credentials
     * or arbitrary stack text) so every object-browser entry reports one consistent status and reason code.
     */
    public static ClassFailure classifyClassFailure(Throwable error) {
        Throwable root = unwrap(error);
        var seen = Collections.newSetFromMap(new IdentityHashMap<Throwable, Boolean>());
        for (Throwable current = root; current != null && seen.add(current); current = current.getCause()) {
            if (current instanceof DataAdapterUpstreamAuthException auth) {
                return auth.reason() == DataAdapterUpstreamAuthException.Reason.ACCESS_DENIED
                        ? new ClassFailure("refused", auth.code())
                        : new ClassFailure("unavailable", auth.code());
            }
            if (current instanceof ResponseStatusException statusError && statusError.getStatusCode().value() == 403) {
                return new ClassFailure("refused", "CLASS_FORBIDDEN");
            }
            if (current instanceof DslContractViolationException violationError) {
                for (var violation : violationError.getViolations()) {
                    String detail = violation.getDetail() == null ? "" : violation.getDetail();
                    if (detail.contains("not routed to any data source")) {
                        return new ClassFailure("unavailable", "CLASS_UNROUTED");
                    }
                }
                return new ClassFailure("unavailable", "CLASS_SOURCE_UNSUPPORTED");
            }
            if (current instanceof SQLException sql) {
                String state = sql.getSQLState();
                int vendor = sql.getErrorCode();
                if ("42P01".equals(state) || "42S02".equals(state)
                        || vendor == 942 || vendor == 1146 || vendor == 208) {
                    return new ClassFailure("failed", "CLASS_TABLE_NOT_FOUND");
                }
                if ("42703".equals(state) || "42S22".equals(state)
                        || vendor == 904 || vendor == 1054 || vendor == 207) {
                    return new ClassFailure("failed", "CLASS_COLUMN_NOT_FOUND");
                }
                if (state != null && (state.startsWith("08") || state.startsWith("53") || state.startsWith("57"))) {
                    return new ClassFailure("unavailable", "CLASS_SOURCE_UNAVAILABLE");
                }
                return new ClassFailure("failed", "CLASS_READ_FAILED");
            }
            if (current instanceof ConnectException || current instanceof SocketTimeoutException
                    || current instanceof UnknownHostException) {
                return new ClassFailure("unavailable", "CLASS_SOURCE_UNAVAILABLE");
            }
        }
        return new ClassFailure("failed", "CLASS_READ_FAILED");
    }

    private static final Map<String, String> CLASS_REASON_KEYS = Map.ofEntries(
            Map.entry("CLASS_TABLE_NOT_FOUND", "classTableNotFound"),
            Map.entry("CLASS_COLUMN_NOT_FOUND", "classColumnNotFound"),
            Map.entry("CLASS_SOURCE_UNAVAILABLE", "classSourceUnavailable"),
            Map.entry("CLASS_UNROUTED", "classUnrouted"),
            Map.entry("CLASS_SOURCE_UNSUPPORTED", "classSourceUnsupported"),
            Map.entry("CLASS_FORBIDDEN", "classForbidden"),
            Map.entry("CLASS_READ_FAILED", "classReadFailed"),
            Map.entry("UPSTREAM_CREDENTIAL_REQUIRED", "upstreamCredentialRequired"),
            Map.entry("UPSTREAM_CREDENTIAL_EXPIRED", "upstreamCredentialExpired"),
            Map.entry("UPSTREAM_AUTH_REJECTED", "upstreamAuthRejected"),
            Map.entry("UPSTREAM_ACCESS_DENIED", "upstreamAccessDenied"),
            Map.entry("UPSTREAM_SERVICE_UNAVAILABLE", "upstreamServiceUnavailable"));

    public static boolean isClassFailureCode(String reasonCode) {
        return reasonCode != null && CLASS_REASON_KEYS.containsKey(reasonCode);
    }

    public static boolean isUpstreamAuthCode(String reasonCode) {
        return "UPSTREAM_CREDENTIAL_REQUIRED".equals(reasonCode)
                || "UPSTREAM_CREDENTIAL_EXPIRED".equals(reasonCode)
                || "UPSTREAM_AUTH_REJECTED".equals(reasonCode)
                || "UPSTREAM_ACCESS_DENIED".equals(reasonCode)
                || "UPSTREAM_SERVICE_UNAVAILABLE".equals(reasonCode);
    }

    public static String upstreamFailureFallback(String reasonCode) {
        if (reasonCode == null) return null;
        return switch (reasonCode) {
            case "UPSTREAM_CREDENTIAL_REQUIRED" -> DataAdapterUpstreamAuthException.credentialRequired(null).getMessage();
            case "UPSTREAM_CREDENTIAL_EXPIRED" -> DataAdapterUpstreamAuthException.credentialExpired(null, null).getMessage();
            case "UPSTREAM_AUTH_REJECTED" -> DataAdapterUpstreamAuthException.authenticationRejected(null, null).getMessage();
            case "UPSTREAM_ACCESS_DENIED" -> DataAdapterUpstreamAuthException.accessDenied(null).getMessage();
            case "UPSTREAM_SERVICE_UNAVAILABLE" -> DataAdapterUpstreamAuthException.serviceUnavailable(null, null).getMessage();
            default -> null;
        };
    }

    public static String classStatusForReasonCode(String reasonCode) {
        if ("CLASS_FORBIDDEN".equals(reasonCode) || "UPSTREAM_ACCESS_DENIED".equals(reasonCode)) return "refused";
        if ("CLASS_SOURCE_UNAVAILABLE".equals(reasonCode)
                || "CLASS_UNROUTED".equals(reasonCode)
                || "CLASS_SOURCE_UNSUPPORTED".equals(reasonCode)
                || "UPSTREAM_CREDENTIAL_REQUIRED".equals(reasonCode)
                || "UPSTREAM_CREDENTIAL_EXPIRED".equals(reasonCode)
                || "UPSTREAM_AUTH_REJECTED".equals(reasonCode)
                || "UPSTREAM_SERVICE_UNAVAILABLE".equals(reasonCode)) return "unavailable";
        return "failed";
    }

    public static String classStatusLabel(LangService messages, String language, String status) {
        String normalized = switch (status == null ? "failed" : status) {
            case "ok", "refused", "unavailable", "failed" -> status;
            default -> "failed";
        };
        String value = messages == null ? null : messages.get(language, "panels.objectDetail.classStatus." + normalized);
        return value != null && !value.isBlank() ? value : normalized;
    }

    public static String classFailureReason(LangService messages, String language, String status, String reasonCode) {
        String key = reasonCode == null ? null : CLASS_REASON_KEYS.get(reasonCode);
        if (key == null) {
            key = switch (status == null ? "failed" : status) {
                case "refused" -> "classForbidden";
                case "unavailable" -> "classSourceUnavailable";
                default -> "classReadFailed";
            };
        }
        String fullKey = "panels.objectDetail." + key;
        String value = messages == null ? null : messages.get(language, fullKey);
        if (value != null && !value.isBlank() && !fullKey.equals(value)) {
            return value;
        }
        String fallback = upstreamFailureFallback(reasonCode);
        if (fallback != null) {
            return fallback;
        }
        return reasonCode != null ? reasonCode : key;
    }

    public static String formatClassFailure(
            LangService messages,
            String language,
            String className,
            String classLabel,
            String status,
            String reasonCode) {
        String display = (classLabel != null && !classLabel.isBlank() && !classLabel.equals(className))
                ? classLabel + " (" + className + ")"
                : (classLabel != null && !classLabel.isBlank() ? classLabel : className);
        String statusLabel = classStatusLabel(messages, language, status);
        String reason = classFailureReason(messages, language, status, reasonCode);
        return display + ": " + statusLabel + " — " + reason;
    }

    private static JSONObject classFailureSummary(ObjectType type, ClassFailure failure) {
        return JSONObject.of(
                "class", type.name,
                "classLabel", type.showName,
                "status", failure.status(),
                "reasonCode", failure.reasonCode());
    }

    private static Throwable unwrap(Throwable error) {
        Throwable current = error;
        while ((current instanceof CompletionException || current instanceof ExecutionException) && current.getCause() != null) {
            current = current.getCause();
        }
        return current;
    }

    private static String nonBlankText(Object value) {
        if (!(value instanceof String text)) return null;
        String trimmed = text.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }

    private static RelationFailure classifyRelationFailure(Relation relation, Throwable error) {
        DataAdapterUpstreamAuthException auth = findUpstreamAuthException(error);
        if (auth != null) {
            return auth.reason() == DataAdapterUpstreamAuthException.Reason.ACCESS_DENIED
                    ? new RelationFailure("refused", auth.code())
                    : new RelationFailure("unavailable", auth.code());
        }
        Throwable cause = unwrap(error);
        if (cause instanceof ResponseStatusException statusError && statusError.getStatusCode().value() == 403) {
            return new RelationFailure("refused", "RELATION_FORBIDDEN");
        }
        if (cause instanceof DslContractViolationException violationError) {
            for (var violation : violationError.getViolations()) {
                String detail = violation.getDetail() == null ? "" : violation.getDetail();
                if (detail.contains("span data sources")) {
                    return new RelationFailure("unavailable", "RELATION_CROSS_SOURCE_UNSUPPORTED");
                }
            }
            if (relation.declaredType == null && !relation.hasJoinFields && !relation.hasLinkTable) {
                return new RelationFailure("unavailable", "RELATION_MISSING_JOIN_FIELDS");
            }
            if ("graph".equals(relation.declaredType)) {
                return new RelationFailure("unavailable", "RELATION_GRAPH_TYPE_UNSUPPORTED");
            }
            if (("fk".equals(relation.declaredType) && !relation.hasJoinFields) || "n:n".equals(relation.declaredType)) {
                return new RelationFailure("unavailable", "RELATION_MISSING_JOIN_FIELDS");
            }
            return new RelationFailure("unavailable", "RELATION_SOURCE_UNSUPPORTED");
        }
        LOG.warn("Failed to read instance graph relation '{}': {}", relation.type, cause.getMessage(), cause);
        return new RelationFailure("failed", "RELATION_READ_FAILED");
    }

    private static JSONObject relationEntry(
            Relation relation,
            String status,
            int edgeCount,
            String reasonCode,
            Boolean truncated) {
        JSONObject entry = JSONObject.of(
                "relationKind", relation.type,
                "label", relation.label,
                "status", status,
                "edgeCount", edgeCount);
        if (reasonCode != null) entry.put("reasonCode", reasonCode);
        if (truncated != null) entry.put("truncated", truncated);
        return entry;
    }

    private JSONObject ready(JSONObject data) {
        return JSONObject.of("success", true, "status", "READY", "data", data);
    }

    /** Cached overview with single-flight: concurrent readers of the same version wait for one build. */
    private JSONObject cachedOverview(Reader adapter, AdapterPool pool,
            Map<String, ObjectType> types, List<Relation> relations, String version, CacheKey cacheKey) throws Exception {
        CachedOverview cached = overviewCache.get(cacheKey);
        if (cached != null && cached.expiresAt > System.currentTimeMillis()) return cached.data;
        CompletableFuture<JSONObject> future = new CompletableFuture<>();
        CompletableFuture<JSONObject> running = overviewBuilds.putIfAbsent(cacheKey, future);
        if (running != null) return running.join();
        try {
            cached = overviewCache.get(cacheKey);
            if (cached != null && cached.expiresAt > System.currentTimeMillis()) {
                future.complete(cached.data);
                return cached.data;
            }
            JSONObject data = overview(adapter, pool, types, relations, version, cacheKey, false);
            long now = System.currentTimeMillis();
            overviewCache.entrySet().removeIf(entry -> entry.getValue().expiresAt <= now);
            overviewCache.put(cacheKey, new CachedOverview(now + OVERVIEW_TTL_MS, data));
            future.complete(data);
            return data;
        } catch (Throwable error) {
            future.completeExceptionally(error);
            throw error;
        } finally {
            overviewBuilds.remove(cacheKey, future);
        }
    }

    private JSONObject cachedStatistics(Reader adapter, AdapterPool pool,
            Map<String, ObjectType> types, CacheKey cacheKey) throws Exception {
        cacheKey = new CacheKey(cacheKey.domainId, cacheKey.version, cacheKey.connections, cacheKey.permission, cacheKey.classScope, cacheKey.modelLayer, false);
        CachedStatistics cached = statisticsCache.get(cacheKey);
        if (cached != null && cached.expiresAt > System.currentTimeMillis()) return cached.data;
        JSONObject data = statistics(adapter, pool, types);
        long now = System.currentTimeMillis();
        statisticsCache.entrySet().removeIf(entry -> entry.getValue().expiresAt <= now);
        statisticsCache.put(cacheKey, new CachedStatistics(now + STATISTICS_TTL_MS, data));
        return data;
    }

    /** Parsed ontology snapshot; the short TTL removes the per-request JSON parse without hiding edits for long. */
    private SchemaSnapshot schema(String domainId) {
        long now = System.currentTimeMillis();
        SchemaSnapshot cached = schemaSnapshots.get(domainId);
        if (cached != null && cached.expiresAt > now) return cached;
        Map<String, Object> schema = admin.getJSONRule(domainId);
        Map<String, ObjectType> types = objectTypes(schema);
        String version = Integer.toHexString(schema.toString().hashCode());
        SchemaSnapshot snapshot = new SchemaSnapshot(version, schema, types, now + SCHEMA_TTL_MS);
        schemaSnapshots.put(domainId, snapshot);
        return snapshot;
    }

    // ----------------------------------------------------------------------------------
    // Schema parsing
    // ----------------------------------------------------------------------------------

    private Map<String, ObjectType> visibleTypes(Map<String, ObjectType> types, UserDataPermission permission, ExecutionTarget target) {
        Map<String, ObjectType> visible = new LinkedHashMap<>();
        for (ObjectType type : types.values()) {
            if (!target.allowsClasses(List.of(type.name)) || !QueryPermissions.classAllowed(permission, type.name)
                    || !QueryPermissions.allowed(permission, type.name, type.pk, QueryPermissions.Use.AGGREGATE)) continue;
            boolean labelVisible = QueryPermissions.allowed(permission, type.name, type.label, QueryPermissions.Use.DETAIL);
            String label = labelVisible ? type.label : type.pk;
            List<String> searchFields = type.searchFields.stream()
                    .filter(field -> QueryPermissions.allowed(permission, type.name, field, QueryPermissions.Use.DETAIL)).toList();
            visible.put(type.name, new ObjectType(type.name, type.showName, type.pk, label, searchFields, type.hasBusinessName && labelVisible));
        }
        return visible;
    }

    @SuppressWarnings("unchecked")
    private Map<String, ObjectType> objectTypes(Map<String, Object> schema) {
        Map<String, ObjectType> types = new LinkedHashMap<>();
        for (var def : (List<Map<String, Object>>) schema.get("classDef")) {
            String name = (String) def.get("className");
            String pk = identifier(DslUtil.getPrimaryKey(def));
            List<String> searchFields = new ArrayList<>();
            for (var attr : (List<Map<String, Object>>) def.get("attrs")) {
                String field = (String) attr.get("name");
                if (Boolean.FALSE.equals(attr.get("enable"))) continue;
                if (field.matches("(?:.*_)?(?:name|title)(?:_.*)?")
                        && ("varchar".equals(attr.get("type")) || "text".equals(attr.get("type")))) {
                    searchFields.add(identifier(field));
                }
            }
            String businessKey = io.ontomato.dataengine.util.InstanceNameUtil.businessKey(def);
            types.put(name, new ObjectType(name, (String) def.getOrDefault("showName", name), pk, businessKey == null ? pk : identifier(businessKey), searchFields, businessKey != null));
        }
        return types;
    }

    @SuppressWarnings("unchecked")
    private List<Relation> relations(Map<String, Object> schema, Map<String, ObjectType> types) {
        List<Relation> relations = new ArrayList<>();
        var rules = (Map<String, Map<String, Object>>) schema.get("relationship_rule");
        if (rules == null) return relations;
        for (var entry : rules.entrySet()) {
            var rule = entry.getValue();
            if (rule == null) continue;
            ObjectType from = types.get(rule.get("fromclass"));
            ObjectType to = types.get(rule.get("toclass"));
            if (from == null || to == null) continue;
            String label = nonBlankText(rule.get("desc"));
            String declaredType = nonBlankText(rule.get("type"));
            boolean hasJoinFields = nonBlankText(rule.get("fromField")) != null && nonBlankText(rule.get("toField")) != null;
            boolean hasLinkTable = nonBlankText(rule.get("linkTable")) != null;
            relations.add(new Relation(
                    entry.getKey(),
                    label != null ? label : entry.getKey(),
                    from,
                    to,
                    declaredType,
                    hasJoinFields,
                    hasLinkTable));
        }
        relations.sort(Comparator.comparing(Relation::type));
        return relations;
    }

    // ----------------------------------------------------------------------------------
    // Operations
    // ----------------------------------------------------------------------------------

    private JSONObject overview(Reader adapter, AdapterPool pool,
            Map<String, ObjectType> types, List<Relation> relations, String version, CacheKey cacheKey,
            boolean bypassCache) throws Exception {
        long started = System.nanoTime();
        JSONObject statistics = bypassCache
                ? statistics(adapter, pool, types)
                : cachedStatistics(adapter, pool, types, cacheKey);
        long counted = System.nanoTime();
        Map<String, Long> counts = new LinkedHashMap<>();
        Map<String, ClassFailure> failures = new LinkedHashMap<>();
        for (Object raw : statistics.getJSONArray("classes")) {
            JSONObject item = (JSONObject) raw;
            String name = item.getString("class");
            String status = item.getString("status");
            if (status == null || "ok".equals(status)) {
                counts.put(name, item.getLongValue("instanceCount"));
            } else {
                String reasonCode = item.getString("reasonCode");
                failures.put(name, new ClassFailure(status, reasonCode == null ? "CLASS_READ_FAILED" : reasonCode));
            }
        }
        Map<String, Long> sampleCounts = new LinkedHashMap<>();
        types.forEach((name, type) -> {
            // Only readable classes enter sampling; a node ID embeds its primary key so detail access is required.
            Long count = counts.get(name);
            if (count != null && QueryPermissions.allowed(adapter.permission, name, type.pk, QueryPermissions.Use.DETAIL))
                sampleCounts.put(name, count);
        });
        Map<String, Integer> quotas = InstanceGraphSampling.quotas(sampleCounts);
        Map<String, List<JSONObject>> sampled = new LinkedHashMap<>();
        List<ObjectType> sampledTypes = types.values().stream()
                .filter(type -> quotas.getOrDefault(type.name, 0) > 0).toList();
        if (sampledTypes.size() >= PARALLEL_THRESHOLD) {
            List<AdapterTask<ClassSampleOutcome>> tasks = sampledTypes.stream()
                    .map(type -> (AdapterTask<ClassSampleOutcome>) taskAdapter ->
                            sampleRowsSafe(taskAdapter, type, quotas.get(type.name)))
                    .toList();
            List<ClassSampleOutcome> results = parallel(tasks, pool);
            for (int i = 0; i < sampledTypes.size(); i++) {
                ObjectType type = sampledTypes.get(i);
                ClassSampleOutcome outcome = results.get(i);
                if (outcome.failure != null) {
                    counts.remove(type.name);
                    failures.put(type.name, outcome.failure);
                } else {
                    sampled.put(type.name, outcome.rows);
                }
            }
        } else {
            for (ObjectType type : sampledTypes) {
                ClassSampleOutcome outcome = sampleRowsSafe(adapter, type, quotas.get(type.name));
                if (outcome.failure != null) {
                    counts.remove(type.name);
                    failures.put(type.name, outcome.failure);
                } else {
                    sampled.put(type.name, outcome.rows);
                }
            }
        }
        Map<String, List<String>> ids = new LinkedHashMap<>();
        JSONArray nodes = new JSONArray(), classes = new JSONArray(), failedClasses = new JSONArray();
        long readableTotal = 0;
        for (ObjectType type : types.values()) {
            ClassFailure failure = failures.get(type.name);
            if (failure != null) {
                ids.put(type.name, List.of());
                JSONObject failedEntry = JSONObject.of(
                        "class", type.name,
                        "classLabel", type.showName,
                        "status", failure.status(),
                        "sampleCount", 0,
                        "reasonCode", failure.reasonCode());
                failedEntry.put("instanceCount", null);
                classes.add(failedEntry);
                failedClasses.add(classFailureSummary(type, failure));
                continue;
            }
            List<String> keys = new ArrayList<>();
            for (JSONObject row : sampled.getOrDefault(type.name, List.of())) {
                nodes.add(node(type, row));
                keys.add(row.getString("pk"));
            }
            ids.put(type.name, keys);
            long count = counts.getOrDefault(type.name, 0L);
            readableTotal += count;
            classes.add(JSONObject.of(
                    "class", type.name,
                    "classLabel", type.showName,
                    "status", "ok",
                    "sampleCount", keys.size(),
                    "instanceCount", count));
        }
        long sampledAt = System.nanoTime();
        JSONObject connections = cacheKey.nodesOnly
                ? JSONObject.of("overviewEdges", new JSONArray(), "overviewEdgesTruncated", false)
                : overviewConnections(adapter, pool, relations, ids);
        LOG.info(
                "Instance graph overview: nodes={}, failedClasses={}, statisticsMs={}, samplingMs={}, connectionsMs={}, nodesOnly={}",
                nodes.size(), failedClasses.size(), (counted - started) / 1_000_000, (sampledAt - counted) / 1_000_000,
                (System.nanoTime() - sampledAt) / 1_000_000, cacheKey.nodesOnly);
        JSONObject payload = JSONObject.of("classes", classes, "overviewNodes", nodes, "sampleToken", UUID.randomUUID().toString(),
                "overviewEdges", connections.get("overviewEdges"),
                "overviewEdgesTruncated", connections.get("overviewEdgesTruncated"), "nodeCount", readableTotal,
                "complete", failedClasses.isEmpty(), "failedClasses", failedClasses,
                "edgeCount", null, "version", version, "live", true,
                "relationTypes", new JSONArray(relations.stream().map(Relation::type).toList()));
        if (connections.containsKey("relations")) {
            payload.put("relations", connections.get("relations"));
        }
        return payload;
    }

    private JSONObject overviewConnections(Reader adapter, AdapterPool pool, List<Relation> relations,
            Map<String, List<String>> ids) throws Exception {
        long started = System.nanoTime();
        JSONArray edges = new JSONArray();
        JSONArray relationStatuses = new JSONArray();
        boolean truncated = false;
        if (relations.size() < 6) {
            relationLoop:
            for (Relation relation : relations) {
                int remaining = MAX_OVERVIEW_EDGES - edges.size();
                if (remaining <= 0) { truncated = true; break; }
                List<String> from = ids.get(relation.from.name), to = ids.get(relation.to.name);
                if (from.isEmpty() || to.isEmpty()) continue;
                try {
                    int relationEdges = 0;
                    for (JSONObject row : runDsl(adapter, relationDsl(relation, from, to, remaining + 1))) {
                        if (edges.size() == MAX_OVERVIEW_EDGES) {
                            truncated = true;
                            relationStatuses.add(relationEntry(relation, "ok", relationEdges, null, null));
                            break relationLoop;
                        }
                        addOverviewEdge(edges, relation, row);
                        relationEdges++;
                    }
                    relationStatuses.add(relationEntry(relation, "ok", relationEdges, null, null));
                } catch (Exception e) {
                    RelationFailure failure = classifyRelationFailure(relation, e);
                    relationStatuses.add(relationEntry(relation, failure.status, 0, failure.reasonCode, null));
                }
            }
        } else {
            relationLoop:
            for (int index = 0; index < relations.size(); ) {
                int remaining = MAX_OVERVIEW_EDGES - edges.size();
                if (remaining <= 0) { truncated = true; break; }
                int end = Math.min(index + 4, relations.size());
                List<Relation> active = new ArrayList<>();
                List<AdapterTask<OverviewRelationResult>> tasks = new ArrayList<>();
                for (Relation relation : relations.subList(index, end)) {
                    List<String> from = ids.get(relation.from.name), to = ids.get(relation.to.name);
                    if (from.isEmpty() || to.isEmpty()) continue;
                    active.add(relation);
                    tasks.add(taskAdapter -> {
                        try {
                            return new OverviewRelationResult(runDsl(taskAdapter, relationDsl(relation, from, to, remaining + 1)), null);
                        } catch (Exception e) {
                            return new OverviewRelationResult(List.of(), classifyRelationFailure(relation, e));
                        }
                    });
                }
                List<OverviewRelationResult> results = parallel(tasks, pool);
                for (int i = 0; i < active.size(); i++) {
                    Relation relation = active.get(i);
                    OverviewRelationResult result = results.get(i);
                    if (result.failure != null) {
                        relationStatuses.add(relationEntry(relation, result.failure.status, 0, result.failure.reasonCode, null));
                        continue;
                    }
                    int relationEdges = 0;
                    for (JSONObject row : result.rows) {
                        if (edges.size() == MAX_OVERVIEW_EDGES) {
                            truncated = true;
                            relationStatuses.add(relationEntry(relation, "ok", relationEdges, null, null));
                            break relationLoop;
                        }
                        addOverviewEdge(edges, relation, row);
                        relationEdges++;
                    }
                    relationStatuses.add(relationEntry(relation, "ok", relationEdges, null, null));
                }
                index = end;
            }
        }
        LOG.info(
                "Instance graph connections: relations={}, edges={}, durationMs={}",
                relations.size(), edges.size(), (System.nanoTime() - started) / 1_000_000);
        return JSONObject.of("overviewEdges", edges, "overviewEdgesTruncated", truncated, "relations", relationStatuses);
    }

    private JSONObject relationDsl(Relation relation, List<String> from, List<String> to, int limit) {
        return dsl(
                objects(
                        object(0, "f", relation.from.name, conditions(condition(relation.from.pk, "in", array(from)))),
                        object(1, "t", relation.to.name, conditions(condition(relation.to.pk, "in", array(to))))),
                relationships(relation(0, 1, relation.type)),
                fields(field("f", relation.from.pk, "source"), field("t", relation.to.pk, "target")),
                null, limit(limit, 0));
    }

    private void addOverviewEdge(JSONArray edges, Relation relation, JSONObject row) {
        edges.add(graphEdge(relation.from.name, row.getString("source"), relation.to.name, row.getString("target"), relation.type));
    }

    private static JSONObject graphEdge(String fromClass, String fromKey, String toClass, String toKey, String relation) {
        return JSONObject.of("source", fromClass + ":" + fromKey, "target", toClass + ":" + toKey, "type", relation,
                "from", JSONObject.of("className", fromClass, "primaryKey", fromKey),
                "to", JSONObject.of("className", toClass, "primaryKey", toKey));
    }

    private JSONObject statistics(Reader adapter, AdapterPool pool,
            Map<String, ObjectType> types) throws Exception {
        List<ClassCountOutcome> outcomes;
        if (types.size() >= PARALLEL_THRESHOLD) {
            List<ObjectType> ordered = new ArrayList<>(types.values());
            List<AdapterTask<ClassCountOutcome>> tasks = ordered.stream()
                    .map(type -> (AdapterTask<ClassCountOutcome>) taskAdapter -> countRowsSafe(taskAdapter, type)).toList();
            outcomes = parallel(tasks, pool);
        } else {
            outcomes = new ArrayList<>(types.size());
            for (ObjectType type : types.values()) outcomes.add(countRowsSafe(adapter, type));
        }
        JSONArray classes = new JSONArray();
        JSONArray failedClasses = new JSONArray();
        long total = 0;
        for (ClassCountOutcome outcome : outcomes) {
            if (outcome.failure != null) {
                JSONObject failedEntry = JSONObject.of(
                        "class", outcome.type.name,
                        "classLabel", outcome.type.showName,
                        "status", outcome.failure.status(),
                        "reasonCode", outcome.failure.reasonCode());
                failedEntry.put("instanceCount", null);
                classes.add(failedEntry);
                failedClasses.add(classFailureSummary(outcome.type, outcome.failure));
            } else {
                total += outcome.count;
                classes.add(JSONObject.of(
                        "class", outcome.type.name,
                        "classLabel", outcome.type.showName,
                        "status", "ok",
                        "instanceCount", outcome.count));
            }
        }
        return JSONObject.of(
                "nodeCount", total,
                "complete", failedClasses.isEmpty(),
                "failedClasses", failedClasses,
                "classes", classes);
    }

    private ClassCountOutcome countRowsSafe(Reader adapter, ObjectType type) {
        try {
            return new ClassCountOutcome(type, countRows(adapter, type), null);
        } catch (Exception error) {
            Throwable cause = unwrap(error);
            ClassFailure failure = classifyClassFailure(cause);
            LOG.warn("Failed to count instances of object type '{}' ({}): {}",
                    type.name, failure.reasonCode(), cause.getMessage());
            return new ClassCountOutcome(type, null, failure);
        }
    }

    private ClassSampleOutcome sampleRowsSafe(Reader adapter, ObjectType type, int quota) {
        try {
            return new ClassSampleOutcome(sampleRows(adapter, type, quota), null);
        } catch (Exception error) {
            Throwable cause = unwrap(error);
            ClassFailure failure = classifyClassFailure(cause);
            LOG.warn("Failed to sample instances of object type '{}' ({}): {}",
                    type.name, failure.reasonCode(), cause.getMessage());
            return new ClassSampleOutcome(List.of(), failure);
        }
    }

    private long countRows(Reader adapter, ObjectType type) throws Exception {
        return countRows(adapter, type, null);
    }

    private long countRows(Reader adapter, ObjectType type, JSONObject conditions) throws Exception {
        JSONObject dsl = dsl(objects(object(0, "n", type.name, conditions)), null,
                fields(aggField("n", type.pk, "count", "cnt")), null, null);
        List<JSONObject> rows = runDsl(adapter, dsl);
        return rows.isEmpty() ? 0 : ((Number) rows.get(0).get("cnt")).longValue();
    }

    private List<JSONObject> sampleRows(Reader adapter, ObjectType type, int quota) throws Exception {
        JSONObject dsl = dsl(objects(object(0, "n", type.name, null)), null,
                fields(field("n", type.pk, "pk"), field("n", type.label, "name")),
                sort(sortField("pk")), limit(quota, 0));
        return runDsl(adapter, dsl);
    }

    /** Runs bounded independent reads on the shared pool; each task leases its own adapter instance. */
    private <T> List<T> parallel(List<AdapterTask<T>> tasks, AdapterPool pool) throws Exception {
        if (tasks.isEmpty()) return List.of();
        List<CompletableFuture<T>> futures = new ArrayList<>();
        var logContext = io.ontomato.dataengine.logging.ServiceLogContext.capture();
        for (AdapterTask<T> task : tasks) {
            futures.add(CompletableFuture.supplyAsync(() -> {
                Reader taskAdapter;
                try {
                    taskAdapter = pool.acquire();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new CompletionException(e);
                }
                try (var ignored = io.ontomato.dataengine.logging.ServiceLogContext.open(logContext)) {
                    return task.run(taskAdapter);
                } catch (Exception e) {
                    throw new CompletionException(e);
                } finally {
                    pool.release(taskAdapter);
                }
            }, QUERY_POOL));
        }
        List<T> results = new ArrayList<>(futures.size());
        for (CompletableFuture<T> future : futures) {
            try {
                results.add(future.join());
            } catch (CompletionException e) {
                Throwable cause = e.getCause();
                if (cause instanceof Exception exception) throw exception;
                if (cause instanceof Error error) throw error;
                throw e;
            }
        }
        return results;
    }

    private JSONObject search(Reader adapter, Map<String, ObjectType> types, JSONObject request, String version) throws Exception {
        JSONArray nodes = new JSONArray();
        long total = 0;
        String term = request.getString("term");
        term = term == null ? "" : term.trim();
        String requestedClass = request.getString("class");
        for (ObjectType type : types.values()) {
            if (requestedClass != null && !type.name.equals(requestedClass)) continue;
            String effectiveTerm = type.name.toLowerCase(Locale.ROOT).contains(term.toLowerCase(Locale.ROOT)) ? "" : term;
            JSONObject conditions = null;
            if (!effectiveTerm.isEmpty()) {
                JSONObject or = new JSONObject();
                or.put("operator", "logic");
                JSONArray ors = new JSONArray();
                ors.add(condition(type.pk, "like", effectiveTerm));
                if (!type.label.equals(type.pk)) ors.add(condition(type.label, "like", effectiveTerm));
                for (String field : type.searchFields) {
                    if (!field.equals(type.pk) && !field.equals(type.label)) ors.add(condition(field, "like", effectiveTerm));
                }
                or.put("or", ors);
                conditions = conditions(or);
            }
            try {
                int remaining = 50 - nodes.size();
                if (remaining == 0) {
                    total += countRows(adapter, type, conditions);
                    continue;
                }
                JSONObject dsl = dsl(objects(object(0, "n", type.name, conditions)), null,
                        fields(field("n", type.pk, "pk"), field("n", type.label, "name")),
                        sort(sortField("pk")), limit(remaining + 1, 0));
                List<JSONObject> rows = runDsl(adapter, dsl);
                rows.stream().limit(remaining).map(row -> node(type, row)).forEach(nodes::add);
                total += rows.size() > remaining ? countRows(adapter, type, conditions) : rows.size();
            } catch (Exception error) {
                Throwable cause = unwrap(error);
                ClassFailure failure = classifyClassFailure(cause);
                if (requestedClass != null) {
                    throw new ClassReadException(failure, cause);
                }
                LOG.warn("Skipping unreadable object type '{}' during instance graph search ({}): {}",
                        type.name, failure.reasonCode(), cause.getMessage());
            }
        }
        return JSONObject.of("nodes", nodes, "total", total, "hasMore", total > nodes.size(), "version", version);
    }

    private JSONObject neighborhood(Reader adapter, Map<String, ObjectType> types, List<Relation> relations, JSONObject request, String version) throws Exception {
        String className;
        String key;
        if (request.get("node") instanceof Map<?, ?> target) {
            className = (String) target.get("className");
            key = (String) target.get("primaryKey");
            if (className == null || key == null || key.isEmpty()) throw new IllegalArgumentException("Invalid instance node");
        } else {
            String id = request.getString("id");
            int separator = id == null ? -1 : id.indexOf(':');
            if (separator < 1) throw new IllegalArgumentException("Invalid instance id");
            className = id.substring(0, separator);
            key = id.substring(separator + 1);
        }
        ObjectType center = types.get(className);
        if (center == null) throw new IllegalArgumentException("Unknown object type");
        String direction = request.getString("direction");
        if (direction != null && !List.of("both", "incoming", "outgoing").contains(direction))
            throw new IllegalArgumentException("Unknown direction");
        int offset = request.getIntValue("offset");
        if (offset < 0 || offset > 2000) throw new IllegalArgumentException("Invalid offset");
        int limit = request.getIntValue("limit", PAGE_SIZE);
        if (limit < 1 || limit > PAGE_SIZE) throw new IllegalArgumentException("Invalid limit");
        List<String> relationKinds = request.getList("relationKinds", String.class);

        JSONObject centerDsl = dsl(objects(object(0, "n", center.name, conditions(condition(center.pk, "=", key)))),
                null, fields(field("n", center.pk, "pk"), field("n", center.label, "name")), null, limit(1, 0));
        List<JSONObject> centerRows = runDsl(adapter, centerDsl);
        if (centerRows.isEmpty()) throw new IllegalArgumentException("Instance no longer exists");
        Map<List<String>, JSONObject> nodes = new LinkedHashMap<>();
        nodes.put(List.of(className, key), node(center, centerRows.get(0)));

        List<JSONObject> neighborRows = new ArrayList<>();
        Map<String, JSONObject> relationStatusMap = new LinkedHashMap<>();
        Set<String> truncatedRelations = new HashSet<>();
        // Every relation group only needs its own top slice for the requested page, never the full neighbourhood.
        int fetchLimit = offset + limit + 1;
        boolean truncated = false;
        for (Relation relation : relations) {
            if (relationKinds != null && !relationKinds.contains(relation.type)) continue;
            boolean outgoingAllowed = relation.from.name.equals(center.name) && !"incoming".equals(direction);
            boolean incomingAllowed = relation.to.name.equals(center.name) && !"outgoing".equals(direction);
            if (request.getString("neighborClass") != null) {
                if (outgoingAllowed && !relation.to.name.equals(request.getString("neighborClass"))) outgoingAllowed = false;
                if (incomingAllowed && !relation.from.name.equals(request.getString("neighborClass"))) incomingAllowed = false;
            }
            if (request.getString("relationType") != null && !relation.type.equals(request.getString("relationType"))) {
                outgoingAllowed = false;
                incomingAllowed = false;
            }
            if (!outgoingAllowed && !incomingAllowed) continue;
            boolean selfLoop = relation.from.name.equals(relation.to.name);
            List<JSONObject> relationRows = new ArrayList<>();
            boolean relationTruncated = false;
            try {
                if (outgoingAllowed) {
                    JSONObject fromObj = object(0, "f", relation.from.name, conditions(condition(relation.from.pk, "=", key)));
                    JSONObject toObj = object(1, "t", relation.to.name, null);
                    JSONObject dsl = dsl(objects(fromObj, toObj), relationships(relation(0, 1, relation.type)),
                            fields(field("t", relation.to.pk, "pk"), field("t", relation.to.label, "name")), null,
                            limit(fetchLimit, 0));
                    List<JSONObject> rows = runDsl(adapter, dsl);
                    if (rows.size() >= fetchLimit) {
                        truncated = true;
                        relationTruncated = true;
                    }
                    for (JSONObject row : rows) {
                        relationRows.add(JSONObject.of("type", relation.type, "class", relation.to.name,
                                "pk", row.getString("pk"), "name", row.getString("name"), "classLabel",
                                relation.to.showName, "outgoing", true));
                    }
                }
                if (incomingAllowed) {
                    JSONObject fromObj = object(0, "f", relation.from.name, null);
                    JSONObject toObj = object(1, "t", relation.to.name, conditions(condition(relation.to.pk, "=", key)));
                    // A self-loop relation in the incoming direction must not list the node as its own neighbour.
                    if (selfLoop) {
                        fromObj.put("conditions", conditions(condition(relation.from.pk, "!=", key)));
                    }
                    JSONObject dsl = dsl(objects(fromObj, toObj), relationships(relation(0, 1, relation.type)),
                            fields(field("f", relation.from.pk, "pk"), field("f", relation.from.label, "name")), null,
                            limit(fetchLimit, 0));
                    List<JSONObject> rows = runDsl(adapter, dsl);
                    if (rows.size() >= fetchLimit) {
                        truncated = true;
                        relationTruncated = true;
                    }
                    for (JSONObject row : rows) {
                        relationRows.add(JSONObject.of("type", relation.type, "class", relation.from.name,
                                "pk", row.getString("pk"), "name", row.getString("name"), "classLabel",
                                relation.from.showName, "outgoing", false));
                    }
                }
                neighborRows.addAll(relationRows);
                if (relationTruncated) truncatedRelations.add(relation.type);
                relationStatusMap.put(relation.type, relationEntry(relation, "ok", 0, null, relationTruncated));
            } catch (Exception e) {
                RelationFailure failure = classifyRelationFailure(relation, e);
                relationStatusMap.put(relation.type, relationEntry(relation, failure.status, 0, failure.reasonCode, false));
            }
        }

        Map<List<Object>, JSONObject> unique = new LinkedHashMap<>();
        for (JSONObject n : neighborRows) {
            unique.putIfAbsent(List.of(n.getString("type"), n.getString("class"), n.getString("pk"), n.getBooleanValue("outgoing")), n);
        }
        List<JSONObject> sorted = new ArrayList<>(unique.values());
        sorted.sort(Comparator.comparing((JSONObject n) -> n.getString("type"))
                .thenComparing(n -> n.getString("class"))
                .thenComparing(n -> n.getString("pk"))
                .thenComparing(n -> n.getBooleanValue("outgoing")));
        int end = Math.min(offset + limit, sorted.size());
        boolean more = truncated || end < sorted.size();
        JSONArray edges = new JSONArray();
        Map<String, Integer> returnedCounts = new LinkedHashMap<>();
        for (int i = offset; i < end; i++) {
            JSONObject n = sorted.get(i);
            String otherClass = n.getString("class");
            String otherKey = n.getString("pk");
            String relationType = n.getString("type");
            nodes.putIfAbsent(List.of(otherClass, otherKey), JSONObject.of("id", otherClass + ":" + otherKey,
                    "class", otherClass, "primaryKey", otherKey, "name", n.getString("name"), "classLabel", n.getString("classLabel")));
            edges.add(n.getBooleanValue("outgoing")
                    ? graphEdge(className, key, otherClass, otherKey, relationType)
                    : graphEdge(otherClass, otherKey, className, key, relationType));
            returnedCounts.merge(relationType, 1, Integer::sum);
        }
        for (var entry : relationStatusMap.entrySet()) {
            JSONObject status = entry.getValue();
            if ("ok".equals(status.getString("status"))) {
                status.put("edgeCount", returnedCounts.getOrDefault(entry.getKey(), 0));
                status.put("truncated", truncatedRelations.contains(entry.getKey()) || more);
            }
        }
        return JSONObject.of("nodes", new JSONArray(nodes.values()), "edges", edges,
                "relations", new JSONArray(relationStatusMap.values()),
                "total", more ? null : sorted.size(),
                "nextOffset", more ? offset + edges.size() : null, "version", version);
    }

    // ----------------------------------------------------------------------------------
    // DSL building and execution
    // ----------------------------------------------------------------------------------

    @SuppressWarnings("unchecked")
    private List<JSONObject> runDsl(Reader reader, JSONObject dsl) throws Exception {
        var definitions = (List<Map<String, Object>>) reader.schema.get("classDef");
        QueryPermissions.restrictRelations(dsl, reader.schema, reader.permission);
        QueryPermissions.resolveTextConditions(dsl, definitions, reader.permission);
        JSONObject analysis = QuerySourceAnalysis.fromDsl(dsl, definitions, QuerySourceAnalysis.relationships(reader.schema));
        QueryPermissions.authorizeInputs(analysis, reader.permission, definitions);
        JSONObject restricted = (JSONObject) DslPermissionUtil.addRowPermission(
                JSONArray.of(dsl).toJSONString(), definitions, reader.permission)[0];
        String result = DslAdapterExecution.execute(reader.adapter, JSONArray.of(restricted).toJSONString(),
                UUID.randomUUID().toString(), DslExecutionMode.RAW, new ArrayList<>(), reader.queryContext);
        JSONArray answer = JSON.parseArray(result).getJSONObject(0).getJSONArray("answer");
        List<JSONObject> rows = new ArrayList<>();
        if (answer != null) for (Object raw : QueryPermissions.mask(answer, analysis, reader.permission)) rows.add((JSONObject) raw);
        return rows;
    }

    private JSONObject node(ObjectType type, JSONObject row) {
        return JSONObject.of("id", type.name + ":" + row.getString("pk"), "class", type.name,
                "primaryKey", row.getString("pk"), "classLabel", type.showName,
                "name", type.hasBusinessName && row.getString("name") != null && !row.getString("name").isBlank() ? row.getString("name") : "—");
    }

    private JSONObject dsl(JSONArray objects, JSONArray relationships, JSONArray outputFields, JSONObject sort, JSONObject limit) {
        JSONObject pattern = new JSONObject();
        pattern.put("objects", objects);
        if (relationships != null && !relationships.isEmpty()) pattern.put("relationship", relationships);
        JSONArray patterns = new JSONArray();
        patterns.add(pattern);
        JSONObject graph = new JSONObject();
        graph.put("patterns", patterns);
        graph.put("pattern_logic", "and");
        JSONObject step = new JSONObject();
        step.put("graph", graph);
        JSONObject output = new JSONObject();
        output.put("to_user", true);
        output.put("fields", outputFields);
        if (sort != null) output.put("sort", sort);
        if (limit != null) output.put("limit", limit);
        step.put("output", output);
        JSONArray steps = new JSONArray();
        steps.add(step);
        JSONObject answer = new JSONObject();
        answer.put("steps", steps);
        JSONObject dsl = new JSONObject();
        dsl.put("problem", "");
        dsl.put("answer", answer);
        return dsl;
    }

    private JSONArray objects(JSONObject... os) {
        JSONArray arr = new JSONArray();
        for (JSONObject o : os) arr.add(o);
        return arr;
    }

    private JSONArray relationships(JSONObject... rs) {
        JSONArray arr = new JSONArray();
        for (JSONObject r : rs) arr.add(r);
        return arr;
    }

    private JSONArray fields(JSONObject... fs) {
        JSONArray arr = new JSONArray();
        for (JSONObject f : fs) arr.add(f);
        return arr;
    }

    private JSONObject object(int idx, String variable, String className, JSONObject conditions) {
        JSONObject o = new JSONObject();
        o.put("idx", idx);
        o.put("variable", variable);
        o.put("class", className);
        if (conditions != null) o.put("conditions", conditions);
        return o;
    }

    private JSONObject field(String variable, String field, String as) {
        JSONObject f = new JSONObject();
        f.put("variable", variable);
        f.put("field", field);
        f.put("as", as);
        return f;
    }

    private JSONObject aggField(String variable, String field, String function, String as) {
        JSONObject f = field(variable, field, as);
        f.put("function", function);
        return f;
    }

    private JSONObject condition(String field, String operator, Object value) {
        JSONObject c = new JSONObject();
        c.put("field", field);
        c.put("operator", operator);
        c.put("value", value);
        return c;
    }

    private JSONObject conditions(JSONObject properties) {
        JSONObject c = new JSONObject();
        c.put("properties", properties);
        return c;
    }

    private JSONObject relation(int from, int to, String type) {
        JSONObject r = new JSONObject();
        r.put("from", from);
        r.put("to", to);
        JSONArray types = new JSONArray();
        types.add(type);
        r.put("type", types);
        return r;
    }

    private JSONObject sortField(String field) {
        JSONObject f = new JSONObject();
        f.put("field", field);
        return f;
    }

    private JSONObject sort(JSONObject... fields) {
        JSONObject s = new JSONObject();
        JSONArray arr = new JSONArray();
        for (JSONObject f : fields) arr.add(f);
        s.put("fields", arr);
        return s;
    }

    private JSONObject limit(int count, int offset) {
        JSONObject l = new JSONObject();
        l.put("count", count);
        l.put("offset", offset);
        return l;
    }

    private JSONArray array(List<String> values) {
        JSONArray arr = new JSONArray();
        for (String v : values) arr.add(v);
        return arr;
    }
}

package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.sun.net.httpserver.HttpServer;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class TaxisBridgeTest {
    static TaxisBridge bridge(String origin, String domain, String key, AgentExecutionIdentity identity) {
        return bridge(origin, domain, key, identity, mock(UserCredentials.class));
    }

    private static TaxisBridge bridge(String origin, String domain, String key, AgentExecutionIdentity identity,
            UserCredentials credentials) {
        return new TaxisBridge(JSONObject.of("site", JSONObject.of("url", origin, "domain", domain,
                "bridgeKey", key, "readerUrl", "jdbc:postgresql://localhost:5432/taxis",
                "readerPassword", UUID.randomUUID().toString())).toJSONString(), identity, credentials);
    }

    @Test void preparesOnlyExplicitNativeGrantsAndDoesNotAcceptClientCredentials() throws Exception {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var forwardedKey = new AtomicReference<String>();
        var forwardedDomain = new AtomicReference<String>();
        server.createContext("/v1/admin/executors", request -> {
            forwardedKey.set(request.getRequestHeaders().getFirst("X-Taxis-Execution-Key"));
            forwardedDomain.set(request.getRequestHeaders().getFirst("X-Taxis-Platform-Domain"));
            request.getRequestBody().readAllBytes();
            request.sendResponseHeaders(200, 2);
            request.getResponseBody().write("{}".getBytes(StandardCharsets.UTF_8));
            request.close();
        });
        server.start();
        try {
            var members = mock(AgentExecutionIdentity.class);
            var credentials = mock(UserCredentials.class);
            var bridge = bridge("http://127.0.0.1:" + server.getAddress().getPort(), "local",
                    UUID.randomUUID().toString(), members, credentials);
            var admin = mock(User.class);
            when(admin.getDomainId()).thenReturn("site");
            when(admin.getId()).thenReturn("admin");
            var worker = mock(User.class);
            when(members.requireTarget("site", "worker")).thenReturn(worker);
            String key = UUID.randomUUID().toString();
            when(credentials.forOwner("site", "worker")).thenReturn(key);
            bridge.manage(admin, JSONObject.of("op", "list"));
            assertNull(forwardedKey.get());
            var command = JSONObject.of("op", "save", "adapter", "builtin:ontoplato", "enabled", true,
                    "projectIds", JSONArray.of(UUID.randomUUID().toString()), "executionActor", "worker");
            bridge.manage(admin, command);
            verify(credentials).prepareForExecutionSetting(worker);
            assertEquals("site", forwardedDomain.get());
            assertEquals(key, forwardedKey.get());
            assertFalse(command.toJSONString().contains(key));
            command.put("enabled", false);
            bridge.manage(admin, command);
            assertNull(forwardedKey.get());
            command.put("adapter", "remote");
            command.put("enabled", true);
            bridge.manage(admin, command);
            assertNull(forwardedKey.get());
        } finally {
            server.stop(0);
        }
    }

    @Test void routesOnlyVerifiedLiveActionsAndPreservesRefusals() throws Exception {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var seen = new AtomicReference<JSONObject>();
        var token = UUID.randomUUID().toString();
        server.createContext("/v1/commands", request -> {
            var headers = request.getRequestHeaders();
            var input = JSONObject.parseObject(new String(request.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            var body = JSONObject.of("actor", headers.getFirst("X-Taxis-Actor"), "domain", headers.getFirst("X-Taxis-Domain"),
                    "authenticated", ("Bearer " + token).equals(headers.getFirst("Authorization")), "command", input);
            seen.set(body);
            boolean stale = input.getIntValue("expectedRevision") == 0;
            var result = stale ? JSONObject.of("code", "STALE_REVISION") : input;
            var response = result.toJSONString().getBytes(StandardCharsets.UTF_8);
            request.sendResponseHeaders(stale ? 409 : 200, response.length);
            request.getResponseBody().write(response);
            request.close();
        });
        server.start();
        try {
            var members = mock(AgentExecutionIdentity.class);
            var bridge = bridge("http://127.0.0.1:" + server.getAddress().getPort(), "local", token, members);
            var action = TaxisCatalogue.action("site", "creator", "StartWork", List.of(TaxisBridge.PROJECT));
            var user = mock(User.class);
            when(user.getDomainId()).thenReturn("site");
            when(user.getId()).thenReturn("member");
            var input = JSONObject.of("payload", "{}", "command_id", UUID.randomUUID().toString(),
                    "expected_revision", "1", "project_id", UUID.randomUUID().toString(),
                    "actor", "spoof", "commandName", "CloseProject");
            assertThrows(OwnerRefusal.class, () -> bridge.site("unconfigured"));
            assertThrows(OwnerRefusal.class, () -> bridge.execute(action, input, "en", user,
                    ExecutionTarget.actionTrial("sandbox", List.of(), 1L), null));
            var other = mock(User.class);
            when(other.getDomainId()).thenReturn("other");
            assertThrows(OwnerRefusal.class, () -> bridge.execute(action, input, "en", other, ExecutionTarget.LIVE, null));
            var invalid = new JSONObject(input);
            invalid.put("project_id", "1-2-3-4-5");
            assertThrows(OwnerRefusal.class, () -> bridge.execute(action, invalid, "en", user, ExecutionTarget.LIVE, null));
            assertNull(seen.get());
            bridge.execute(action, input, "en", user, ExecutionTarget.LIVE, null);
            verify(members, times(2)).requireTarget("site", "member");
            assertEquals("member", seen.get().getString("actor"));
            assertTrue(seen.get().getBooleanValue("authenticated"));
            assertEquals("local", seen.get().getString("domain"));
            assertEquals("StartWork", seen.get().getJSONObject("command").getString("commandName"));
            input.put("expected_revision", "0");
            var refusal = assertThrows(OwnerRefusal.class, () -> bridge.execute(action, input, "en", user, ExecutionTarget.LIVE, null));
            assertEquals("TAXIS_STALE_REVISION", refusal.code());
            action.setTarget(null);
            assertFalse(bridge.supports(action));
        } finally {
            server.stop(0);
        }
    }

    @Test void routesOnlyManagedClassesAndProducesExecutablePureDsl() {
        var bridge = bridge("http://localhost:18710", "local", UUID.randomUUID().toString(), mock(AgentExecutionIdentity.class));
        var site = bridge.site("site");
        var config = new BusinessConfig();
        config.setDataAdapter("postgresql");
        var rule = JSONObject.of("classDef", JSONArray.of(JSONObject.of("className", "existing")));
        var catalogue = JSONObject.of("classDefs", JSONArray.of(JSONObject.of("name", TaxisBridge.PROJECT,
                "showName", "Project", "attrs", JSONArray.of(
                    JSONObject.of("name", "id", "primaryKey", true, "enable", true, "type", "varchar"),
                    JSONObject.of("name", "title", "enable", true, "type", "text")))), "relationshipDefs", new JSONObject());
        for (int i = 0; i < 2; i++) TaxisInstaller.merge(config, rule, catalogue, site);
        assertEquals(2, config.getMultiDataSource().getClasses().size());
        assertEquals("primary", config.getMultiDataSource().getClasses().getFirst().getSourceId());
        assertTrue(config.getMultiDataSource().source("taxis").isReadOnly());
        assertTrue(TaxisInstaller.installed(config, site));
        var other = bridge("http://localhost:18710", "other", UUID.randomUUID().toString(), mock(AgentExecutionIdentity.class));
        assertFalse(TaxisInstaller.installed(config, other.site("site")));
        assertFalse(bridge.enabled("other"));
        assertEquals("taxis_local_reader", config.getMultiDataSource().source("taxis").getConnection().get("user"));
        verifyMetric(rule, TaxisBridge.PROJECT);
        config.getMultiDataSource().source("taxis").setReadOnly(false);
        assertFalse(TaxisInstaller.installed(config, site));
        assertThrows(IllegalStateException.class, () -> TaxisInstaller.merge(config, rule, catalogue, site));
    }

    @Test void forwardsMyWorkUnderTheResolvedActorAndKeepsCursorsBoundToIdentityAndFilters() throws Exception {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var seen = new AtomicReference<JSONObject>();
        var token = UUID.randomUUID().toString();
        server.createContext("/v1/my-work", request -> {
            var input = JSONObject.parseObject(
                    new String(request.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            seen.set(JSONObject.of("actor", request.getRequestHeaders().getFirst("X-Taxis-Actor"),
                    "domain", request.getRequestHeaders().getFirst("X-Taxis-Domain"), "query", input));
            var response = JSONObject.of("complete", true, "counts", JSONObject.of("pending", 0),
                    "items", new JSONArray(), "nextCursor", null).toJSONString()
                    .getBytes(StandardCharsets.UTF_8);
            request.sendResponseHeaders(200, response.length);
            request.getResponseBody().write(response);
            request.close();
        });
        server.start();
        try {
            var bridge = bridge("http://127.0.0.1:" + server.getAddress().getPort(), "local",
                    token, mock(AgentExecutionIdentity.class));
            var user = mock(User.class);
            when(user.getDomainId()).thenReturn("site");
            when(user.getId()).thenReturn("member");
            var query = JSONObject.of("op", "list", "bucket", "pending");
            bridge.myWork(user, query);
            assertEquals("member", seen.get().getString("actor"));
            assertEquals("local", seen.get().getString("domain"));
            assertEquals("list", seen.get().getJSONObject("query").getString("op"));

            var filters = JSONObject.of("bucket", "pending", "projectId", UUID.randomUUID().toString());
            filters.put("kinds", JSONArray.of("review", "claim"));
            var boundary = JSONObject.of("rank", 1, "event", "2026-12-31T00:00:00Z", "key", "stable");
            var cursor = bridge.myWorkCursor(user, filters, boundary);
            assertFalse(cursor.contains("member"));
            assertEquals(boundary, bridge.readMyWorkCursor(user, filters, cursor));
            var reordered = new JSONObject(filters);
            reordered.put("kinds", JSONArray.of("claim", "review"));
            assertEquals(boundary, bridge.readMyWorkCursor(user, reordered, cursor));
            assertThrows(OwnerRefusal.class, () -> bridge.readMyWorkCursor(user,
                    JSONObject.of("bucket", "tracking"), cursor));
            var other = mock(User.class);
            when(other.getDomainId()).thenReturn("site");
            when(other.getId()).thenReturn("someone-else");
            assertThrows(OwnerRefusal.class, () -> bridge.readMyWorkCursor(other, filters, cursor));
            var tampered = cursor.substring(0, cursor.length() - 1)
                    + (cursor.endsWith("A") ? "B" : "A");
            assertThrows(OwnerRefusal.class, () -> bridge.readMyWorkCursor(user, filters, tampered));
        } finally {
            server.stop(0);
        }
    }

    @Test void forwardsReadOnlyProjectLifecycleContextUnderTheResolvedActor() throws Exception {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var seen = new AtomicReference<JSONObject>();
        var token = UUID.randomUUID().toString();
        server.createContext("/v1/project-context", request -> {
            var input = JSONObject.parseObject(
                    new String(request.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            seen.set(JSONObject.of("actor", request.getRequestHeaders().getFirst("X-Taxis-Actor"),
                    "domain", request.getRequestHeaders().getFirst("X-Taxis-Domain"), "query", input));
            var response = JSONObject.of("state", "awaiting_confirmation", "ready", true).toJSONString()
                    .getBytes(StandardCharsets.UTF_8);
            request.sendResponseHeaders(200, response.length);
            request.getResponseBody().write(response);
            request.close();
        });
        server.start();
        try {
            var bridge = bridge("http://127.0.0.1:" + server.getAddress().getPort(), "local",
                    token, mock(AgentExecutionIdentity.class));
            var user = mock(User.class);
            when(user.getDomainId()).thenReturn("site");
            when(user.getId()).thenReturn("owner");
            var query = JSONObject.of("op", "lifecycle", "projectId", UUID.randomUUID().toString(),
                    "projectRevision", 7, "intent", "pause_project",
                    "parameters", JSONObject.of("reason", "盘点资源"));
            var result = bridge.projectContext(user, query);
            assertTrue(result.getBooleanValue("ready"));
            assertEquals("owner", seen.get().getString("actor"));
            assertEquals("local", seen.get().getString("domain"));
            assertEquals("pause_project", seen.get().getJSONObject("query").getString("intent"));
            assertEquals("盘点资源",
                    seen.get().getJSONObject("query").getJSONObject("parameters").getString("reason"));
        } finally {
            server.stop(0);
        }
    }

    @Test void rejectsConflictingKeysWhenReinstalling() {
        var bridge = bridge("http://localhost:18710", "local", UUID.randomUUID().toString(), mock(AgentExecutionIdentity.class));
        var site = bridge.site("site");
        var config = new BusinessConfig();
        var rule = JSONObject.of("classDef", new JSONArray());
        var catalogue = JSONObject.of("classDefs", JSONArray.of(JSONObject.of("name", TaxisBridge.PROJECT,
                "showName", "Project", "attrs", JSONArray.of(
                    JSONObject.of("name", "id", "primaryKey", true, "enable", true, "type", "varchar")))),
                "relationshipDefs", new JSONObject());
        TaxisInstaller.merge(config, rule, catalogue, site);
        var updated = JSONObject.parseObject(catalogue.toJSONString());
        updated.getJSONArray("classDefs").getJSONObject(0).getJSONArray("attrs").getJSONObject(0).put("primaryKey", false);
        assertThrows(IllegalStateException.class, () -> TaxisInstaller.merge(config, rule, updated, site));
    }

    @SuppressWarnings("unchecked")
    static void verifyMetric(JSONObject rule, String name) {
        var metric = TaxisCatalogue.metric("site", "creator", name, (List<Map<String,Object>>) rule.get("classDef"));
        var function = metric.getFunction();
        FunctionDao.requireSupported(function, "zh-CN");
        assertTrue(FunctionPackage.isExplanationReady(function), FunctionPackage.explanationGap(function));
        assertTrue(function.getReturnDef().getClassNames().contains(name));
    }
}

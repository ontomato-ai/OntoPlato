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
        return new TaxisBridge(JSONObject.of("site", JSONObject.of("url", origin, "domain", domain,
                "bridgeKey", key, "readerUrl", "jdbc:postgresql://localhost:5432/taxis",
                "readerPassword", UUID.randomUUID().toString())).toJSONString(), identity);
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

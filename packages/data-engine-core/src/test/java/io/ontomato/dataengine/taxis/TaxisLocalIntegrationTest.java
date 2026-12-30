package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Runs only against the disposable local Taxis domain provisioned for this test. */
@EnabledIfEnvironmentVariable(named = "TAXIS_TEST_BRIDGE_KEY", matches = ".+")
class TaxisLocalIntegrationTest {
    @Test void installCatalogueAndRunAdmittedCommandsAgainstDocker() throws Exception {
        var members = mock(AgentExecutionIdentity.class);
        var bridge = TaxisBridgeTest.bridge("http://127.0.0.1:18713", "p1test", System.getenv("TAXIS_TEST_BRIDGE_KEY"), members);
        var site = bridge.site("site");
        var catalogue = bridge.catalogue(site);
        var config = new BusinessConfig();
        var rule = JSONObject.of("classDef", new JSONArray());
        var views = TaxisInstaller.merge(config, rule, catalogue, site);
        var metrics = new LinkedHashMap<String,String>();
        for (var name : views) {
            TaxisBridgeTest.verifyMetric(rule, name);
            metrics.put(name, TaxisBridge.id("site", "metric:" + name));
        }
        var actions = new LinkedHashMap<String,String>();
        for (var operation : TaxisBridge.OPERATIONS) {
            var definition = TaxisCatalogue.action("site", "owner", operation, views);
            FunctionDao.requireSupported(definition.getFunction(), "zh-CN");
            assertTrue(bridge.supports(definition));
            actions.put(operation, definition.getId());
        }
        User user = mock(User.class);
        when(user.getId()).thenReturn("owner");
        when(user.getDomainId()).thenReturn("site");
        var create = TaxisCatalogue.action("site", "owner", "CreateProject", views);
        var data = JSONObject.of("projectKey", UUID.randomUUID().toString(), "title", "Local test",
                "goal", JSONObject.of("objective", "Bridge integration"));
        var inputs = JSONObject.of("command_id", UUID.randomUUID().toString(), "payload", data.toJSONString());
        var created = (JSONObject) bridge.execute(create, inputs, "en", user, ExecutionTarget.LIVE, null);
        assertEquals(created, bridge.execute(create, inputs, "en", user, ExecutionTarget.LIVE, null));
        var project = JSONObject.of("projectId", created.getString("projectId"));
        assertNotNull(bridge.resources(user, project).getJSONArray("resources"));
        var threads = bridge.conversations(user, JSONObject.of("projectId", project.getString("projectId"), "op", "list"));
        assertTrue(threads.getJSONArray("threads").isEmpty());
        var directory = bridge.manage(user, JSONObject.of("op", "list"));
        var builtins = directory.getList("connections", JSONObject.class).stream()
                .filter(entry -> entry.getBooleanValue("builtin")).map(entry -> entry.getString("protocol")).toList();
        assertEquals(1, java.util.Collections.frequency(builtins, "ontoplato"));
        assertEquals(1, java.util.Collections.frequency(builtins, "praxis"));
        String label = "Test gateway " + UUID.randomUUID();
        String credential = UUID.randomUUID().toString();
        var adapter = bridge.manage(user, JSONObject.of("op", "createAdapter", "label", label,
                "protocol", "gateway", "url", "https://example.invalid", "token", credential));
        var inventory = bridge.manage(user, JSONObject.of("op", "list"));
        assertFalse(inventory.toJSONString().contains(credential));
        assertTrue(inventory.getList("connections", JSONObject.class).stream().anyMatch(entry ->
                adapter.getString("adapter").equals(entry.getString("adapter")) && label.equals(entry.getString("label"))));
        assertThrows(OwnerRefusal.class, () -> bridge.resources(user, JSONObject.of("op", "list")));
        var bind = TaxisCatalogue.action("site", "owner", "BindRole", views);
        inputs.put("project_id", created.getString("projectId"));
        inputs.put("expected_revision", created.getString("revision"));
        inputs.put("command_id", UUID.randomUUID().toString());
        inputs.put("payload", JSONObject.of("actor","worker","role","worker").toJSONString());
        bridge.execute(bind, inputs, "en", user, ExecutionTarget.LIVE, null);
        verify(members).requireTarget("site", "worker");
        inputs.put("command_id", UUID.randomUUID().toString());
        assertEquals("TAXIS_STALE_REVISION", assertThrows(OwnerRefusal.class,
                () -> bridge.execute(bind, inputs, "en", user, ExecutionTarget.LIVE, null)).code());
        var output = System.getenv("TAXIS_TEST_RECEIPT");
        if (output != null) Files.writeString(Path.of(output), JSONObject.of("version",1,"domainId","site",
                "actions", actions, "metrics", metrics, "classes", views).toJSONString());
    }
}

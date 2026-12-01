package io.ontomato.dataengine.service.sys;

import io.ontomato.dataengine.applications.ApplicationPanelUse;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;

/** Verifies entries contributed by the enterprise edition. */
class ApplicationRegistryBuiltinEntriesTest {

    @Test
    void settingsHasNoEnterpriseBuiltinEntries() {
        var registry = new ApplicationRegistry(mock(JdbcTemplate.class));
        assertTrue(registry.builtinEntries("settings").isEmpty());
        assertTrue(registry.builtinEntries("nonexistent-app").isEmpty());
    }

    @Test
    void loadsEnterpriseGovernancePanelEntriesForOntology() {
        var registry = new ApplicationRegistry(mock(JdbcTemplate.class));
        var entries = registry.builtinEntries("ontology");
        assertEquals(7, entries.size());

        assertDoesNotThrow(() -> ApplicationPanelUse.validate(entries, true));

        var members = entries.stream().filter(e -> "ontology-members".equals(e.id())).findFirst().orElseThrow();
        assertEquals("ontology-members", members.pageKey());
        assertTrue(members.panelEntry());
        assertEquals("builtin-product-governance-members", members.panelId());
        assertEquals("/ontology/members", members.path());
        assertEquals("governance", members.groupKey());
        assertEquals("users", members.icon());
        assertEquals("/ontology/members/detail", members.inputs().get("detailPath").get("literal"));
        assertEquals("/ontology/roles/detail", members.inputs().get("roleDetailPath").get("literal"));

        for (var entry : entries) {
            assertNull(entry.defaultAgent(), "The default agent is supplied by the application");
            assertNotNull(entry.inputs(), "missing inputs for " + entry.id());
            assertFalse(entry.inputs().isEmpty(), "empty inputs for " + entry.id());
            for (var locale : List.of("en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it")) {
                assertNotNull(entry.names().get(locale), "missing localized name for " + entry.id() + " / " + locale);
            }
            if (entry.appearsInMenu()) {
                assertEquals("governance", entry.groupKey(), "missing governance group for " + entry.id());
                assertNotNull(entry.icon(), "missing icon for " + entry.id());
                for (var locale : List.of("en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it")) {
                    assertNotNull(entry.descriptions().get(locale), "missing localized description for " + entry.id() + " / " + locale);
                }
            }
        }
    }
}

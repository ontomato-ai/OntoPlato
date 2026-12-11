package io.ontomato.dataengine.service.sys;

import io.ontomato.dataengine.applications.ApplicationPanelUse;
import java.util.List;
import java.util.Map;
import io.ontomato.dataengine.applications.ApplicationCatalog.Declaration;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

/** Verifies entries contributed to built-in applications. */
class ApplicationRegistryBuiltinEntriesTest {
    private static final Declaration BASE = new Declaration(Map.of("en", "Base name"), Map.of(), "grid",
            List.of(), List.of());


    @Test
    void settingsHasNoAdditionalBuiltinEntries() {
        var registry = new ApplicationRegistry();
        assertTrue(registry.extendBuiltinDeclaration("settings", BASE).panelUses().isEmpty());
        assertTrue(registry.extendBuiltinDeclaration("nonexistent-app", BASE).panelUses().isEmpty());
    }

    @Test
    void loadsGovernancePanelEntriesForOntology() {
        var registry = new ApplicationRegistry();
        var entries = registry.extendBuiltinDeclaration("ontology", BASE).panelUses();
        assertEquals(8, entries.size());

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

        // In the menu, User attributes follow Members (member detail sits between them but is not in the menu).
        var menu = entries.stream().filter(ApplicationPanelUse::appearsInMenu).map(ApplicationPanelUse::id).toList();
        assertEquals(menu.indexOf("ontology-members") + 1, menu.indexOf("ontology-user-attributes"));
        var attributes = entries.stream().filter(e -> "ontology-user-attributes".equals(e.id())).findFirst().orElseThrow();
        assertEquals("builtin-product-governance-user-attributes", attributes.panelId());
        assertEquals("/ontology/user-attributes", attributes.path());
        assertEquals("tags", attributes.icon());

        for (var entry : entries) {
            assertNull(entry.defaultAgent(), "The default agent is supplied by the application");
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

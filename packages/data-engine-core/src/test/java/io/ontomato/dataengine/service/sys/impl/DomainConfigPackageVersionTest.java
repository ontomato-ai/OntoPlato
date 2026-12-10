package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.DomainDataTable.SYS_PERMISSION_ATTR_SOURCE;
import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Locale;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

/** A 5.0 (format 3) package still imports after derived user attribute definitions joined the package. */
class DomainConfigPackageVersionTest {

    private static final JsonMapper JSON = new JsonMapper();

    private static ObjectNode tables(boolean withSources) {
        ObjectNode tables = JSON.createObjectNode();
        for (DomainDataTable table : DomainDataTable.CONFIG_PACKAGE_TABLES)
            if (withSources || table != SYS_PERMISSION_ATTR_SOURCE) tables.putArray(table.key());
        return tables;
    }

    private static ObjectNode bundle(int version, boolean withSources) {
        ObjectNode bundle = JSON.createObjectNode().put("format", DomainConfigPackage.FORMAT)
                .put("formatVersion", version).put("kind", "backup").put("sourceProductVersion", "5.0.0");
        bundle.putObject("domain").put("id", "d");
        bundle.putArray("users").addObject().put("id", "admin").put("loginCode", "admin").put("isAdmin", 1);
        bundle.set("tables", tables(withSources));
        return bundle;
    }

    @Test
    void aFormatThreePackageImportsWithNoDerivedAttributeDefinitions() {
        var parsed = DomainConfigPackage.parse(bundle(3, false), tables(true), "d", Locale.ENGLISH);

        assertEquals(DomainDataTable.CONFIG_PACKAGE_TABLES.size(), parsed.tables().size());
        assertEquals(List.of(), parsed.tables().get(SYS_PERMISSION_ATTR_SOURCE));
    }

    @Test
    void eachFormatCarriesExactlyItsOwnTables() {
        assertDoesNotThrow(() -> DomainConfigPackage.parse(bundle(4, true), tables(true), "d", Locale.ENGLISH));
        assertThrows(RuntimeException.class,
                () -> DomainConfigPackage.parse(bundle(4, false), tables(true), "d", Locale.ENGLISH));
        assertThrows(RuntimeException.class,
                () -> DomainConfigPackage.parse(bundle(3, true), tables(true), "d", Locale.ENGLISH));
        // The expected target snapshot is always read from this version.
        assertThrows(RuntimeException.class,
                () -> DomainConfigPackage.parse(bundle(3, false), tables(false), "d", Locale.ENGLISH));
    }

    @Test
    void legacyManagementPolicyOperationPackagesAreRejectedInAllEightLocales() {
        ObjectNode legacy = bundle(4, true);
        ObjectNode legacyTables = (ObjectNode) legacy.path("tables");
        legacyTables.remove("management_policy_group");
        legacyTables.putArray("management_policy_operation");

        for (String tag : List.of("en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar")) {
            var expected = io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy.of(tag)
                    .get("domainConfig.error.legacyManagementPolicyOperation");
            var refusal = assertThrows(DomainConfigPackage.Refusal.class,
                    () -> DomainConfigPackage.parse(legacy, tables(true), "d", Locale.forLanguageTag(tag)));
            assertEquals(expected, refusal.getMessage(), tag);
        }
    }
}

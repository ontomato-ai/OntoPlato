package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.DomainDataTable.DOMAIN_RAIL_DEFAULT;
import static io.ontomato.dataengine.service.sys.impl.DomainDataTable.SYS_PERMISSION_ATTR_SOURCE;
import static org.junit.jupiter.api.Assertions.*;

import io.ontomato.dataengine.productstorage.RailDefaults.Item;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

/** Format 5 packages carry the complete current table set. */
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
    void rejectsBothPreviousFormats() {
        assertThrows(DomainConfigPackage.Refusal.class,
                () -> DomainConfigPackage.parse(bundle(3, false), tables(true), "d", Locale.ENGLISH));
        assertThrows(DomainConfigPackage.Refusal.class,
                () -> DomainConfigPackage.parse(bundle(4, true), tables(true), "d", Locale.ENGLISH));
    }

    @Test
    void formatFiveRequiresExactlyTheCurrentTablesInBothSnapshots() {
        var parsed = DomainConfigPackage.parse(bundle(5, true), tables(true), "d", Locale.ENGLISH);
        assertEquals(DomainDataTable.CONFIG_PACKAGE_TABLES.size(), parsed.tables().size());
        assertEquals(List.of(), parsed.tables().get(SYS_PERMISSION_ATTR_SOURCE));
        assertEquals(List.of(), parsed.tables().get(DomainDataTable.MANAGEMENT_POLICY_OPERATION));
        assertThrows(DomainConfigPackage.Refusal.class,
                () -> DomainConfigPackage.parse(bundle(5, false), tables(true), "d", Locale.ENGLISH));
        assertThrows(DomainConfigPackage.Refusal.class,
                () -> DomainConfigPackage.parse(bundle(5, true), tables(false), "d", Locale.ENGLISH));
        var obsoleteTable = bundle(5, true);
        ((ObjectNode) obsoleteTable.path("tables")).putArray("management_policy_group");
        assertThrows(DomainConfigPackage.Refusal.class,
                () -> DomainConfigPackage.parse(obsoleteTable, tables(true), "d", Locale.ENGLISH));
    }

    @Test
    void oldFormatFivePackageCanOmitRailDefaults() {
        var source = bundle(5, true);
        ((ObjectNode) source.path("tables")).remove(DOMAIN_RAIL_DEFAULT.key());
        var parsed = DomainConfigPackage.parse(source, tables(true), "d", Locale.ENGLISH);
        assertFalse(parsed.tables().containsKey(DOMAIN_RAIL_DEFAULT));
    }

    @Test
    void configuredRailDefaultsKeepTheirOrderAndAnEmptyListIsValid() {
        var source = bundle(5, true);
        var row = ((ObjectNode) source.path("tables")).withArray(DOMAIN_RAIL_DEFAULT.key()).addObject();
        row.put("domain_id", "d");
        var items = row.putArray("items");
        items.addObject().put("kind", "application").put("id", "schedules");
        items.addObject().put("kind", "application").put("id", "dashboards");
        var parsed = DomainConfigPackage.parse(source, tables(true), "d", Locale.ENGLISH);
        assertEquals(List.of(new Item("application", "schedules"), new Item("application", "dashboards")),
                parsed.tables().get(DOMAIN_RAIL_DEFAULT).getFirst().payload("items"));
        items.removeAll();
        var cleared = DomainConfigPackage.parse(source, tables(true), "d", Locale.ENGLISH);
        assertEquals(List.of(), cleared.tables().get(DOMAIN_RAIL_DEFAULT).getFirst().payload("items"));
    }

    @Test
    void functionAndMetricViewAcceptBothOmittedAndPresentCoauthorIds() {
        var source = bundle(5, true);
        var tables = (ObjectNode) source.path("tables");
        var fnLegacy = tables.withArray(DomainDataTable.FUNCTION.key()).addObject();
        fnLegacy.put("id", "fn-legacy").put("domain_id", "d").put("name", "Legacy").put("operation", "READ");
        var fnWithCoauthors = tables.withArray(DomainDataTable.FUNCTION.key()).addObject();
        fnWithCoauthors.put("id", "fn-co").put("domain_id", "d").put("name", "Collab").put("operation", "READ")
                .put("coauthor_ids", "[\"u2\",\"u3\"]");
        var mvLegacy = tables.withArray(DomainDataTable.METRIC_VIEW.key()).addObject();
        mvLegacy.put("id", "mv-legacy").put("domain_id", "d").put("name", "LegacyMv");
        var mvWithCoauthors = tables.withArray(DomainDataTable.METRIC_VIEW.key()).addObject();
        mvWithCoauthors.put("id", "mv-co").put("domain_id", "d").put("name", "CollabMv")
                .put("coauthor_ids", "[\"u4\"]");

        var parsed = DomainConfigPackage.parse(source, tables(true), "d", Locale.ENGLISH);
        assertNull(parsed.tables().get(DomainDataTable.FUNCTION).get(0).payload("coauthor_ids"));
        assertEquals(List.of("u2", "u3"), parsed.tables().get(DomainDataTable.FUNCTION).get(1).payload("coauthor_ids"));
        assertNull(parsed.tables().get(DomainDataTable.METRIC_VIEW).get(0).payload("coauthor_ids"));
        assertEquals(List.of("u4"), parsed.tables().get(DomainDataTable.METRIC_VIEW).get(1).payload("coauthor_ids"));
    }

    @Test
    void crossDomainImportDropsDepartedCoauthorsAndDeduplicatesMappedMembers() {
        var sourceIds = List.of("departed", "member", "alias");
        assertEquals(List.of("target-member"), DomainConfigImportService.remapMemberIds(sourceIds,
                Map.of("member", "target-member", "alias", "target-member")));
        assertEquals(sourceIds, DomainConfigImportService.remapMemberIds(sourceIds, null));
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
